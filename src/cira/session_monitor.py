"""Background command collection, inbox delivery, and task command cancellation.

Separated from `session_runtime.py` so the core runtime focuses on turn execution,
steering/interruption state, and cancellation while this module owns the periodic
durable-receipt wakeup loop.
"""

import asyncio
import json
import time

from .agent.session import SessionBusy


async def monitor_loop(runtime):
    """Poll durable command/workflow receipts and wake idle sessions."""
    while True:
        try:
            await monitor_cycle(runtime)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            # A transient disk/DB fault must not permanently kill result delivery.
            runtime.monitor_health.update(status="degraded", last_error=type(error).__name__)
        await asyncio.sleep(1)


async def monitor_cycle(runtime):
    from .command_jobs import collect

    runtime.monitor_health.update(status="healthy", checked_at=time.time())
    try:
        await asyncio.to_thread(collect, runtime.service)
    except asyncio.CancelledError:
        raise
    except Exception as error:
        runtime.monitor_health.update(status="degraded", last_collect_error=type(error).__name__)

    now = time.monotonic()
    runtime._inbox_retry = {key: until for key, until in runtime._inbox_retry.items() if until > now}
    running = [sid for sid, task in runtime.running.items() if not task.done()]
    excluded = list(runtime._inbox_retry)
    filters, args = [], []
    if running:
        filters.append("i.session_id NOT IN (" + ",".join("?" for _ in running) + ")")
        args.extend(running)
    if excluded:
        filters.append("i.id NOT IN (" + ",".join("?" for _ in excluded) + ")")
        args.extend(excluded)
    with runtime.projects.sessions.connect() as db:
        inbox = [
            dict(r)
            for r in db.execute(
                "SELECT i.* FROM session_inbox i JOIN sessions s ON s.id=i.session_id "
                "WHERE i.consumed=0 AND s.archived=0 AND s.deleted=0 "
                "AND NOT EXISTS (SELECT 1 FROM agent_turns t WHERE t.session_id=i.session_id "
                "AND t.finish_reason='waiting_approval') "
                "AND NOT EXISTS (SELECT 1 FROM turn_submissions q WHERE q.session_id=i.session_id "
                "AND q.status IN ('queued_steer','queued_interrupt','applying')) "
                + ("AND " + " AND ".join(filters) + " " if filters else "")
                + "ORDER BY i.created LIMIT 20",
                args,
            )
        ]

    for entry in inbox:
        sid = entry["session_id"]
        if sid in runtime.running and not runtime.running[sid].done():
            continue
        try:
            session = runtime.projects.session(sid)
            if session["archived"] or session["deleted"]:
                continue
            with runtime.projects.sessions.connect() as db:
                if db.execute(
                    "SELECT 1 FROM agent_turns WHERE session_id=? AND finish_reason='waiting_approval'",
                    (sid,),
                ).fetchone():
                    continue
                if db.execute(
                    "SELECT 1 FROM turn_submissions WHERE session_id=? AND status IN ('queued_steer','queued_interrupt','applying') LIMIT 1",
                    (sid,),
                ).fetchone():
                    continue
            if runtime.projects.task(entry["task_id"])["status"] == "cancelled":
                with runtime.projects.sessions.connect() as db:
                    db.execute(
                        "UPDATE session_inbox SET consumed=2 WHERE id=?",
                        (entry["id"],),
                    )
                continue
            if runtime._is_stopping(sid):
                # An older task is still finishing stop cleanup; defer rather than dropping a fresh receipt.
                runtime._inbox_retry[entry["id"]] = time.monotonic() + 1
                continue
            if entry["kind"] == "workflow.completed":
                from .scientific_store import Records

                payload = json.loads(entry["body"])
                workflow = Records(runtime.service.settings).get("workflow", payload["workflow_id"])
                visibility = (workflow or payload).get(
                    "visibility",
                    "local_sensitive" if payload.get("results") else "synthetic_public",
                )
                if visibility not in runtime.service.settings.model_external_classes:
                    runtime._note_analysis_blocked(entry, visibility, (workflow or payload).get("status"))
                    runtime._inbox_retry[entry["id"]] = time.monotonic() + 5
                    continue  # Local UI evidence remains available; do not send it to a model.
            external_event = (
                entry["id"],
                {
                    "kind": entry["kind"],
                    "task_id": entry["task_id"],
                    "result": json.loads(entry["body"]),
                },
            )
            instruction = (
                "A durable command completed for this task. Read command_status, assess the result, "
                "then continue while strictly following all updated user instructions for this task. Do not repeat the command."
            )
            if entry["kind"] == "ssh.completed":
                instruction = (
                    "A durable SSH command completed for this task. Read ssh_status, assess the result, "
                    "then continue while strictly following all updated user instructions for this task. Do not repeat the command."
                )
            if entry["kind"] == "workflow.completed":
                workflow_id = json.loads(entry["body"])["workflow_id"]
                instruction = (
                    f"Scientific workflow {workflow_id} completed. Use read_workflow to read its evaluated results. "
                    "Strictly follow all updated user instructions for this task (for example, do not propose or start new runs if the user asked not to). "
                    "Present the reconstruction metrics and physical tradeoffs directly in positive scientific prose with a clean comparison table, keeping low-level configuration in the linked details. "
                    "When a controlled follow-up experiment is informative and consistent with user instructions, call propose_followup for user review."
                )
            runtime.submit(
                sid,
                instruction,
                task_id=entry["task_id"],
                origin="workflow" if entry["kind"] == "workflow.completed" else "receipt",
                inbox_id=entry["id"],
                external_event=external_event,
            )
        except SessionBusy:
            runtime._inbox_retry[entry["id"]] = time.monotonic() + 1
        except Exception as error:
            runtime._inbox_retry[entry["id"]] = time.monotonic() + 5
            runtime.monitor_health.update(
                status="degraded",
                last_inbox_error=type(error).__name__,
                last_failed_inbox=entry["id"],
            )


