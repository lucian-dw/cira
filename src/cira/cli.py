import argparse
import json
from dataclasses import asdict
import sys
from pathlib import Path

from .config import Settings
from .experiments.service import ExperimentService
from .knowledge.cards import Knowledge
from .models import EvaluationProtocol, RunProposal, StudyPolicy, StudySpec
from .domain_flows.research import ResearchController


def parser():
    root = argparse.ArgumentParser(description="Persistent CT/USCT research harness")
    root.add_argument("--config", default="config/local.json")
    commands = root.add_subparsers(dest="command", required=True)
    create = commands.add_parser("create")
    create.add_argument("file")
    for name in ("plan", "goal", "advance", "state", "report", "inspect", "agent", "pause", "resume", "session"):
        cmd = commands.add_parser(name)
        cmd.add_argument("study_id")
        if name in {"plan", "goal"}:
            cmd.add_argument("--model", choices=("fake", "api"), default="fake")
        if name == "goal":
            cmd.add_argument("--wait", type=float, default=60)
        if name == "agent":
            cmd.add_argument("instruction")
            cmd.add_argument("--resume", action="store_true")
    for name in ("submit", "validate"):
        cmd = commands.add_parser(name)
        cmd.add_argument("study_id")
        cmd.add_argument("file")
    for name in ("get", "cancel"):
        commands.add_parser(name).add_argument("run_id")
    cmd = commands.add_parser('resolve-run')
    cmd.add_argument('run_id')
    cmd.add_argument('--reason', required=True, help='Inspected evidence for a missing runner receipt; preserves failure and full budget charge')
    cmd = commands.add_parser("re-evaluate")
    cmd.add_argument("run_id")
    cmd.add_argument("protocol", help="New evaluator protocol JSON; appends a record without changing ranking")
    cmd = commands.add_parser("policy")
    cmd.add_argument("study_id")
    cmd.add_argument("file", help="Researcher-owned policy; never exposed as a model tool")
    cmd = commands.add_parser("worker")
    cmd.add_argument("--until-idle", action="store_true")
    cmd = commands.add_parser("mcp")
    cmd.add_argument("study_id")
    cmd.add_argument("--read-only", action="store_true")
    cmd = commands.add_parser("experience")
    cmd.add_argument("query", nargs="?", default="")
    cmd = commands.add_parser("read")
    cmd.add_argument("study_id")
    cmd.add_argument("run_id")
    cmd.add_argument("name")
    cmd = commands.add_parser("final-test")
    cmd.add_argument("study_id")
    cmd = commands.add_parser("search-ask")
    cmd.add_argument("study_id")
    cmd = commands.add_parser("search-tell")
    cmd.add_argument("study_id")
    cmd.add_argument("trial", type=int)
    cmd = commands.add_parser("answer")
    cmd.add_argument("study_id")
    cmd.add_argument("file", help="JSON object mapping question IDs to researcher answers")
    cmd = commands.add_parser('analysis')
    cmd.add_argument('study_id')
    cmd = commands.add_parser('decide')
    cmd.add_argument('analysis_id')
    cmd.add_argument('file', help='ResearchDecision JSON from an explicitly external agent/researcher')
    cmd = commands.add_parser('analysis-resume')
    cmd.add_argument('analysis_id')
    cmd = commands.add_parser('analysis-cancel')
    cmd.add_argument('analysis_id')
    cmd = commands.add_parser('analysis-tool')
    cmd.add_argument('analysis_id')
    cmd.add_argument('name')
    cmd.add_argument('arguments', help='JSON object for a registered read-only tool')
    cmd = commands.add_parser('correct')
    cmd.add_argument('study_id')
    cmd.add_argument('text')
    cmd = commands.add_parser('memory-read')
    cmd.add_argument('card_id')
    cmd.add_argument('--version', type=int)
    cmd = commands.add_parser('memory-revise')
    cmd.add_argument('card_id')
    cmd.add_argument('file')
    cmd.add_argument('--reason', required=True)
    cmd = commands.add_parser('source-read')
    cmd.add_argument('source_id')
    cmd.add_argument('--offset', type=int, default=0)
    cmd.add_argument('--limit', type=int, default=4000)
    cmd = commands.add_parser("desktop")
    cmd.add_argument("--port", type=int, default=8765)
    cmd.add_argument("--no-worker", action="store_true")
    cmd.add_argument("--open", action="store_true", help="Open the desktop in the default browser")
    from .research_cli import register
    register(commands)
    return root


