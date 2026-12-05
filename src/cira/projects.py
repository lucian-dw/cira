"""Project/session ownership alongside the original immutable research records."""

import json
from pathlib import Path
import time
import uuid

from .agent.session import SessionStore
from .project_models import Project, SessionSettings


def identifier(prefix):
    return prefix + "-" + uuid.uuid4().hex[:16]


class Projects:
    def __init__(self, settings):
        self.settings = settings
        self.sessions = SessionStore(settings.workspace)
        self._legacy()

    def _legacy(self):
        with self.sessions.connect() as db:
            missing = db.execute(
                "SELECT study_id FROM studies WHERE study_id NOT IN (SELECT study_id FROM session_studies) "
                "AND 'research-'||study_id NOT IN (SELECT session_id FROM agent_sessions)"
            ).fetchall()
            if missing:
                db.executemany(
                    "INSERT OR IGNORE INTO agent_sessions(session_id,study_id) VALUES('research-'||?,?)",
                    [(row[0], row[0]) for row in missing],
                )
            rows = db.execute(
                "SELECT a.session_id,a.study_id FROM agent_sessions a LEFT JOIN sessions s ON s.id=a.session_id WHERE s.id IS NULL AND a.study_id IS NOT NULL"
            ).fetchall()
            if not rows:
                return
            project = Project(
                id="legacy",
                name="历史研究",
                root_uri=str(self.settings.workspace.parent.resolve()),
            )
            db.execute(
                "INSERT OR IGNORE INTO projects VALUES(?,?)",
                (project.id, project.model_dump_json()),
            )
            for row in rows:
                study = (
                    db.execute(
                        "SELECT spec FROM studies WHERE study_id=?", (row["study_id"],)
                    ).fetchone()
                )
                title = (
                    json.loads(study[0])["objective"][:120]
                    if study
                    else row["study_id"]
                )
                setting = SessionSettings(
                    requested_effort=self.settings.model_reasoning_effort or "none",
                    working_window_tokens=self.settings.model_context_tokens,
                    output_reserve=self.settings.model_output_tokens,
                    safety_margin=self.settings.context_tool_reserve,
                    active_study_id=row["study_id"],
                )
                db.execute(
                    "INSERT INTO sessions(id,project_id,title,title_origin,settings,created,updated) VALUES(?,?,?,?,?,?,?)",
                    (
                        row["session_id"],
                        "legacy",
                        title,
                        "legacy",
                        setting.model_dump_json(),
                        time.time(),
                        time.time(),
                    ),
                )
                if row["study_id"]:
                    db.execute(
                        "INSERT OR IGNORE INTO session_studies VALUES(?,?,?,NULL)",
                        (row["study_id"], "legacy", row["session_id"]),
                    )

    def project(self, project_id):
        with self.sessions.connect() as db:
            row = db.execute(
                "SELECT body FROM projects WHERE id=?", (project_id,)
            ).fetchone()
        if row is None:
            raise KeyError("Unknown project: " + project_id)
        return Project.model_validate_json(row[0])

    def list(self, *, include_removed=False):
        with self.sessions.connect() as db:
            values = [
                Project.model_validate_json(r[0]).model_dump(mode="json")
                for r in db.execute("SELECT body FROM projects")
            ]
        if not include_removed:
            values = [p for p in values if not p["removed"]]
        return sorted(values, key=lambda p: (not p["pinned"], p["name"].casefold()))

    def _root(self, root_uri, executor_id):
        if executor_id == "local":
            path = Path(root_uri).expanduser().resolve()
            if not path.is_dir():
                raise ValueError("Choose an existing project folder")
            root_uri = str(path)
        else:
            from .agent.workspace_tools import remote_operation

            root_uri = remote_operation(
                self.settings, executor_id, root_uri, "root", {}
            )["root"]
        return root_uri

    def open(
        self, root_uri, *, executor_id="local", name=None, trusted=False, grants=None
    ):
        root_uri = self._root(root_uri, executor_id)
        for item in self.list(include_removed=True):
            if item["root_uri"] == root_uri and item["executor_id"] == executor_id:
                return self.update(
                    item["id"],
                    {
                        "trusted": trusted,
                        "archived": False,
                        "removed": False,
                        **({"grants": grants} if grants is not None else {}),
                    },
                )
        project = Project(
            id=identifier("project"),
            name=name or Path(root_uri).name,
            root_uri=root_uri,
            executor_id=executor_id,
            trusted=trusted,
            grants=grants or {},
        )
        with self.sessions.connect() as db:
            db.execute(
                "INSERT INTO projects VALUES(?,?)",
                (project.id, project.model_dump_json()),
            )
        return project.model_dump(mode="json")

    def update(self, project_id, changes):
        project = self.project(project_id)
        if set(changes) - {
            "name",
            "trusted",
            "grants",
            "rules",
            "pinned",
            "archived",
            "data_class",
            "removed",
            "root_uri",
        }:
            raise ValueError("Unsupported project field")
        value = project.model_dump()
        value.update(changes)
        root_changed = value["root_uri"] != project.root_uri
        if root_changed:
            value["root_uri"] = self._root(value["root_uri"], project.executor_id)
            with self.sessions.connect() as db:
                session_ids = [
                    r[0] for r in db.execute(
                        "SELECT id FROM sessions WHERE project_id=?", (project_id,)
                    )
                ]
            for sid in session_ids:
                self.sessions.guard_live_mutations(sid)
            value["grants"] = {}
        if any(
            k in changes and changes[k] != getattr(project, k)
            for k in ("trusted", "grants", "rules", "data_class")
        ) or root_changed:
            value["trust_revision"] += 1
        project = Project.model_validate(value)
        with self.sessions.connect() as db:
            if root_changed:
                db.execute(
                    "UPDATE sessions SET settings=json_set(settings,'$.permission_mode','ask_me'),settings_revision=settings_revision+1 WHERE project_id=?",
                    (project_id,),
                )
            db.execute(
                "UPDATE projects SET body=? WHERE id=?",
                (project.model_dump_json(), project_id),
            )
        return project.model_dump(mode="json")

    def create_session(self, project_id, *, settings=None, title="新会话"):
        self.project(project_id)
        sid = identifier("session")
        now = time.time()
        from .connections import Connections
        from .personas import preference, snapshot

        values = SessionSettings.model_validate(
            {
                "connection_id": Connections(self.settings).data().get("active_id"),
                **(settings or {}),
                **snapshot((settings or {}).get('persona_id', preference(self.settings)['persona_id'])),
            }
        )
        with self.sessions.connect() as db:
            db.execute("INSERT INTO agent_sessions(session_id) VALUES(?)", (sid,))
            db.execute(
                "INSERT INTO sessions(id,project_id,title,settings,created,updated) VALUES(?,?,?,?,?,?)",
                (sid, project_id, title, values.model_dump_json(), now, now),
            )
        return self.session(sid)

    @staticmethod
    def _format_session_row(row):
        value = dict(row)
        for name in ("archived", "pinned", "deleted"):
            value[name] = bool(value[name])
        value["settings"] = SessionSettings.model_validate_json(
            value["settings"]
        ).model_dump(mode="json")
        return value

    def session(self, sid):
        with self.sessions.connect() as db:
            row = db.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
        if row is None:
            raise KeyError("Unknown session: " + sid)
        return self._format_session_row(row)

    def list_sessions(self, project_id, *, archived=False):
        self.project(project_id)
        with self.sessions.connect() as db:
            rows = db.execute(
                "SELECT * FROM sessions WHERE project_id=? AND archived=? AND deleted=0 ORDER BY pinned DESC,updated DESC",
                (project_id, int(archived)),
            ).fetchall()
        return [self._format_session_row(row) for row in rows]

    def update_session(self, sid, changes):
        self.session(sid)
        if set(changes) - {"title", "archived", "pinned", "deleted"}:
            raise ValueError("Unsupported session field")
        with self.sessions.connect() as db:
            if "title" in changes:
                db.execute(
                    "UPDATE sessions SET title=?,title_origin='user',title_revision=title_revision+1 WHERE id=?",
                    (str(changes["title"])[:120], sid),
                )
            for name in ("archived", "pinned", "deleted"):
                if name in changes:
                    db.execute(
                        f"UPDATE sessions SET {name}=? WHERE id=?", (int(changes[name]), sid)
                    )
            db.execute("UPDATE sessions SET updated=? WHERE id=?", (time.time(), sid))
        return self.session(sid)

    def archive_sessions(self, project_id):
        self.project(project_id)
        with self.sessions.connect() as db:
            db.execute(
                "UPDATE sessions SET archived=1,updated=? WHERE project_id=? AND deleted=0",
                (time.time(), project_id),
            )
        return {"project_id": project_id, "archived": True}

    def set_settings(self, sid, changes):
        if "persona_id" in changes:
            with self.sessions.turn_gate(sid):
                return self._set_settings(sid, changes)
        return self._set_settings(sid, changes)

    def _set_settings(self, sid, changes):
        session = self.session(sid)
        from .personas import snapshot

        persona_changed = (
            changes.get("persona_id", session["settings"]["persona_id"])
            != session["settings"]["persona_id"]
        )
        if persona_changed:
            from .agent.session import SessionBusy

            with self.sessions.connect() as db:
                row = db.execute(
                    "SELECT active_turn FROM agent_sessions WHERE session_id=?", (sid,)
                ).fetchone()
                pending = db.execute(
                    "SELECT 1 FROM agent_turns WHERE session_id=? AND finish_reason='waiting_approval'",
                    (sid,),
                ).fetchone()
                if row["active_turn"] or pending:
                    raise SessionBusy(
                        "Stop or finish the current turn before switching persona"
                    )
            changes = {**changes, **snapshot(changes["persona_id"])}
        value = SessionSettings.model_validate({**session["settings"], **changes})
        if value.model_dump(mode="json") == session["settings"]:
            return session
        project = self.project(session["project_id"])
        if value.permission_mode == "full_access" and not project.grants.get(
            "full_access"
        ):
            raise ValueError("Confirm Full access for this project environment first")
        if value.active_study_id:
            with self.sessions.connect() as db:
                link = db.execute(
                    "SELECT project_id FROM session_studies WHERE study_id=?",
                    (value.active_study_id,),
                ).fetchone()
            if link is None or link[0] != project.id:
                raise PermissionError("Study is not shared with this project")
        with self.sessions.connect() as db:
            db.execute(
                "UPDATE sessions SET settings=?,settings_revision=settings_revision+1,updated=? WHERE id=?",
                (value.model_dump_json(), time.time(), sid),
            )
            if persona_changed:
                db.execute("DELETE FROM agent_continuations WHERE session_id=?", (sid,))
                db.execute(
                    "INSERT INTO context_epochs VALUES(?,?,?,?)",
                    (
                        identifier("epoch"),
                        sid,
                        time.time(),
                        json.dumps(
                            {
                                "reason": "persona_changed",
                                "persona_id": value.persona_id,
                                "previous": session["settings"]["persona_id"],
                            }
                        ),
                    ),
                )
        return self.session(sid)

    def set_permission(self, sid, mode, *, confirmed=False):
        session = self.session(sid)
        values = SessionSettings.model_validate(
            {**session["settings"], "permission_mode": mode}
        )
        if mode == "full_access" and not confirmed:
            raise ValueError("Confirm Full access before enabling automatic execution")
        project = self.project(session["project_id"])
        if mode in {"auto_review", "full_access"}:
            self.update(
                project.id,
                {
                    "grants": {**project.grants, mode: True},
                },
            )
        return self.set_settings(sid, {"permission_mode": values.permission_mode})

    def start_task(self, sid, goal, *, task_id=None):
        self.session(sid)
        now = time.time()
        task_id = task_id or identifier("task")
        with self.sessions.connect() as db:
            db.execute(
                "INSERT OR IGNORE INTO tasks VALUES(?,?,?,?,?,?)",
                (task_id, sid, goal, "running", now, now),
            )
            db.execute(
                "UPDATE sessions SET active_task_id=?,updated=? WHERE id=?",
                (task_id, now, sid),
            )
            db.execute(
                "UPDATE sessions SET title=?,title_origin='temporary',title_revision=title_revision+1 WHERE id=? AND title='新会话'",
                (" ".join(goal.split())[:36] or "新会话", sid),
            )
        return task_id

    def task(self, task_id):
        with self.sessions.connect() as db:
            row = db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        if row is None:
            raise KeyError("Unknown task")
        return dict(row)

    def bind_study(self, sid, study_id, task_id=None):
        session = self.session(sid)
        with self.sessions.connect() as db:
            owner = db.execute(
                "SELECT project_id FROM session_studies WHERE study_id=?", (study_id,)
            ).fetchone()
            if owner and owner[0] != session["project_id"]:
                raise PermissionError("Study belongs to another project")
            db.execute(
                "INSERT OR IGNORE INTO session_studies VALUES(?,?,?,?)",
                (study_id, session["project_id"], sid, task_id),
            )
        return self.set_settings(sid, {"active_study_id": study_id})


def resolve_session(settings, study_id, session_id=None):
    if session_id:
        return session_id
    projects = Projects(settings)
    with projects.sessions.connect() as db:
        row = db.execute(
            "SELECT owner_session_id FROM session_studies WHERE study_id=?", (study_id,)
        ).fetchone()
    if row:
        return row[0]
    sid = "research-" + study_id
    projects.sessions.ensure(sid, study_id)
    projects._legacy()
    return sid
