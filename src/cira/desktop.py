"""Loopback desktop UI and a small researcher-owned HTTP surface."""
from .filelock import lock_file
import json
import os
import platform
import psutil
import sqlite3
import subprocess
import sys
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from . import __version__
from .compare import compare
from .connections import Connections, resolve_api_key
from .runtime import python_command, detached_process, CODE_IDENTITY, upgrade_guard, UpgradePending, retire_process
from .desktop_actions import Action, actions, launch
from .experiments.service import ExperimentService
from .experiments.worker import matching_process
from .knowledge.cards import Knowledge
from .models import RunProposal, RunSpec, StudyPolicy, StudySpec
from .domain_flows.research import ResearchController
from .projects import resolve_session

WEB = Path(__file__).parent / "web"
REPORT_FILES = {"report.md", "report.json", "plan.json", "diagnostics.png", "convergence.png", "trajectory.json"}


class AppFiles(StaticFiles):
    """Serve browser code independently of Windows registry file associations."""
    def file_response(self, full_path, stat_result, scope, status_code=200):
        response = super().file_response(full_path, stat_result, scope, status_code)
        media_type = {".js": "text/javascript", ".mjs": "text/javascript", ".css": "text/css"}.get(Path(full_path).suffix)
        if media_type:
            response.headers["content-type"] = media_type + "; charset=utf-8"
        return response


def worker_status(settings):
    path = settings.workspace / "worker.json"
    identity = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {"pid": None, "process_started": None}
    monitor_file = settings.workspace / "monitor.json"
    monitor = json.loads(monitor_file.read_text(encoding="utf-8")) if monitor_file.is_file() else {}
    running = matching_process(identity) is not None
    return {"running": running, "pid": identity["pid"], "monitor": monitor,
            "code_identity": identity.get("code_identity"),
            "upgrade_required": running and (identity.get("code_identity") != CODE_IDENTITY or identity.get("protocol") != "scientific-workflow-v1"),
            "monitor_healthy": running and time.time() - monitor.get("last_checked_at", 0) < max(60, settings.watch_interval_seconds * 2)}


def ensure_worker(settings):
    # Serialize launchers, while worker.lock remains owned by the supervisor.
    with (settings.workspace / 'worker-start.lock').open('a') as launch_lock:
        lock_file(launch_lock)
        status = worker_status(settings)
        if status['running'] and not status['upgrade_required']:
            return {'started': False, **status}
        if status['running']:
            try:
                with upgrade_guard(settings):
                    previous = matching_process(json.loads((settings.workspace / 'worker.json').read_text(encoding='utf-8')))
                    if previous:
                        retire_process(previous)
            except UpgradePending as error:
                return {'started': False, **status, 'upgrade_pending': True, 'message': str(error)}
        with (settings.workspace / 'worker.lock').open('a') as lock:
            deadline = time.monotonic() + 10
            while True:
                try:
                    lock_file(lock, blocking=False)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise RuntimeError('后台锁仍被占用；请等待旧进程退出后重试，任务记录保持不变。')
                    time.sleep(.05)
        with (settings.workspace / 'worker-supervisor.log').open('ab') as log:
            worker_env = os.environ.copy()
            worker_env.setdefault('PYTHONUTF8', '1')
            worker_env.setdefault('PYTHONIOENCODING', 'utf-8')
            child = subprocess.Popen(python_command('cira.cli', '--config', str(settings.config_path), 'worker'),
                stdin=subprocess.DEVNULL, stdout=log, stderr=log, env=worker_env, **detached_process())
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            status = worker_status(settings)
            if status['running'] and not status['upgrade_required']:
                return {'started': True, **status}
            if child.poll() is not None:
                break
            time.sleep(.05)
        raise RuntimeError('新版后台未就绪；请查看 worker-supervisor.log 后重试。')


