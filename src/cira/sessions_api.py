"""Project, conversation and scientific-study controls for the desktop."""

import base64
import json
from pathlib import Path
import sqlite3
from urllib.parse import urlsplit, quote, unquote

from starlette.concurrency import run_in_threadpool
from starlette.responses import FileResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from .action_policy import ActionPolicy
from .agent.provider_capabilities import session_settings
from .agent.session import SessionBusy
from .agent.messages import Message
from .projects import resolve_session
from .sessions_projection import (
    attach_change_refs,
    build_snapshot,
    list_model_capabilities,
    list_session_events,
    stream_session_events,
)
from .task_reports import read as read_report, changes
from .turn_submissions import SteerConflict


def routes(service, runtime):
    settings = service.settings
    projects = runtime.projects
    sessions = projects.sessions

    async def _retire_session(sid, update_fields):
        # Fence new turns/inbox immediately before awaiting cancellation of background commands.
        updated = projects.update_session(sid, update_fields)
        if runtime.has_active_work(sid):
            await runtime.cancel(sid, wait_commands=True, all_tasks=True)
        return updated

    async def _cancel_project_sessions(pid):
        for archived_flag in (False, True):
            for row in projects.list_sessions(pid, archived=archived_flag):
                if runtime.has_active_work(row["id"]):
                    await runtime.cancel(row["id"], wait_commands=True, all_tasks=True)

    def _require(mapping, field):
        if field not in mapping:
            raise ValueError(f"Missing required field: {field}")
        return mapping[field]

    async def api(request, name):
        sid = request.path_params.get("sid")
        pid = request.path_params.get("pid")
        aid = request.path_params.get("aid")
        task_id = request.path_params.get("task_id")
        try:
            if request.method != "GET":
                origin = request.headers.get("origin")
                if (
                    request.headers.get("x-research-client") != "desktop"
                    or origin
                    and urlsplit(origin).netloc != request.headers.get("host")
                ):
                    return JSONResponse(
                        {"error": "Use the same-origin desktop"}, status_code=403
                    )
                if name == 'attachment' and request.headers.get('content-type', '').split(';')[0] == 'application/octet-stream':
                    from .agent.attachments import AttachmentStore
                    projects.session(sid)
                    store = AttachmentStore(settings.workspace, sid)
                    result = await store.upload(unquote(request.headers.get('x-attachment-name', '')), request.stream())
                    return JSONResponse(result, status_code=201)
                raw = await request.body()
                if name != "turns" and len(raw) > 65536:
                    raise ValueError("Request exceeds 64 KiB")
                body = json.loads(raw) if raw.strip() else {}
            else:
                body = {}
            if name == "projects":
                return JSONResponse(await run_in_threadpool(projects.list))
            if name == "open-project":
                root_uri = _require(body, "root_uri")
                if body.get("executor_id", "local") == "local":
                    root = Path(root_uri).expanduser().resolve()
                    if not any(
                        root.is_relative_to(p.expanduser().resolve())
                        for p in settings.project_roots
                    ):
                        raise PermissionError(
                            "Folder is outside server-approved project roots"
                        )
                return JSONResponse(
                    await run_in_threadpool(lambda: projects.open(**body)),
                    status_code=201,
                )
            if name == "project":
                if request.method == "DELETE":
                    await _cancel_project_sessions(pid)
                    return JSONResponse(projects.update(pid, {"removed": True}))
                if "root_uri" in body and projects.project(pid).executor_id == "local":
                    root = Path(body["root_uri"]).expanduser().resolve()
                    if not any(root.is_relative_to(p.expanduser().resolve()) for p in settings.project_roots):
                        raise PermissionError("Folder is outside server-approved project roots")
                return JSONResponse(
                    projects.project(pid).model_dump(mode="json")
                    if request.method == "GET"
                    else projects.update(pid, body)
                )
            if name == "archive-project-sessions":
                await _cancel_project_sessions(pid)
                return JSONResponse(projects.archive_sessions(pid))
            if name == "reveal-project":
                from .folder_picker import show_folder
                project = projects.project(pid)
                if project.executor_id != "local":
                    raise ValueError("服务器目录不在本地文件系统中")
                await run_in_threadpool(show_folder, project.root_uri)
                return JSONResponse({"opened": True})
            if name == "project-sessions":
                return JSONResponse(
                    projects.list_sessions(
                        pid, archived=request.query_params.get("archived") == "true"
                    )
                    if request.method == "GET"
                    else projects.create_session(pid, **body)
                )
            if name == "folders":
                from .folder_picker import list_folders
                return JSONResponse(await run_in_threadpool(
                    list_folders, settings.project_roots, request.query_params.get("path"),
                    request.query_params.get("show_hidden") == "true",
                ))
            if name == "session":
                if request.method == "DELETE":
                    return JSONResponse(await _retire_session(sid, {"deleted": True}))
                if projects.session(sid)["deleted"]:
                    raise KeyError("Chat was deleted")
                if request.method != "GET" and (body.get("archived") is True or body.get("deleted") is True):
                    return JSONResponse(await _retire_session(sid, body))
                return JSONResponse(
                    await run_in_threadpool(build_snapshot, service, runtime, sid)
                    if request.method == "GET"
                    else projects.update_session(sid, body)
                )
            if name == "session-settings":
                proposed = {**projects.session(sid)["settings"], **body}
                session_settings(
                    settings, {**projects.session(sid), "settings": proposed}
                )
                return JSONResponse(projects.set_settings(sid, body))
            if name == "session-permissions":
                return JSONResponse(
                    projects.set_permission(
                        sid,
                        _require(body, "permission_mode"),
                        confirmed=body.get("confirmed") is True,
                    )
                )
            if name == "turns":
                mode = (body.get("mode") or "auto").strip()
                attachment_ids = body.get("attachment_ids", ())
                prepared = None
                if attachment_ids:
                    prepared = await run_in_threadpool(runtime.prepare_attachments, sid, attachment_ids)
                return JSONResponse(
                    runtime.submit(
                        sid,
                        body.get("instruction", ""),
                        resume=body.get("resume", False),
                        attachment_ids=attachment_ids,
                        request_id=body.get("request_id"),
                        mode=mode,
                        expected_task_id=body.get("expected_task_id"),
                        expected_turn_id=body.get("expected_turn_id"),
                        expected_approval_id=body.get("expected_approval_id"),
                        prepared_attachments=prepared,
                    ),
                    status_code=202,
                )
            if name == "submission":
                projects.session(sid)
                if request.method == "DELETE":
                    return JSONResponse({
                        "submission": runtime.withdraw(sid, request.path_params["request_id"]),
                    })
                return JSONResponse({
                    "submission": runtime.submissions.read(sid, request.path_params["request_id"]),
                })
            if name == "submission-promote":
                projects.session(sid)
                return JSONResponse({
                    "submission": runtime.promote(sid, request.path_params["request_id"]),
                })
            if name == "stop":
                return JSONResponse(await runtime.cancel(sid))
            if name == "approval":
                with sessions.connect() as db:
                    owner = db.execute(
                        "SELECT a.session_id, i.status AS intent_status FROM action_approvals a "
                        "LEFT JOIN agent_intents i ON i.intent_id=a.intent_id WHERE a.id=?", (aid,)
                    ).fetchone()
                if owner is None:
                    raise KeyError("Unknown approval")
                gate = ActionPolicy(service, owner[0])
                if request.method == "GET":
                    return JSONResponse(gate.get(aid, history=True))
                if owner["intent_status"] == "waiting_approval" and runtime._is_running(owner[0]):
                    raise SessionBusy("这条审批正在处理，请刷新后重试")
                result = gate.decide(
                    aid, _require(body, "decision"), scope=body.get("scope", "once")
                )
                if result["changed"]:
                    sessions.append_event(
                        owner[0],
                        None,
                        aid,
                        {
                            "type": "approval.resolved",
                            "approval_id": aid,
                            "status": result["status"],
                        },
                    )
                waiting = False
                with sessions.connect() as db:
                    waiting = bool(
                        db.execute(
                            "SELECT 1 FROM agent_intents WHERE intent_id=? AND status='waiting_approval'",
                            (result["intent_id"],),
                        ).fetchone()
                    )
                running = (
                    owner[0] in runtime.running and not runtime.running[owner[0]].done()
                )
                if (
                    body.get("resume", True)
                    and result["status"] in {"approved", "denied"}
                    and (
                        result["changed"]
                        or waiting
                        and not running
                        or result["intent_id"].startswith(("workflow-", "playbook:"))
                    )
                ):
                    if result["intent_id"].startswith("workflow-"):
                        from .domain_flows.research import ResearchController

                        await run_in_threadpool(
                            ResearchController(service).apply_decision, result["intent_id"][9:]
                        )
                    elif result["intent_id"].startswith("playbook:"):
                        from .knowledge.playbooks import Playbooks

                        execution_id = result["intent_id"][9:].rsplit(":", 1)[0]
                        with service.store.connect() as db:
                            execution = db.execute(
                                "SELECT * FROM playbook_executions WHERE execution_id=?",
                                (execution_id,),
                            ).fetchone()
                        if execution is None:
                            raise KeyError(f"Unknown playbook execution: {execution_id}")
                        await Playbooks(service).execute(
                            execution["study_id"],
                            execution["playbook_id"],
                            execution_id,
                            version=execution["version"],
                            variables=json.loads(execution["variables"]),
                        )
                    elif result["intent_id"].startswith("mcp-"):
                        from .tools import resume_approval

                        await resume_approval(service, result)
                    else:
                        runtime.submit(owner[0], resume=True)
                return JSONResponse(result)
            if name == "model-capabilities":
                return JSONResponse(list_model_capabilities(settings))
            if name == 'native-connection':
                if request.headers.get('x-cira-native') != request.app.state.native_picker_token or request.app.state.native_connection is None:
                    raise PermissionError('Native connection controls are unavailable')
                await run_in_threadpool(request.app.state.native_connection)
                return JSONResponse({'opened':True})
            if name == "native-folder":
                picker = request.app.state.native_folder_picker
                if picker is None:
                    raise KeyError("Native folder picker is unavailable")
                if (
                    request.headers.get("x-cira-native")
                    != request.app.state.native_picker_token
                ):
                    raise PermissionError("Invalid native capability")
                return JSONResponse(await run_in_threadpool(picker))
            if name == "choose-folder":
                from .folder_picker import choose_folder
                selected = await run_in_threadpool(choose_folder)
                if selected:
                    chosen = Path(selected).resolve()
                    if not any(chosen.is_relative_to(root) for root in settings.project_roots):
                        settings.project_roots.append(chosen)
                return JSONResponse({"path": selected})
            if name == "costs":
                from .agent.usage import report

                projects.session(sid)
                return JSONResponse(report(sessions, sid))
            if name == "evidence":
                kind = request.query_params["kind"]
                ref = request.query_params["id"]
                session = projects.session(sid)
                offset = int(request.query_params.get("offset", "0"))
                if kind == "artifact" and ref.startswith("artifact-"):
                    from .agent.context import Artifacts
                    with sessions.connect() as db:
                        owned = db.execute('SELECT 1 FROM agent_artifacts WHERE session_id=? AND artifact_id=?', (sid,ref)).fetchone()
                    if owned:
                        return JSONResponse(Artifacts(sessions,sid,session['settings']['active_study_id']).read(ref,offset))
                if kind == "history" and (ref.startswith(sid+':') or ref.isdigit()):
                    sequence = ref.removeprefix(sid + ":")
                    with sessions.connect() as db:
                        row = db.execute(
                            "SELECT message FROM agent_messages WHERE session_id=? AND seq=?",
                            (sid, sequence),
                        ).fetchone()
                    if row is None:
                        raise KeyError("History is not in this session")
                    text = json.dumps(
                        Message.from_dict(json.loads(row[0])).as_dict(include_image_data=False),
                        ensure_ascii=False,
                    )
                    return JSONResponse(
                        {
                            "text": text[offset : offset + 4000],
                            "next_offset": offset + 4000,
                            "has_more": len(text) > offset + 4000,
                        }
                    )
                from .evidence import EvidenceResolver

                study_id = session["settings"]["active_study_id"]
                return JSONResponse(
                    EvidenceResolver(service, study_id, project_id=session['project_id'], session_id=sid).resolve(
                        {"kind": kind, "id": ref}, offset=offset
                    )
                )
            if name == "context-artifact":
                from .agent.context import Artifacts

                with sessions.connect() as db:
                    row = db.execute(
                        "SELECT study_id FROM agent_artifacts WHERE session_id=? AND artifact_id=?",
                        (sid, request.path_params["artifact_id"]),
                    ).fetchone()
                if row is None:
                    raise KeyError("Artifact is not published to this session")
                return JSONResponse(
                    Artifacts(sessions, sid, row[0]).read(
                        request.path_params["artifact_id"],
                        int(request.query_params.get("offset", "0")),
                    )
                )
            if name == "study-approval":
                study_id = request.path_params["study_id"]
                if resolve_session(settings, study_id) != sid:
                    raise PermissionError(
                        "Only the owning session can authorize this study"
                    )
                from .policy import approve, current_approval
                from .provenance import read_contract

                spec = service.store.spec(study_id)
                if request.method == "GET":
                    approval = current_approval(service.store, study_id)
                    return JSONResponse(
                        {
                            "spec": spec.model_dump(mode="json"),
                            "contract": read_contract(service.store, study_id),
                            "approval": approval.model_dump(mode="json")
                            if approval
                            else None,
                        }
                    )
                policy = spec.policy.model_copy(
                    update={"enabled": True, "approved_by": body["approval"]["actor"]}
                )
                result = approve(service.store, study_id, body["approval"])
                service.store.set_policy(study_id, policy)
                sessions.append_event(
                    sid,
                    None,
                    study_id,
                    {
                        "type": "study.approved",
                        "study_id": study_id,
                        "revision": result["revision"],
                    },
                )
                if body.get("start"):
                    from .domain_flows.research import ResearchController
                    from .desktop import ensure_worker

                    flow = ResearchController(service)
                    flow.authorize_goal(study_id)
                    await run_in_threadpool(flow.advance, study_id)
                    ensure_worker(settings)
                return JSONResponse(result)
            if name == "report":
                return JSONResponse(read_report(settings, task_id))
            if name == "changes":
                return JSONResponse(
                    {"task_id": task_id, "changes": changes(settings, task_id)}
                )
            if name in {"project-image", "project-report", "project-download"}:
                from .agent.workspace_tools import Workspace
                workspace = Workspace(settings, sid)
                path = request.query_params["path"]
                headers = {"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"}
                if name == "project-download" and workspace.project.executor_id == "local":
                    from .agent.workspace_io import download_file, resolve
                    if not workspace.project.trusted:
                        raise PermissionError("Project trust is required for file access")
                    file = download_file(resolve(workspace.project.root_uri, path))
                    return FileResponse(file, filename=file.name, media_type="application/octet-stream", headers=headers)
                result = await run_in_threadpool(workspace.operation, name.removeprefix("project-"), {"path": path})
                if name == "project-download":
                    headers["Content-Disposition"] = "attachment; filename*=UTF-8''" + quote(result["name"])
                    return Response(base64.b64decode(result["data"]), media_type="application/octet-stream", headers=headers)

                if name == "project-report":
                    return JSONResponse(result, headers=headers)
                return Response(base64.b64decode(result["data"]), media_type=result["mime"],
                                headers=headers)
            if name == 'attachment-preview':
                from .agent.attachments import AttachmentStore
                projects.session(sid)
                path, mime = await run_in_threadpool(
                    AttachmentStore(settings.workspace, sid).image_preview, request.path_params['attachment_id'])
                return FileResponse(path, media_type=mime,
                                    headers={'X-Content-Type-Options': 'nosniff', 'Cache-Control': 'private, no-store'})
            if name == 'attachment-original':
                from .agent.attachments import AttachmentStore
                projects.session(sid)
                path, filename, mime = AttachmentStore(settings.workspace, sid).original(request.path_params['attachment_id'])
                return FileResponse(path, filename=filename, media_type=mime,
                                    headers={'X-Content-Type-Options': 'nosniff'})
            if name == "attachment":
                from .agent.attachments import AttachmentStore, pending_attachments

                projects.session(sid)
                if request.method == "GET":
                    return JSONResponse(await run_in_threadpool(pending_attachments, settings, sid))
                return JSONResponse(
                    AttachmentStore(settings.workspace, sid).save(
                        body["name"], body["content"]
                    )
                )
            if name == "messages":
                projects.session(sid)
                before = int(request.query_params.get("before", "9223372036854775807"))
                with sessions.connect() as db:
                    rows = [
                        dict(r)
                        for r in db.execute(
                            "SELECT * FROM agent_messages WHERE session_id=? AND seq<? ORDER BY seq DESC LIMIT 60",
                            (sid, before),
                        )
                    ][::-1]
                for row in rows:
                    row["message"] = Message.from_dict(
                        json.loads(row["message"])
                    ).as_dict(include_image_data=False)
                ids = list({r["turn_id"] for r in rows if r["turn_id"]})
                turns, intents = [], []
                if ids:
                    marks = ",".join("?" for _ in ids)
                    with sessions.connect() as db:
                        turns = [
                            dict(r)
                            for r in db.execute(
                                "SELECT t.*,l.task_id,COALESCE(json_extract(l.profile,'$.origin'),'user') AS origin "
                                "FROM agent_turns t LEFT JOIN task_turns l USING(turn_id) WHERE t.turn_id IN ("
                                + marks
                                + ")",
                                ids,
                            )
                        ]
                        attach_change_refs(db, turns)
                        failed_turns = [
                            turn["turn_id"]
                            for turn in turns
                            if turn["finish_reason"] in {"model_error", "tool_error", "runtime_error"}
                        ]
                        if failed_turns:
                            fmarks = ",".join("?" for _ in failed_turns)
                            errors = {
                                row["turn_id"]: json.loads(row["event"]).get("diagnostic")
                                for row in db.execute(
                                    f"SELECT turn_id,event FROM agent_events WHERE turn_id IN ({fmarks}) AND json_extract(event,'$.type')='error' ORDER BY seq",
                                    failed_turns,
                                )
                            }
                            for turn in turns:
                                if turn["finish_reason"] in {"model_error", "tool_error", "runtime_error"}:
                                    turn["error"] = errors.get(turn["turn_id"])
                        intents = [
                            dict(r)
                            for r in db.execute(
                                "SELECT * FROM agent_intents WHERE turn_id IN ("
                                + marks
                                + ")",
                                ids,
                            )
                        ]
                for intent in intents:
                    intent["arguments"] = json.loads(intent["arguments"])
                    intent["result"] = (
                        json.loads(intent["result"]) if intent["result"] else None
                    )
                return JSONResponse(
                    {
                        "messages": rows,
                        "turns": turns,
                        "intents": intents,
                        "before": rows[0]["seq"] if rows else None,
                    }
                )
            if name == "session-events":
                metadata = projects.session(sid)
                def _parse_cursor(raw_value):
                    try:
                        return max(0, int((raw_value or "0").strip() or "0"))
                    except ValueError:
                        return 0
                after = max(
                    _parse_cursor(request.query_params.get("after", "0")),
                    _parse_cursor(request.headers.get("last-event-id", "0")),
                )
                if request.query_params.get("stream") != "1":
                    return JSONResponse(
                        {
                            "events": list_session_events(
                                projects, sid, after, project_id=metadata["project_id"]
                            )
                        }
                    )

                return StreamingResponse(
                    stream_session_events(
                        request, runtime, sid, metadata["project_id"], after
                    ),
                    media_type="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
                )
            raise KeyError("Unknown endpoint")
        except (KeyError, FileNotFoundError) as exc:
            message = exc.args[0] if isinstance(exc, KeyError) and exc.args else str(exc)
            return JSONResponse({"error": str(message)}, status_code=404)
        except PermissionError as exc:
            return JSONResponse({"error": str(exc)}, status_code=403)
        except SteerConflict as exc:
            return JSONResponse({"error": str(exc), "code": exc.code, "current": exc.current}, status_code=409)
        except SessionBusy as exc:
            return JSONResponse({"error": str(exc)}, status_code=409)
        except (ValueError, RuntimeError, sqlite3.IntegrityError) as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    def endpoint(name):
        async def handle(request):
            return await api(request, name)

        return handle

    return [
        Route(path, endpoint(name), methods=methods, name=name)
        for path, methods, name in [
            ("/api/projects", ["GET"], "projects"),
            ("/api/projects/open", ["POST"], "open-project"),
            ("/api/folders", ["GET"], "folders"),
            ("/api/projects/{pid}/sessions", ["GET", "POST"], "project-sessions"),
            ("/api/projects/{pid}", ["GET", "PATCH", "DELETE"], "project"),
            ("/api/projects/{pid}/archive-sessions", ["POST"], "archive-project-sessions"),
            ("/api/projects/{pid}/reveal", ["POST"], "reveal-project"),
            ("/api/sessions/{sid}/settings", ["PATCH"], "session-settings"),
            ("/api/sessions/{sid}/permissions", ["POST"], "session-permissions"),
            ("/api/sessions/{sid}/turns", ["POST"], "turns"),
            ("/api/sessions/{sid}/submissions/{request_id}", ["GET", "DELETE"], "submission"),
            ("/api/sessions/{sid}/submissions/{request_id}/promote", ["POST"], "submission-promote"),
            ("/api/sessions/{sid}/stop", ["POST"], "stop"),
            ("/api/sessions/{sid}/events", ["GET"], "session-events"),
            ("/api/sessions/{sid}/messages", ["GET"], "messages"),
            ("/api/sessions/{sid}/project-download", ["GET"], "project-download"),
            ("/api/sessions/{sid}/project-report", ["GET"], "project-report"),
            ("/api/sessions/{sid}/project-image", ["GET"], "project-image"),
            ("/api/sessions/{sid}/attachments", ["GET", "POST"], "attachment"),
            ("/api/sessions/{sid}/attachments/{attachment_id}/original", ["GET"], "attachment-original"),
            ("/api/sessions/{sid}/attachments/{attachment_id}/preview", ["GET"], "attachment-preview"),
            ("/api/sessions/{sid}", ["GET", "PATCH", "DELETE"], "session"),
            (
                "/api/sessions/{sid}/artifacts/{artifact_id}",
                ["GET"],
                "context-artifact",
            ),
            ("/api/sessions/{sid}/costs", ["GET"], "costs"),
            ("/api/sessions/{sid}/evidence", ["GET"], "evidence"),
            (
                "/api/sessions/{sid}/studies/{study_id}/approval",
                ["GET", "POST"],
                "study-approval",
            ),
            ("/api/approvals/{aid}/decide", ["POST"], "approval"),
            ("/api/approvals/{aid}", ["GET"], "approval"),
            ("/api/model-capabilities", ["GET"], "model-capabilities"),
            ("/api/tasks/{task_id}/report", ["GET"], "report"),
            ("/api/native/folder", ["POST"], "native-folder"),
            ('/api/native/connection', ['POST'], 'native-connection'),
            ("/api/folders/choose", ["POST"], "choose-folder"),
            ("/api/tasks/{task_id}/changes", ["GET"], "changes"),
        ]
    ]
