"""Read-only session projections, capability listing, and SSE streaming helpers."""

import asyncio
import json
import time

from starlette.concurrency import run_in_threadpool

from .action_policy import ActionPolicy
from .agent.messages import Message
from .agent.provider_capabilities import profile, session_settings
from .agent.window_policy import WindowPolicy
from .connections import API_FIELDS, Connection, Connections
from .project_models import EventEnvelope, SessionSettings
from .task_reports import change_refs, file_changes, inspector, read as read_report


def build_envelope(sid, project_id, event, sequence, turn_id, task_id, created, *, ephemeral=False):
    kind = event["type"]
    if kind == "response_complete":
        event = {
            **event,
            "reply": {
                **event["reply"],
                "message": Message.from_dict(event["reply"]["message"]).as_dict(
                    include_image_data=False
                ),
            },
        }
    if kind == "text_delta":
        kind = "turn.progress"
    if kind == "tool_progress":
        kind = {
            "dispatched": "tool.started",
            "completed": "tool.completed",
            "waiting_approval": "approval.requested",
            "denied": "tool.denied",
        }.get(event["stage"], "tool.updated")
    return EventEnvelope(
        event_id=event.get("stream_id") or "agent-" + str(sequence),
        sequence=sequence,
        project_id=project_id,
        session_id=sid,
        task_id=task_id or event.get("task_id"),
        turn_id=turn_id,
        step_id=event.get("call_id"),
        occurred_at=created,
        kind=kind,
        payload=event,
        ephemeral=ephemeral,
    ).model_dump(mode="json")


def list_session_events(projects, sid, after=0, limit=200, *, project_id=None):
    sessions = projects.sessions
    if project_id is None:
        project_id = projects.session(sid)["project_id"]
    with sessions.connect() as db:
        rows = [
            dict(r)
            for r in db.execute(
                "SELECT e.*,l.task_id FROM agent_events e LEFT JOIN task_turns l USING(turn_id) "
                "WHERE e.session_id=? AND e.seq>? ORDER BY e.seq LIMIT ?",
                (sid, after, limit),
            )
        ]
    return [
        build_envelope(
            sid,
            project_id,
            json.loads(row["event"]),
            row["seq"],
            row["turn_id"],
            row["task_id"],
            row["created"],
        )
        for row in rows
    ]


def attach_change_refs(db, turns):
    task_ids = {turn["task_id"] for turn in turns if turn.get("task_id")}
    if not task_ids:
        return
    marks = ",".join("?" for _ in task_ids)
    refs = {}
    for task_id, anchor, payload in db.execute(
        f"SELECT task_id,json_extract(body,'$.trace_anchor'),json_extract(body,'$.change_refs') "
        f"FROM task_reports WHERE task_id IN ({marks})",
        tuple(task_ids),
    ):
        items = json.loads(payload) if payload else []
        # Older reports stored one reference per tool call.
        if len({item["path"] for item in items}) != len(items):
            items = change_refs(file_changes(db, task_id))
        refs[anchor] = items
    for turn in turns:
        turn["change_refs"] = refs.get(turn["turn_id"], [])


def build_snapshot(service, runtime, sid):
    settings = service.settings
    projects = runtime.projects
    sessions = projects.sessions
    metadata = projects.session(sid)
    # Start replay before reading the projections. A completion committed
    # during this snapshot may be replayed twice, but must never be skipped.
    with sessions.connect() as db:
        cursor = db.execute(
            "SELECT COALESCE(MAX(seq),0) FROM agent_events WHERE session_id=?", (sid,)
        ).fetchone()[0]
    selected, caps, window = session_settings(settings, metadata)
    data = sessions.snapshot(sid, limit=100)
    with sessions.connect() as db:
        attach_change_refs(db, data["turns"])
        delivery_notices = [
            json.loads(row[0])
            for row in db.execute(
                "SELECT e.event FROM agent_events e JOIN session_inbox i ON i.id=json_extract(e.event,'$.inbox_id') "
                "WHERE e.session_id=? AND i.consumed=0 AND json_extract(e.event,'$.type')='workflow.analysis_blocked' "
                "ORDER BY e.seq DESC LIMIT 20",
                (sid,),
            )
        ]
        context = db.execute(
            "SELECT c.measurement,c.calibration FROM agent_context_metrics c JOIN agent_request_details d USING(request_id) "
            "WHERE c.session_id=? AND json_extract(d.body,'$.role') IN ('main','analysis') ORDER BY c.rowid DESC LIMIT 1",
            (sid,),
        ).fetchone()
        tasks = [
            dict(r)
            for r in db.execute(
                "SELECT * FROM tasks WHERE session_id=? ORDER BY created DESC LIMIT 20",
                (sid,),
            )
        ]
        linked = [
            r[0]
            for r in db.execute(
                "SELECT study_id FROM session_studies WHERE project_id=?",
                (metadata["project_id"],),
            )
        ]
    live = runtime.live_snapshot(sid)
    for turn in data["turns"]:
        if turn["turn_id"] == live.get("turn_id") and not turn["finish_reason"]:
            turn["partial_text"] = live["partial_text"]
    measurement = json.loads(context[0]) if context else {}
    calibration = json.loads(context[1]) if context and context[1] else {}
    used = calibration.get("actual_input_tokens")
    if used is None:
        parts = measurement.get("components", {})
        used = measurement.get("total", 0) - parts.get("output_reserve", 0) - parts.get("margin", 0)
    window.update(
        WindowPolicy.evaluate(
            used, window["working_window_tokens"], window["output_reserve"], window["safety_margin"]
        )
    )
    return {
        "metadata": metadata,
        "project": projects.project(metadata["project_id"]).model_dump(mode="json"),
        **data,
        "approvals": ActionPolicy(service, sid, selected).list(),
        "capabilities": caps,
        "window": window,
        "context": {
            "measurement": json.loads(context[0]),
            "calibration": json.loads(context[1]) if context[1] else None,
        }
        if context
        else None,
        "cursor": cursor,
        "live_cursor": live.get("created", 0),
        "tasks": tasks,
        "submissions": runtime.submissions.list(sid),
        "steering": runtime.steering_state(sid),
        "delivery_notices": [
            notice
            for notice in delivery_notices
            if notice["visibility"] not in settings.model_external_classes
        ],
        "report": read_report(settings, metadata["active_task_id"])
        if metadata["active_task_id"]
        else None,
        "linked_study_ids": linked,
        "inspector": inspector(settings, sid),
    }