def create_app(settings):
    service = ExperimentService(settings)
    flow = ResearchController(service)
    knowledge = Knowledge(service.store)
    knowledge.import_directory(settings.knowledge_root)
    connections = Connections(settings)

    def own(study_id, run_id):
        if service.store.job(run_id)["study_id"] != study_id:
            raise ValueError("Run belongs to another study")

    def snapshot(study_id):
        from .agent.session import SessionStore
        spec = service.store.spec(study_id)
        jobs = service.store.jobs(study_id)
        runs = [{**service.summary(job), "spec": RunSpec.model_validate_json(job["spec"]).model_dump(mode="json"), "created": job["created"]} for job in jobs]
        directory = settings.workspace / "studies" / study_id
        report = json.loads((directory / "report.json").read_text(encoding="utf-8")) if (directory / "report.json").is_file() else None
        from .analysis import AnalysisQueue
        from .ssh_jobs import SSHJobs
        return {"spec": spec.model_dump(mode="json"), "state": service.store.state(study_id).model_dump(mode="json"),
                "ssh_jobs": SSHJobs(settings, study_id).summary() if settings.ssh_hosts else [],
                'analyses': AnalysisQueue(service).list(study_id),
                "runs": runs, "comparison": compare(service.store, [r["run_id"] for r in runs if r["spec"]["purpose"] == "search"]),
                "actions": actions(service.store, study_id), "report": report,
                "session": SessionStore(settings.workspace).snapshot(resolve_session(settings,study_id), limit=120),
                "watches": service.store.watches(study_id), "events": service.store.events(study_id),
                "budget": service.store.budget_snapshot(study_id),
                "files": sorted(name for name in REPORT_FILES if (directory / name).is_file()),
                "experience": knowledge.search(conditions={"modality": spec.backend}, limit=10)}

    def get(request):
        path, sid = request.path_params.get("path", ""), request.path_params.get("study_id")
        if path == "system":
            settings.refresh_api()
            return JSONResponse({"platform": platform.system(), "execution": settings.execution, "workspace": str(settings.workspace),
                "worker": worker_status(settings), "provider": settings.provider, "model": settings.model,
                "api_configured": bool(resolve_api_key(settings)), "api_key_env": settings.api_key_env,
                "api_format": settings.api_format, "api_profile_id": settings.api_profile_id,
                "api_enabled": settings.api_enabled, "runtime": "owned-python",
                'version':__version__,'protocol':'scientific-workflow-v1', 'code_identity': CODE_IDENTITY,
                'process': {'pid': os.getpid(), 'process_started': psutil.Process().create_time()},
                "ssh_hosts": list(settings.ssh_hosts),
                "cases": [{"case_id": key, "backend": value.get("backend", value.get("problem", {}).get("modality", "")), "problem": value.get("problem", {})} for key, value in settings.cases.items()]})
        if path == 'connections':
            return JSONResponse(connections.snapshot())
        if path == "studies":
            return JSONResponse(service.store.studies())
        if path == "experience":
            conditions = {"modality": request.query_params["modality"]} if request.query_params.get("modality") else None
            from .knowledge.archive import source_locations
            return JSONResponse(source_locations(service.store, knowledge.search(request.query_params.get("q", ""), conditions, limit=10)))
        if path == "results":
            return JSONResponse([{**service.summary(job), "study_id": job["study_id"], "spec": json.loads(job["spec"])} for job in service.store.jobs()])
        if sid:
            service.store.spec(sid)
            if path == 'research':
                from .research_view import snapshot as research_snapshot
                return JSONResponse(research_snapshot(service,sid))
            if path == 'live':
                from .agent.session import SessionStore
                parts=set(request.query_params.get('parts','session').split(','));result={}
                if 'study' in parts:
                    result.update(spec=service.store.spec(sid).model_dump(mode='json'),state=service.store.state(sid).model_dump(mode='json'),budget=service.store.budget_snapshot(sid))
                if 'jobs' in parts:result['runs']=[service.summary(job) for job in service.store.jobs(sid)]
                if 'session' in parts:result['session']=SessionStore(settings.workspace).snapshot(resolve_session(settings,sid),limit=100)
                if 'actions' in parts:result['actions']=actions(service.store,sid)
                if 'memory' in parts:result['experience']=knowledge.search(conditions={'modality':service.store.spec(sid).backend},limit=10)
                return JSONResponse(result)
            if path in {'diagnostic-view','profile'}:
                from .diagnostics.views import view, ViewSpec
                values=dict(request.query_params)
                for key in ('roi','start','end'):
                    if key in values:values[key]=json.loads(values[key])
                return JSONResponse(view(service,sid,ViewSpec.model_validate(values)))
            if path == 'diagnostic-descriptor':
                from .diagnostics.service import read_panels
                return JSONResponse(read_panels(service,sid,request.query_params['run_id'],request.query_params.get('evaluation_id')))
            if path == 'costs':
                from .agent.usage import report
                from .agent.session import SessionStore
                return JSONResponse(report(SessionStore(settings.workspace),resolve_session(settings,sid)))
            if path == 'panel-image':
                run_id=request.query_params['run_id']
                own(sid,run_id)
                from .diagnostics.service import diagnostic_result
                run,result=diagnostic_result(service,sid,run_id,request.query_params.get('evaluation_id'))
                image=Path(result.artifacts['panels_image']).resolve()
                if not image.is_relative_to(Path(run.output_dir).resolve()):raise ValueError('Image is outside the published run')
                return FileResponse(image,media_type='image/png',headers={'Cache-Control':'no-store'})
            if path == 'events':
                from .events import read_events
                return JSONResponse(read_events(service.store, sid, after=int(request.query_params.get('after', 0))))
            if path == 'evidence':
                from .evidence import EvidenceResolver
                return JSONResponse(EvidenceResolver(service, sid).resolve({'kind':request.query_params['kind'], 'id':request.query_params['id'], 'version':request.query_params.get('version')}))
            if path == "inspect":
                return JSONResponse({"case": service.inspect_case(sid), "algorithm": service.describe_algorithm(sid)})
            if path == "artifact":
                return JSONResponse(service.read_artifact(sid, request.query_params["run_id"], request.query_params["name"], 16000, offset=int(request.query_params.get("offset", 0))))
            if path == "history":
                from .agent.session import SessionStore
                sessions = SessionStore(settings.workspace)
                before = int(request.query_params.get("before", 9223372036854775807))
                with sessions.connect() as db:
                    rows = [dict(row) for row in db.execute("SELECT m.seq,m.message,m.created,t.provider,t.model FROM agent_messages m LEFT JOIN agent_turns t ON t.turn_id=m.turn_id WHERE m.session_id=? AND m.seq<? ORDER BY m.seq DESC LIMIT 100", (resolve_session(settings,sid), before))][::-1]
                for row in rows:
                    from .agent.messages import Message
                    row["message"] = Message.from_dict(json.loads(row["message"])).as_dict(include_image_data=False)
                return JSONResponse({"messages": rows, "before": rows[0]["seq"] if rows else None})
            if not path:
                return JSONResponse(snapshot(sid))
        raise KeyError("Unknown endpoint")

    def mutate(request, body):
        path, sid = request.path_params.get("path", ""), request.path_params.get("study_id")
        operation = request.path_params.get('operation')
        if operation is not None:
            if operation == 'save':
                return JSONResponse(connections.save(body))
            if operation == 'test':
                return JSONResponse(connections.probe(body))
            if operation == 'activate':
                return JSONResponse(connections.activate(body['id']))
            if operation == 'delete':
                return JSONResponse(connections.delete(body['id']))
            raise KeyError('Unknown connection operation')
        if path == "studies" and not sid:
            spec = StudySpec.model_validate(body)
            service.resolve(spec, RunProposal(run_id="intake-preview", seconds=spec.run_seconds))
            return JSONResponse(service.store.create_study(spec).model_dump(mode="json"), status_code=201)
        if path == "worker":
            return JSONResponse(ensure_worker(settings))
        if sid:
            service.store.spec(sid)
            if path == 'research':
                from .research_view import mutate as research_mutate
                return JSONResponse(research_mutate(service,sid,body))
            if path == "actions":
                return JSONResponse(launch(service, sid, Action.model_validate(body)), status_code=202)
            if path == "stop":
                from .agent.session import SessionStore
                return JSONResponse(SessionStore(settings.workspace).request_stop(resolve_session(settings,sid)))
            if path == "pause":
                return JSONResponse(flow.pause(sid, bool(body.get("paused", True))))
            if path == "attachment":
                content = body.get("content", "")
                name = Path(body.get("name", "note.txt")).name
                if not isinstance(content, str) or len(content.encode()) > 48000 or Path(name).suffix.lower() not in {".txt", ".md", ".json", ".csv", ".yaml", ".yml"}:
                    raise ValueError("Attach a text, Markdown, JSON, CSV or YAML file up to 48 KiB")
                from .agent.attachments import AttachmentStore
                return JSONResponse(AttachmentStore(settings.workspace, sid).save(name, content))
            if path == 'decision':
                from .analysis import AnalysisQueue
                queue = AnalysisQueue(service)
                if queue.get(body['analysis_id'])['study_id'] != sid:
                    raise ValueError('Analysis belongs to another study')
                queue.receive(body['analysis_id'], body['decision'])
                return JSONResponse(flow.apply_decision(body['analysis_id']))
            if path == 'correction':
                return JSONResponse(flow.correct(sid, body['text'], body.get('references', [])))
            if path in {'analysis-resume', 'analysis-cancel'}:
                from .analysis import AnalysisQueue
                queue = AnalysisQueue(service)
                if queue.get(body['analysis_id'])['study_id'] != sid:
                    raise ValueError('Analysis belongs to another study')
                result = queue.resume(body['analysis_id']) if path == 'analysis-resume' else queue.cancel(body['analysis_id'])
                queue.dispatch()
                return JSONResponse(result)
            if path == "cancel":
                own(sid, body["run_id"])
                return JSONResponse(service.cancel(body["run_id"]))
            # Only this researcher UI/CLI can change approvals or answer questions; no MCP tool can.
            if path == "policy":
                service.store.set_policy(sid, StudyPolicy.model_validate(body))
                return JSONResponse({"updated": sid})
            if path in {"plan", "answers"}:
                if any(a["status"] == "running" for a in actions(service.store, sid)):
                    raise ValueError("Wait for the active research command before editing")
                return JSONResponse(flow.revise_plan(sid, body) if path == "plan" else flow.answer(sid, body))
        raise KeyError("Unknown endpoint")

    async def api(request: Request):
        try:
            if request.method == "GET":
                if request.path_params.get('path')=='updates':
                    from .desktop_events import updates
                    return await updates(request,service)
                return await run_in_threadpool(get, request)
            # JSON plus a custom header prevents drive-by browser forms; no CORS is enabled.
            origin = request.headers.get("origin")
            if request.headers.get("x-research-client") != "desktop" or (origin and urlsplit(origin).netloc != request.headers.get("host")):
                return JSONResponse({"error": "Use the same-origin research desktop"}, status_code=403)
            raw = await request.body()
            study_action = "study_id" in request.path_params and request.path_params.get("path") == "actions"
            if not study_action and len(raw) > 65536:
                raise ValueError("Request exceeds 64 KiB")
            body = json.loads(raw) if raw.strip() else {}
            if request.path_params.get('operation') == 'smoke':
                return JSONResponse(await connections.smoke(body))
            return await run_in_threadpool(mutate, request, body)
        except (KeyError, FileNotFoundError) as exc:
            return JSONResponse({"error": str(exc)}, status_code=404)
        except (ValueError, sqlite3.IntegrityError, RuntimeError) as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    def file(request):
        sid, name = request.path_params["study_id"], request.path_params["name"]
        try:
            service.store.spec(sid)
            root = (settings.workspace / "studies" / sid).resolve()
            path = (root / name).resolve()
            if name not in REPORT_FILES or not path.is_relative_to(root) or not path.is_file():
                raise FileNotFoundError("Report artifact is not available")
            return FileResponse(path, headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})
        except (KeyError, FileNotFoundError) as exc:
            return JSONResponse({"error": str(exc)}, status_code=404)

    from contextlib import asynccontextmanager
    import asyncio
    from .session_runtime import SessionRuntime
    from .sessions_api import routes as session_routes
    from .scientific_api import routes as scientific_routes
    runtime=SessionRuntime(service)
    @asynccontextmanager
    async def lifespan(app):
        monitor=asyncio.create_task(runtime.monitor())
        try:yield
        finally:
            monitor.cancel()
            await asyncio.gather(monitor,return_exceptions=True)
            await runtime.close()
            from .agent.client_pool import ClientPool
            await ClientPool.close()
    compiled = WEB / 'app'
    from starlette.responses import HTMLResponse

    def _index_page(_request):
        index_html = compiled / "index.html"
        if index_html.is_file():
            return FileResponse(index_html, media_type="text/html")
        return HTMLResponse(
            "<!doctype html><meta charset='utf-8'><title>CIRA UI Build Required</title>"
            "<body style='font-family:system-ui,sans-serif;max-width:600px;margin:48px auto;line-height:1.6;color:#1e2723'>"
            "<h2>CIRA frontend assets are not built</h2>"
            "<p>Run <code>cd frontend &amp;&amp; npm ci &amp;&amp; npm run build</code> to generate "
            "<code>src/cira/web/app/</code>, or download a prebuilt desktop installer from GitHub Releases.</p>"
            "</body>",
            status_code=503,
        )

    app = Starlette(lifespan=lifespan,routes=[
        *scientific_routes(service),
        *session_routes(service,runtime),
        Route("/", _index_page),
        Route("/api/studies/{study_id}/files/{name}", file),
        Route("/api/studies/{study_id}/{path}", api, methods=["GET", "POST"]),
        Route("/api/studies/{study_id}", api),
        Route('/api/connections/{operation}', api, methods=['POST']),
        Route("/api/{path}", api, methods=["GET", "POST"]),
        Mount("/assets", StaticFiles(directory=WEB), name="assets"),
        *([Mount('/app',AppFiles(directory=compiled),name='app')] if compiled.exists() else []),
    ])
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "[::1]"])
    app.state.native_folder_picker=None
    app.state.native_picker_token=None
    app.state.native_connection=None
    return app


def serve(settings, *, port=8765, start_worker=True, open_browser=False):
    import uvicorn
    if start_worker:
        status = ensure_worker(settings)
        if status.get("message"):
            print(status["message"], flush=True)
    print(f"Research desktop: http://127.0.0.1:{port} (worker and jobs remain independent)", flush=True)
    if open_browser:
        import threading
        import webbrowser
        threading.Timer(1, lambda: webbrowser.open(f"http://127.0.0.1:{port}")).start()
    uvicorn.run(create_app(settings), host="127.0.0.1", port=port)
