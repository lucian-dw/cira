"""Reports are projections of actual turns, patches and evaluated runs; no extra LLM."""

import difflib
import json
import time
from .agent.session import encode
from .projects import Projects


def changes(settings, task_id):
    projects = Projects(settings)
    projects.task(task_id)
    with projects.sessions.connect() as db:
        return file_changes(db, task_id)


def file_changes(db, task_id):
    # Collapse consecutive controlled edits per file. A different starting text
    # means somebody else edited the file, so compare that segment separately.
    files = {}
    for row in db.execute("SELECT * FROM task_changes WHERE task_id=? ORDER BY created,rowid", (task_id,)):
        segments = files.setdefault(row["path"], [])
        if segments and segments[-1][1]["after_text"] == row["before_text"]:
            segments[-1] = (segments[-1][0], row)
        else:
            segments.append((row, row))

    result = []
    for path, segments in files.items():
        chunks, added, deleted = [], 0, 0
        for first, last in segments:
            before = (first["before_text"] or "").splitlines()
            after = (last["after_text"] or "").splitlines()
            lines = list(difflib.unified_diff(before, after, "a/" + path, "b/" + path, lineterm=""))
            added += sum(line.startswith("+") for line in lines[2:])
            deleted += sum(line.startswith("-") for line in lines[2:])
            if lines:
                chunks.append("\n".join(lines))
        last = segments[-1][1]
        if chunks or any(first["before_text"] != last["after_text"] for first, last in segments):
            result.append({
                "id": last["id"], "path": path, "patch": "\n".join(chunks),
                "add": added, "delete": deleted,
                "baseline": "Net controlled edits; separately compared across intervening edits",
                "version": json.loads(last["body"])["version"], "created": last["created"],
            })
    return result


def change_refs(patches):
    return [{key: patch[key] for key in ("id", "path", "add", "delete")} for patch in patches]


def build(service, task_id, *, status=None):
    projects = Projects(service.settings)
    task = projects.task(task_id)
    with projects.sessions.connect() as db:
        turns = [
            dict(r)
            for r in db.execute(
                "SELECT t.* FROM agent_turns t JOIN task_turns l USING(turn_id) WHERE l.task_id=? ORDER BY t.started",
                (task_id,),
            )
        ]
        requests = [
            json.loads(r[0])
            for r in db.execute(
                "SELECT d.body FROM agent_request_details d JOIN agent_requests r USING(request_id) JOIN task_turns l USING(turn_id) WHERE l.task_id=?",
                (task_id,),
            )
        ]
        previous = db.execute(
            "SELECT revision FROM task_reports WHERE task_id=?", (task_id,)
        ).fetchone()
        studies = [
            r[0]
            for r in db.execute(
                "SELECT study_id FROM session_studies WHERE task_id=?", (task_id,)
            )
        ]
    patch = changes(service.settings, task_id)
    last = turns[-1] if turns else {}
    has_live_turn = any(t.get("finish_reason") is None for t in turns)
    status = status or ("running" if has_live_turn else last.get("finish_reason")) or task["status"]
    conclusive_turn = next(
        (
            t
            for t in reversed(turns)
            if t.get("finish_reason") not in {"preempted", "steered"}
            and (t.get("partial_text") or "").strip()
        ),
        None,
    )
    summary = (conclusive_turn.get("partial_text") if conclusive_turn else None) or task["goal"]
    try:
        decision = json.loads(summary)
    except (json.JSONDecodeError, TypeError):
        decision = None
    if (
        isinstance(decision, dict)
        and decision.get("rationale")
        and decision.get("action")
        in {
            "experiment",
            "stop",
            "clarify",
        }
    ):
        summary = "\n\n".join(
            str(decision[key])
            for key in ("rationale", "hypothesis")
            if decision.get(key)
        )
    evidence = []
    for sid in studies:
        for job in service.store.jobs(sid):
            result = json.loads(job["result"]) if job["result"] else {}
            evidence.append(
                {
                    "study_id": sid,
                    "run_id": job["run_id"],
                    "status": job["status"],
                    "metrics": result.get("metrics", {}),
                    "stop_reason": result.get("stop_reason"),
                    "evaluation_status": result.get("evaluation_status"),
                    "simulated": result.get("simulated"),
                }
            )
    from decimal import Decimal

    cost = (
        str(sum((Decimal(r.get("cost") or "0") for r in requests), Decimal(0)))
        if all(r.get("cost") is not None for r in requests)
        else None
    )
    value = {
        "task_id": task_id,
        "revision": (previous[0] + 1) if previous else 1,
        "status": status,
        "summary_markdown": summary,
        "change_refs": change_refs(patch),
        "validation_refs": [],
        "run_refs": evidence,
        "limitations": [],
        "next_steps": [],
        "trace_anchor": last.get("turn_id"),
        "usage_totals": {
            "currency": next(
                (r.get("price", {}).get("currency") for r in requests if r.get("price")),
                None,
            ),
            "estimated_cost": cost,
            "requests": len(requests),
            "input_tokens": sum(
                r.get("usage", {}).get("input_tokens") or 0 for r in requests
            ),
            "output_tokens": sum(
                r.get("usage", {}).get("output_tokens") or 0 for r in requests
            ),
        },
        "created_at": time.time(),
    }
    from .command_jobs import ProjectCommands

    jobs = ProjectCommands(service.settings, task["session_id"])
    for path in jobs.directory.glob("*.json"):
        job = json.loads(path.read_text(encoding="utf-8"))
        if job.get("task_id") == task_id:
            value["validation_refs"].append(
                {
                    "job_id": job["job_id"],
                    "command": job["request"]["command"],
                    "status": job["status"],
                    "exit_code": job.get("result", {}).get("exit_code"),
                    "reference": "command_status",
                }
            )
    if status not in {"completed", "stop"}:
        value["limitations"].append("Task status: " + status)
    with projects.sessions.connect() as db:
        db.execute(
            "INSERT INTO task_reports VALUES(?,?,?) ON CONFLICT(task_id) DO UPDATE SET revision=excluded.revision,body=excluded.body",
            (task_id, value["revision"], encode(value)),
        )
        db.execute(
            "UPDATE tasks SET status=?,updated=? WHERE id=?",
            (status, time.time(), task_id),
        )
    return value


