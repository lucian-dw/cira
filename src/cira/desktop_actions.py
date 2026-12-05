"""Durable desktop commands. The HTTP request never owns research or solver lifetime."""
import json
from dataclasses import asdict
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Literal

import psutil
from pydantic import Field

from .config import Settings
from .experiments.service import ExperimentService
from .experiments.worker import matching_process
from .errors import ModelRequestError
from .models import Model, RunProposal, TERMINAL
from .runtime import python_command, detached_process
from .domain_flows.research import ResearchController


class Action(Model):
    kind: Literal["plan", "goal", "advance", "chat", "report", "final-test", "submit", "search-ask", "search-tell"]
    model: Literal["fake", "api"] = "fake"
    instruction: str = ""
    proposal: RunProposal | None = None
    trial: int | None = Field(default=None, ge=0)
    attachments: list[str] = Field(default_factory=list, max_length=3)


def actions(store, study_id):
    with store.connect() as db:
        rows = [dict(row) for row in db.execute("SELECT * FROM desktop_actions WHERE study_id=? ORDER BY created", (study_id,))]
        for row in rows:
            if row["status"] == "running" and time.time() - row["created"] > 5 and not matching_process(row):
                row.update(status="interrupted", error="Control process exited without a receipt. Inspect existing jobs, then continue; no automatic replay.")
                db.execute("UPDATE desktop_actions SET status=?,error=? WHERE action_id=?", (row["status"], row["error"], row["action_id"]))
    for row in rows:
        row["payload"] = json.loads(row["payload"])
        row["response"] = json.loads(row["response"]) if row["response"] else None
    return rows


def launch(service, study_id, action: Action, *, action_id=None):
    service.store.spec(study_id)
    actions(service.store, study_id)
    action_id = action_id or uuid.uuid4().hex[:16]
    with service.store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute('SELECT action_id,status FROM desktop_actions WHERE action_id=?', (action_id,)).fetchone()
        if existing:
            return dict(existing)  # Completion events may be delivered more than once.
        if db.execute("SELECT 1 FROM desktop_actions WHERE study_id=? AND status='running'", (study_id,)).fetchone():
            raise ValueError("A research command is already active for this study")
        db.execute("INSERT INTO desktop_actions(action_id,study_id,kind,payload,status,created) VALUES(?,?,?,?,?,?)", (action_id, study_id, action.kind, action.model_dump_json(), "running", time.time()))
    directory = service.settings.workspace / "desktop-actions"
    directory.mkdir(exist_ok=True)
    try:
        with (directory / f"{action_id}.log").open("ab") as log:
            child = subprocess.Popen(python_command("cira.desktop_actions", service.settings.config_path, action_id), stdin=subprocess.DEVNULL, stdout=log, stderr=log, **detached_process())
        with service.store.connect() as db:
            db.execute("UPDATE desktop_actions SET pid=?,process_started=? WHERE action_id=?", (child.pid, psutil.Process(child.pid).create_time(), action_id))
    except Exception as exc:
        with service.store.connect() as db:
            db.execute("UPDATE desktop_actions SET status='failed',error=? WHERE action_id=?", (str(exc), action_id))
        raise
    return {"action_id": action_id, "status": "running"}


def execute(service, study_id, action):
    from .host import OwnedHost, FakeHost
    flow = ResearchController(service)
    if action.kind in {"plan", "goal"}:
        if action.kind == 'goal' and service.store.spec(study_id).research_mode == 'adaptive':
            flow.authorize_goal(study_id)
            result = flow.advance(study_id)
            from .analysis import AnalysisQueue
            AnalysisQueue(service).dispatch()
            return result
        result = flow.plan(study_id, FakeHost() if action.model == "fake" else OwnedHost(service.settings))
        if action.kind == "goal":
            flow.authorize_goal(study_id)
            # Return the foreground turn at the queue boundary. The durable
            # monitor continues authorized decisions when receipts arrive.
            from .agent.session import SessionStore
            with SessionStore(service.settings.workspace).turn_gate(f"research-{study_id}"):
                result = flow.advance(study_id)
            if service.store.state(study_id).running_job_ids:
                result = {"finish_reason": "waiting_for_experiment", "state": result}
        return result
    if action.kind == "chat":
        if not action.instruction.strip():
            raise ValueError("Enter a research instruction")
        host = OwnedHost(service.settings, ssh_commands=True) if action.model == "api" else FakeHost()
        instruction = action.instruction
        from .agent.attachments import AttachmentStore
        if action.attachments:
            instruction += '\n\nAttachments (reference data; use read_attachment for details):\n' + json.dumps(AttachmentStore(service.settings.workspace, study_id).describe(action.attachments), ensure_ascii=False)
        return {"text": host.turn(service, study_id, instruction), "model": host.mode, "turn": asdict(host.last_result) if host.last_result else None}
    if action.kind == "final-test":
        job = service.final_test(study_id)
        deadline = time.monotonic() + service.store.spec(study_id).run_seconds + 60
        while time.monotonic() < deadline:
            job = service.get(job["run_id"])
            if job["status"] in TERMINAL:
                return flow.report(study_id)
            time.sleep(0.25)
        return job
    if action.kind == "submit":
        if action.proposal is None:
            raise ValueError("A run proposal is required")
        return service.submit(study_id, action.proposal)
    if action.kind.startswith("search-"):
        from .search import OptunaSearch
        search = OptunaSearch(service, study_id)
        if action.kind == "search-ask":
            return search.ask()
        if action.trial is None:
            raise ValueError("A trial number is required")
        return search.tell(action.trial)
    return getattr(flow, action.kind)(study_id)


def main():
    service = ExperimentService(Settings.load(sys.argv[1]))
    action_id = sys.argv[2]
    with service.store.connect() as db:
        row = db.execute("SELECT * FROM desktop_actions WHERE action_id=?", (action_id,)).fetchone()
    try:
        response = execute(service, row["study_id"], Action.model_validate_json(row["payload"]))
        with service.store.connect() as db:
            db.execute("UPDATE desktop_actions SET status='completed',response=? WHERE action_id=?", (json.dumps(response, ensure_ascii=False, allow_nan=False), action_id))
    except Exception as exc:
        response = {'error': exc.diagnostic} if isinstance(exc, ModelRequestError) else None
        with service.store.connect() as db:
            db.execute("UPDATE desktop_actions SET status='failed',error=?,response=? WHERE action_id=?", (str(exc), json.dumps(response, ensure_ascii=False), action_id))


if __name__ == "__main__":
    main()