def main():
    args = parser().parse_args()
    settings = Settings.load(args.config)
    service = ExperimentService(settings)
    knowledge = Knowledge(service.store, settings)
    knowledge.import_directory(settings.knowledge_root)
    flow = ResearchController(service)
    command = args.command
    from .research_cli import COMMANDS, handle
    if command in COMMANDS:
        print(json.dumps(handle(args, service), ensure_ascii=False, indent=2, default=str))
        return
    if command == "desktop":
        from .desktop import serve
        serve(settings, port=args.port, start_worker=not args.no_worker, open_browser=args.open)
        return
    if command == "create":
        result = service.store.create_study(StudySpec.model_validate_json(Path(args.file).read_text(encoding="utf-8"))).model_dump(mode="json")
    elif command in {"plan", "goal"}:
        from .host import OwnedHost, FakeHost
        host = FakeHost() if args.model == "fake" else OwnedHost(settings)
        if command == 'goal' and service.store.spec(args.study_id).research_mode == 'adaptive':
            flow.authorize_goal(args.study_id)
            result = flow.advance(args.study_id)
            from .analysis import AnalysisQueue
            AnalysisQueue(service).dispatch()
        else:
            result = flow.plan(args.study_id, host)
        if command == "goal" and service.store.spec(args.study_id).research_mode != 'adaptive':
            flow.authorize_goal(args.study_id)
            result = flow.goal(args.study_id, wait_seconds=args.wait)
    elif command == "advance":
        result = flow.advance(args.study_id)
    elif command == "state":
        result = {"spec": service.store.spec(args.study_id).model_dump(mode="json"), "state": service.store.state(args.study_id).model_dump(mode="json")}
    elif command == "report":
        result = flow.report(args.study_id)
    elif command == "inspect":
        result = {"case": service.inspect_case(args.study_id), "algorithm": service.describe_algorithm(args.study_id)}
    elif command in {"submit", "validate"}:
        proposal = RunProposal.model_validate_json(Path(args.file).read_text(encoding="utf-8"))
        result = getattr(service, command)(args.study_id, proposal)
    elif command in {"get", "cancel"}:
        result = getattr(service, command)(args.run_id)
    elif command == 'resolve-run':
        result = service.reconcile_unknown(args.run_id, args.reason)
    elif command == "re-evaluate":
        from .evaluation import reevaluate
        result = reevaluate(service, args.run_id, EvaluationProtocol.model_validate_json(Path(args.protocol).read_text(encoding="utf-8")))
    elif command == "policy":
        service.store.set_policy(args.study_id, StudyPolicy.model_validate_json(Path(args.file).read_text(encoding="utf-8")))
        result = {"updated": args.study_id}
    elif command == "worker":
        from .experiments.worker import Worker
        Worker(settings).run(until_idle=args.until_idle)
        return
    elif command == "mcp":
        from .tools import server
        server(settings, args.study_id, read_only=args.read_only).run(transport="stdio")
        return
    elif command == "experience":
        result = knowledge.search(args.query)
    elif command == "read":
        result = service.read_artifact(args.study_id, args.run_id, args.name)
    elif command == "agent":
        from .host import OwnedHost
        host = OwnedHost(settings, read_only=False)
        result = {"response": host.turn(service, args.study_id, args.instruction), "turn": asdict(host.last_result)}
    elif command in {"pause", "resume"}:
        result = flow.pause(args.study_id, command == "pause")
    elif command == "session":
        from .agent.session import SessionStore
        result = SessionStore(settings.workspace).snapshot(f"research-{args.study_id}")
    elif command == "final-test":
        result = service.final_test(args.study_id)
    elif command == "answer":
        result = flow.answer(args.study_id, json.loads(Path(args.file).read_text(encoding="utf-8")))
    elif command in {'analysis', 'decide', 'analysis-tool', 'analysis-resume', 'analysis-cancel'}:
        from .analysis import AnalysisQueue
        queue = AnalysisQueue(service)
        if command == 'analysis':
            result = queue.list(args.study_id)
        elif command == 'decide':
            queue.receive(args.analysis_id, json.loads(Path(args.file).read_text(encoding="utf-8")))
            result = flow.apply_decision(args.analysis_id)
        elif command == 'analysis-resume':
            result = queue.resume(args.analysis_id)
            queue.dispatch()
        elif command == 'analysis-cancel':
            result = queue.cancel(args.analysis_id)
        else:
            import asyncio
            result = asyncio.run(queue.read_tool(args.analysis_id, args.name, json.loads(args.arguments)))
    elif command == 'correct':
        result = flow.correct(args.study_id, args.text)
    elif command == 'memory-read':
        result = knowledge.read(args.card_id, args.version)
    elif command == 'memory-revise':
        result = knowledge.revise(args.card_id, json.loads(Path(args.file).read_text(encoding="utf-8")), args.reason)
    elif command == 'source-read':
        from .knowledge.sources import SourceLibrary
        result = SourceLibrary(service.store, settings).read(args.source_id, args.offset, args.limit)
    elif command in {"search-ask", "search-tell"}:
        from .search import OptunaSearch
        search = OptunaSearch(service, args.study_id)
        result = search.ask() if command == "search-ask" else search.tell(args.trial)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