def read(settings, task_id):
    projects = Projects(settings)
    projects.task(task_id)
    with projects.sessions.connect() as db:
        row = db.execute(
            "SELECT body FROM task_reports WHERE task_id=?", (task_id,)
        ).fetchone()
    return json.loads(row[0]) if row else None


def inspector(settings, session_id):
    """A session-wide projection; cached command receipts never start SSH or a model."""
    projects = Projects(settings)
    with projects.sessions.connect() as db:
        actions = db.execute(
            "SELECT COUNT(*) FROM agent_intents WHERE session_id=?", (session_id,)
        ).fetchone()[0]
        files = db.execute(
            "SELECT COUNT(DISTINCT path) FROM task_changes WHERE session_id=?",
            (session_id,),
        ).fetchone()[0]
        command_count = db.execute(
            "SELECT COUNT(*) FROM agent_intents WHERE session_id=? AND tool IN ('run_command','ssh_run')",
            (session_id,),
        ).fetchone()[0]
        commands = [
            dict(row)
            for row in db.execute(
                "SELECT i.*,t.task_id FROM agent_intents i LEFT JOIN task_turns t USING(turn_id) WHERE i.session_id=? AND i.tool IN ('run_command','ssh_run') ORDER BY i.created DESC LIMIT 3",
                (session_id,),
            )
        ]
        files_changed = [
            dict(row)
            for row in db.execute(
                "SELECT path,task_id,MAX(created) AS updated FROM task_changes WHERE session_id=? GROUP BY path ORDER BY updated DESC LIMIT 3",
                (session_id,),
            )
        ]
    receipts = []
    ssh_study_candidates = []
    try:
        meta = projects.session(session_id)
        active_study = (meta.get("settings") or {}).get("active_study_id")
        if active_study:
            ssh_study_candidates.append(active_study)
        if meta.get("project_id"):
            ssh_study_candidates.append(f"project-{meta['project_id']}")
    except KeyError:
        pass
    ssh_study_candidates.append(session_id)

    def _resolve_job_path(namespace, job_id):
        if namespace == "command-jobs":
            candidate = settings.workspace / namespace / session_id / (job_id + ".json")
            return candidate if candidate.exists() else None
        for scope in ssh_study_candidates:
            candidate = settings.workspace / namespace / scope / (job_id + ".json")
            if candidate.exists():
                return candidate
        root = settings.workspace / namespace
        if root.is_dir():
            for candidate in root.glob(f"*/{job_id}.json"):
                try:
                    row = json.loads(candidate.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if row.get("session_id") in {None, session_id}:
                    return candidate
        return None

    for command in commands:
        args = json.loads(command["arguments"])
        result = json.loads(command["result"]) if command["result"] else {}
        value = result.get("value", {})
        last_error = None
        if value.get("job_id"):
            namespace = (
                "command-jobs" if command["tool"] == "run_command" else "ssh-jobs"
            )
            path = _resolve_job_path(namespace, value["job_id"])
            if path is not None:
                job = json.loads(path.read_text(encoding="utf-8"))
                value = job.get("result", value)
                last_error = job.get('last_error')
        receipts.append(
            {
                "intent_id": command["intent_id"],
                "turn_id": command["turn_id"],
                "task_id": command["task_id"],
                "command": args.get("command", ""),
                "status": value.get("status", command["status"]),
                "exit_code": value.get("exit_code"),
                "output": value.get("output", "")[-4000:],
                "error": last_error or value.get("error") or result.get("error"),
            }
        )
    return {
        "counts": {"actions": actions, "files": files, "commands": command_count},
        "commands": receipts,
        "changes": files_changed,
    }
