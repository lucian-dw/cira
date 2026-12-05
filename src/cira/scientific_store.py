"""Versioned product records in the existing research database."""

import json
import time

from .state import Store


class StaleRevision(ValueError):
    pass


class Records:
    def __init__(self, settings):
        self.store = Store(settings.workspace)

    def get(self, kind, key, default=None):
        with self.store.connect() as db:
            row = db.execute(
                "SELECT body FROM scientific_records WHERE kind=? AND id=?", (kind, key)
            ).fetchone()
        return json.loads(row[0]) if row else default

    def list(self, kind, *, filters=None, limit=None):
        # Push scoped reads into SQLite instead of decoding every historical plan.
        clauses, args = ["kind=?"], [kind]
        for name, value in (filters or {}).items():
            clauses.append("json_extract(body, ?) IS ?")
            args.extend(["$." + name, value])
        query = "SELECT body FROM scientific_records WHERE " + " AND ".join(clauses)
        query += " ORDER BY rowid" + (" DESC LIMIT ?" if limit is not None else "")
        if limit is not None:
            if not isinstance(limit, int) or limit < 0:
                raise ValueError("limit must be nonnegative")
            args.append(limit)
        with self.store.connect() as db:
            rows = [json.loads(r[0]) for r in db.execute(query, args)]
        return list(reversed(rows)) if limit is not None else rows

    def recent_workflows(self, session_id=None, *, history_limit=10):
        """Keep unfinished work visible while bounding completed history."""
        if session_id == "":
            return []
        scope = "kind='workflow'"
        args = []
        if session_id is not None:
            scope += " AND json_extract(body,'$.session_id')=?"
            args.append(session_id)
        args.append(history_limit)
        with self.store.connect() as db:
            rows = db.execute(f"""
                WITH scoped AS (
                    SELECT rowid,body,json_extract(body,'$.status') IN
                        ('completed','completed_with_failures','failed','cancelled') AS terminal
                    FROM scientific_records WHERE {scope}
                )
                SELECT body FROM scoped WHERE NOT terminal OR rowid IN (
                    SELECT rowid FROM scoped WHERE terminal ORDER BY rowid DESC LIMIT ?
                ) ORDER BY rowid
                """, args)
            return [json.loads(row[0]) for row in rows]

    def put(self, kind, key, body, *, expected=None, checks=(), merge=False):
        """Replace a record, or merge fields into its latest revision when requested."""
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for check_kind, check_key, check_revision in checks:
                actual = db.execute(
                    "SELECT revision FROM scientific_records WHERE kind=? AND id=?",
                    (check_kind, check_key),
                ).fetchone()
                if (actual[0] if actual else 0) != check_revision:
                    raise StaleRevision("stale_revision: confirmation inputs changed; review again")
            row = db.execute(
                "SELECT revision, body FROM scientific_records WHERE kind=? AND id=?",
                (kind, key),
            ).fetchone()
            revision = row[0] if row else 0
            if expected is not None and revision != expected:
                raise StaleRevision("stale_revision: reload the current draft")
            if merge:
                if row is None:
                    raise KeyError(key)
                body = {**json.loads(row[1]), **body}
            value = {
                **body,
                "id": key,
                "revision": revision + 1,
                "updated": time.time(),
            }
            db.execute(
                "INSERT OR REPLACE INTO scientific_records VALUES(?,?,?,?)",
                (
                    kind,
                    key,
                    revision + 1,
                    json.dumps(value, ensure_ascii=False, allow_nan=False),
                ),
            )
        return value

    def events(self, workflow_id, after=0):
        with self.store.connect() as db:
            return [
                dict(
                    sequence=r[0], event_id="workflow-" + str(r[0]), **json.loads(r[1])
                )
                for r in db.execute(
                    "SELECT sequence,body FROM workflow_events WHERE workflow_id=? AND sequence>? ORDER BY sequence LIMIT 200",
                    (workflow_id, after),
                )
            ]

    def event(self, workflow, kind, **payload):
        value = {
            **{k: workflow.get(k) for k in ("project_id", "session_id", "task_id")},
            "workflow_id": workflow["id"],
            "kind": kind,
            "occurred_at": time.time(),
            **payload,
        }
        with self.store.connect() as db:
            db.execute(
                "INSERT INTO workflow_events(workflow_id,body) VALUES(?,?)",
                (workflow["id"], json.dumps(value, ensure_ascii=False)),
            )