def list_model_capabilities(settings):
    result = []
    for saved in Connections(settings).data()["profiles"]:
        copy = settings.model_copy(deep=True)
        connection = Connection.model_validate(saved)
        for field_name in API_FIELDS:
            setattr(copy, field_name, getattr(connection, field_name))
        result.append(
            {
                "connection_id": connection.id,
                "name": connection.name,
                **profile(copy),
            }
        )
    return {
        "profiles": result,
        "window_profiles": [65536, 131072, 262144],
        "defaults": SessionSettings().model_dump(
            include={"working_window_tokens", "output_reserve", "safety_margin"}
        ),
        "executors": ["local", *settings.ssh_hosts],
    }


async def stream_session_events(request, runtime, sid, project_id, after):
    projects = runtime.projects
    sessions = projects.sessions
    cursor = after
    queue = runtime.subscribe(sid)
    next_poll, keepalive = 0.0, time.monotonic()
    idle_polls = 0
    with sessions.watch_events(sid) as durable_signal:
        try:
            while not await request.is_disconnected():
                now = time.monotonic()
                if now >= next_poll or durable_signal.is_set():
                    durable_signal.clear()
                    batch = await run_in_threadpool(
                        list_session_events, projects, sid, cursor, project_id=project_id
                    )
                    for event in batch:
                        cursor = event["sequence"]
                        yield "id: " + str(cursor) + "\ndata: " + json.dumps(event, ensure_ascii=False) + "\n\n"
                        keepalive = time.monotonic()
                    idle_polls = 0 if batch else min(idle_polls + 1, 8)
                    if len(batch) >= 200:
                        next_poll = 0.0
                        continue
                    active_turn = sid in runtime.running and not runtime.running[sid].done()
                    interval = 0.25 if (batch or active_turn or idle_polls < 4) else 2.0
                    next_poll = time.monotonic() + interval
                drained = False
                while True:
                    try:
                        value = queue.get_nowait()
                    except asyncio.QueueEmpty:
                        break
                    drained = True
                    event = build_envelope(
                        sid, project_id, value, cursor, value["turn_id"], None, value["created"], ephemeral=True
                    )
                    yield "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"
                    keepalive = time.monotonic()
                    idle_polls = 0
                if drained or durable_signal.is_set():
                    continue
                wait_s = max(0.001, next_poll - time.monotonic())
                queue_task = asyncio.create_task(queue.get())
                signal_task = asyncio.create_task(durable_signal.wait())
                try:
                    done, pending_tasks = await asyncio.wait(
                        {queue_task, signal_task},
                        timeout=wait_s,
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    for pending_task in pending_tasks:
                        pending_task.cancel()
                    if pending_tasks:
                        await asyncio.gather(*pending_tasks, return_exceptions=True)
                    if queue_task.done() and not queue_task.cancelled() and queue_task.exception() is None:
                        value = queue_task.result()
                        event = build_envelope(
                            sid, project_id, value, cursor, value["turn_id"], None, value["created"], ephemeral=True
                        )
                        yield "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"
                        keepalive = time.monotonic()
                        idle_polls = 0
                    elif not done and time.monotonic() - keepalive >= 15:
                        yield ": keepalive\n\n"
                        keepalive = time.monotonic()
                except BaseException:
                    for task in (queue_task, signal_task):
                        if not task.done():
                            task.cancel()
                    await asyncio.gather(queue_task, signal_task, return_exceptions=True)
                    raise
        finally:
            runtime.unsubscribe(sid, queue)
