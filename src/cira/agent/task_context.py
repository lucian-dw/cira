"""Bounded project/task facts for ordinary dialogue without a synthetic Study."""

import json
from .messages import Message
from ..projects import Projects
from ..project_models import TaskCheckpoint
from ..research_contracts import ResearchUnderstanding
from ..ssh_jobs import TERMINAL


def _clean_user_text(raw: str) -> str:
    return (raw or "").split("\nSelected attachments (source data):", 1)[0].strip()


def task_instructions(sessions, sid: str, task_id: str | None, *, min_seq: int = 0) -> list[dict]:
    """Return ordered delivered human instructions (original user + steer turns) for one task."""
    if not task_id:
        return []
    with sessions.connect() as db:
        rows = db.execute(
            "SELECT m.seq, m.turn_id, m.message, "
            "COALESCE(json_extract(l.profile,'$.origin'),'user') AS origin, "
            "(SELECT s.body FROM turn_submissions s WHERE s.session_id=m.session_id AND s.turn_id=m.turn_id "
            # Resuming an approval reuses the turn without writing a new user message.
            "ORDER BY s.created, s.rowid LIMIT 1) AS submission_body "
            "FROM task_turns l JOIN agent_messages m ON m.turn_id=l.turn_id "
            "WHERE l.task_id=? AND m.session_id=? AND m.seq>=? "
            "AND m.group_id=m.turn_id || '-user' "
            "AND COALESCE(json_extract(l.profile,'$.origin'),'user') IN ('user','steer') "
            "ORDER BY m.seq ASC",
            (task_id, sid, min_seq),
        ).fetchall()
    result = []
    for row in rows:
        message = Message.from_dict(json.loads(row["message"]))
        sub = json.loads(row["submission_body"]) if row["submission_body"] else None
        if sub is not None:
            raw_inst = (sub.get("instruction") or "").strip()
            # Automatic resume without new user text is not a human steering update.
            if sub.get("resume") and not raw_inst:
                continue
            clean_text = raw_inst or _clean_user_text(message.text)
        else:
            clean_text = _clean_user_text(message.text)
        result.append(
            {
                "seq": row["seq"],
                "turn_id": row["turn_id"],
                "origin": row["origin"],
                "text": clean_text,
                "message": message,
                "images": message.images,
            }
        )
    return result


def format_action_user_request(
    task_id: str | None, goal: str, updates: list[dict]
) -> str:
    """Keep the user's revisions intact. The reviewer applies its own token budget."""
    steers = [item for item in updates if item["origin"] == "steer"]
    if not steers:
        return goal
    latest_seq = steers[-1]["seq"]
    lines = [goal, f"[Task {task_id or 'active'} | latest_update_seq={latest_seq}]"]
    for item in steers:
        text = "\n".join(line for line in item["text"].splitlines() if not line.startswith("> "))
        lines.append(f"- [update #{item['seq']}] {text}")
    return "\n".join(lines)


def facts(settings, sid, task_id=None):
    projects = Projects(settings)
    session = projects.session(sid)
    project = projects.project(session["project_id"])
    task_id = task_id or session["active_task_id"]
    task = projects.task(task_id) if task_id else None
    with projects.sessions.connect() as db:
        approvals = (
            [
                r[0]
                for r in db.execute(
                    "SELECT id FROM action_approvals WHERE session_id=? AND status IN ('awaiting_user','awaiting_review')",
                    (sid,),
                )
            ]
            if db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='action_approvals'"
            ).fetchone()
            else []
        )
        inbox = [
            json.loads(r[0])
            for r in db.execute(
                "SELECT body FROM session_inbox WHERE session_id=? AND consumed=0 "
                + ("AND (task_id=? OR task_id IS NULL) " if task_id else "")
                + "ORDER BY created LIMIT 6",
                (sid, task_id) if task_id else (sid,),
            )
        ]
        links = [
            r[0]
            for r in db.execute(
                "SELECT study_id FROM session_studies WHERE project_id=?", (project.id,)
            )
        ]
        completed = [
            dict(r)
            for r in db.execute(
                "SELECT i.tool,i.arguments FROM agent_intents i JOIN task_turns l USING(turn_id) WHERE l.task_id=? AND i.status IN ('completed','reconciled') ORDER BY i.created DESC LIMIT 10",
                (task_id,),
            )
        ]
    pending = []
    for path in (settings.workspace / "command-jobs" / sid).glob("*.json"):
        job = json.loads(path.read_text(encoding="utf-8"))
        if job.get("task_id") == task_id and job["status"] not in TERMINAL:
            pending.append(job["job_id"])
    checkpoint = TaskCheckpoint(
        goal=task["goal"] if task else "",
        pending_approvals=approvals,
        pending_jobs=pending,
        completed_work=[
            row["tool"]
            + " "
            + str(
                json.loads(row["arguments"]).get("path")
                or json.loads(row["arguments"]).get("job_id")
                or ""
            )
            for row in completed
        ],
        constraints=[
            "Project root: " + project.root_uri,
        ],
        important_refs=[{"kind": "project", "id": project.id}],
        next_step="Continue the current user task within its grants",
    )
    from ..scientific_store import Records
    records=Records(settings)
    workflows=[{k:r.get(k) for k in ('id','status','run_ids','error')} for r in records.list('workflow', filters={"session_id":sid}, limit=3) if r.get("visibility", "local_sensitive") in settings.model_external_classes]
    drafts=[{k:r.get(k) for k in ('id','revision','objective','status')} for r in records.list('draft', filters={"session_id":sid}, limit=2)]
    visible_inbox = []
    for item in inbox:
        if item.get("workflow_id"):
            workflow = records.get("workflow", item["workflow_id"])
            visibility = (workflow or item).get("visibility", "local_sensitive" if item.get("results") else "synthetic_public")
            if visibility not in settings.model_external_classes:
                continue
        visible_inbox.append(item)
    return {
        'scientific_workflows':workflows,'workflow_drafts':drafts,
        'collaboration':{'persona_id':session['settings']['persona_id'],'task_mode':session['settings']['task_mode']},
        "project": {k: getattr(project, k) for k in ("id", "root_uri", "executor_id", "data_class")},
        "task": {k:task[k] for k in ('id','status')} if task else None,
        "session_id": sid,
        "task_checkpoint": checkpoint.model_dump(mode="json"),
        "inbox": visible_inbox,
        "linked_study_ids": links,
        "understanding": ResearchUnderstanding().model_dump(mode="json"),
        "selected_experiments": [],
        "authority": {
            "root_uri": project.root_uri,
            "executor_id": project.executor_id,
            "data_class": project.data_class,
        },
    }
