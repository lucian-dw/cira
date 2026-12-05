"""General project commands reuse the native SSH job protocol, including locally."""

from .config import SSHHost
from .projects import Projects
from .ssh_jobs import SSHJobs, TERMINAL, ACTIVE


class ProjectCommands(SSHJobs):
    def __init__(self, settings, session_id, *, task_id=None):
        settings.refresh_ssh()
        self.task_id = task_id
        local = SSHHost(destination="local", max_concurrent=2)
        super().__init__(
            settings.model_copy(
                update={"ssh_hosts": {"local": local, **settings.ssh_hosts}}
            ),
            session_id,
            session_id,
            namespace="command-jobs",
        )

    def job_metadata(self):
        projects = Projects(self.settings)
        session = projects.session(self.session_id)
        task_id = self.task_id or session["active_task_id"]
        if not task_id:
            raise ValueError("A project command requires an owning Task")
        return {
            "task_id": task_id,
            "project_id": session["project_id"],
            "auto_resume": True,
        }

    def remote_directory(self, uid, host):
        return (
            str(self.settings.workspace / "command-processes" / uid)
            if host == "local"
            else super().remote_directory(uid, host)
        )

    def _rpc(self, row, action, **options):
        if row["host"] != "local":
            return super()._rpc(row, action, **options)
        from .ssh_remote import handle
        import subprocess
        try:
            return handle({
                **row["request"],
                "job_dir": row["remote_dir"],
                "action": action,
                "local": True,
                **options,
            })
        except subprocess.TimeoutExpired:
            raise RuntimeError('Command status check timed out; inspect the original job_id') from None

    def run(self, host, **args):
        projects = Projects(self.settings)
        session = projects.session(self.session_id)
        project = projects.project(session["project_id"])
        task_id = self.task_id or session['active_task_id']
        if projects.task(task_id)['status'] == 'cancelled':
            return {'job_id':args['job_id'], 'status':'cancelled', 'error':'Task cancelled before command dispatch'}
        if host != project.executor_id:
            raise PermissionError("Command executor differs from project")
        result = super().run(host, **args)
        cancelled = projects.task(task_id)['status'] == 'cancelled'
        if cancelled and result['status'] not in TERMINAL:
            self.cancel(args['job_id'])
        self._update(args["job_id"], auto_resume=not cancelled and result["status"] in ACTIVE)
        return result

    def read_status(self, job_id, **options):
        result = super().read_status(job_id, **options)
        if result['status'] in TERMINAL:
            row = self._load(job_id)
            with Projects(self.settings).sessions.connect() as db:
                db.execute('UPDATE session_inbox SET consumed=2 WHERE id=? AND consumed=0', ('command-'+row['uid'],))
        return result


def collect(service):
    """No model calls or heartbeat transcript: only terminal receipts enter Inbox."""
    import json, time
    from .agent.session import SessionBusy

    projects = Projects(service.settings)
    for path in (service.settings.workspace / "command-jobs").glob("*/*.json"):
        row = json.loads(path.read_text(encoding="utf-8"))
        if row["delivered"] or row["next_check"] > time.time():
            continue
        jobs = ProjectCommands(service.settings, row["session_id"])
        with projects.sessions.connect() as db:
            if db.execute(
                "SELECT 1 FROM agent_intents WHERE session_id=? AND tool='run_command' AND json_extract(arguments,'$.job_id')=? AND status IN ('dispatched','inflight_after_cancel')",
                (row["session_id"], row["job_id"]),
            ).fetchone():
                continue  # The originating bounded wait still owns its receipt.
        try:
            result = jobs.status(row["job_id"])
            if result["status"] not in TERMINAL:
                continue
            with projects.sessions.turn_gate(row['session_id']):
                if jobs._load(row['job_id'])['delivered']:
                    continue
                with projects.sessions.connect() as db:
                    db.execute(
                        "INSERT OR IGNORE INTO session_inbox VALUES(?,?,?,?,?,?,0)",
                        (
                            "command-" + row["uid"],
                            row["session_id"],
                            row.get("task_id"),
                            "command.completed",
                            json.dumps(result),
                            time.time(),
                        ),
                    )
                jobs._update(row["job_id"], delivered=True)
                projects.sessions.append_event(row['session_id'], None, row.get('task_id') or row['job_id'],
                    {'type':'command.finished', 'task_id':row.get('task_id'), 'job_id':row['job_id'], 'status':result['status']})
        except SessionBusy:
            continue
        except (OSError, ValueError, RuntimeError) as exc:
            jobs._update(
                row["job_id"], last_error=str(exc)[:1000], next_check=time.time() + 30
            )