def note_analysis_blocked(runtime, entry, visibility, status=None):
    """A local completion notice must not require exporting scientific data."""
    sessions = runtime.projects.sessions
    with sessions.connect() as db:
        exists = db.execute(
            "SELECT 1 FROM agent_events WHERE session_id=? AND json_extract(event,'$.type')='workflow.analysis_blocked' "
            "AND json_extract(event,'$.inbox_id')=?",
            (entry["session_id"], entry["id"]),
        ).fetchone()
    if exists:
        return
    payload = json.loads(entry["body"])
    status = status or payload.get("status")
    outcome = {
        "completed": "计算已完成",
        "completed_with_failures": "计算已结束，部分步骤未成功",
    }.get(status, "计算已结束")
    sessions.append_event(
        entry["session_id"],
        None,
        entry["id"],
        {
            "type": "workflow.analysis_blocked",
            "inbox_id": entry["id"],
            "task_id": entry["task_id"],
            "workflow_id": payload["workflow_id"],
            "visibility": visibility,
            "status": status,
            "text": outcome
            + "，结果和状态可在工作流卡片中查看。当前数据未获准发送给外部模型，自动分析已暂停；数据仍保留在当前工作台。",
        },
    )


async def cancel_commands(runtime, sid, task_id):
    """Cancel durable local and SSH commands owned by a cancelled task."""
    from .command_jobs import ProjectCommands
    from .ssh_jobs import SSHJobs, TERMINAL

    settings = runtime.service.settings
    managers = [ProjectCommands(settings, sid, task_id=task_id)]
    managers.extend(
        SSHJobs(settings, folder.name, sid)
        for folder in (settings.workspace / "ssh-jobs").glob("*")
        if folder.is_dir()
    )
    for jobs in managers:
        for path in jobs.directory.glob("*.json"):
            row = json.loads(path.read_text(encoding="utf-8"))
            if row.get("task_id") != task_id or row["status"] in TERMINAL:
                continue
            try:
                await asyncio.to_thread(jobs.cancel, row["job_id"])
            except (OSError, ValueError, RuntimeError) as exc:
                jobs._update(
                    row["job_id"],
                    auto_resume=False,
                    last_error="Cancellation failed: " + str(exc),
                )
            runtime.projects.sessions.append_event(
                sid,
                None,
                task_id,
                {"type": "command.updated", "task_id": task_id, "job_id": row["job_id"]},
            )
