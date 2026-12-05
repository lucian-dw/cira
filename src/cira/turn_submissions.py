"""Durable, idempotent user reception, including failures before a model turn.

State machine & atomicity invariants:
- Normal submission: `accepted -> running -> completed | failed | interrupted | cancelled`
  (plus durable waiting states). `turn_id` is assigned inside `SessionStore.start_turn`'s
  `BEGIN IMMEDIATE` transaction simultaneously with the user message insert.
- Queued steer / interrupt: `queued_steer | queued_interrupt -> applying -> running -> ...`
  (or `withdrawn` by user, `expired_queued` if the owning turn ends non-continuably,
  `failed(approval_required)` if the owning turn pauses for manual approval).
"""

import json
import re
import time
import uuid
from typing import TypedDict


class SubmissionBody(TypedDict, total=False):
    instruction: str
    resume: bool
    attachment_ids: list[str]
    mode: str
    expected_task_id: str | None
    expected_turn_id: str | None
    expected_approval_id: str | None


class SubmissionReceipt(SubmissionBody):
    session_id: str
    request_id: str
    task_id: str | None
    turn_id: str | None
    status: str
    error: str | None
    created: float
    updated: float
    durable: bool


class SteerConflict(RuntimeError):
    """Structured 409 rejection carrying machine-readable code and live state."""

    def __init__(self, code: str, message: str, *, current=None):
        super().__init__(message)
        self.code = code
        self.current = current


PENDING_STATUSES = ("queued_steer", "queued_interrupt", "applying")
QUEUED_STATUSES = ("queued_steer", "queued_interrupt")
_BODY_DEFAULTS = {
    "mode": "auto",
    "expected_task_id": None,
    "expected_turn_id": None,
    "expected_approval_id": None,
}
_IDENTITY_KEYS = (
    "instruction",
    "resume",
    "attachment_ids",
    "mode",
    "expected_task_id",
    "expected_turn_id",
    "expected_approval_id",
)


# Background completions start new turns in the original task. Follow that task
# while keeping the submitted turn ID as the anchor for the user message.
_COLUMNS = """session_id, request_id, body, task_id, turn_id,
    CASE WHEN status IN ('waiting_approval','waiting_for_command','waiting_for_ssh','waiting_for_experiment')
    THEN COALESCE((
        SELECT CASE WHEN status='error' THEN 'failed' ELSE status END FROM tasks
        WHERE id=turn_submissions.task_id AND session_id=turn_submissions.session_id
    ), (
        SELECT COALESCE(t.finish_reason,'running') FROM agent_turns t
        WHERE t.turn_id=turn_submissions.turn_id AND t.session_id=turn_submissions.session_id
    ), status) ELSE status END AS status, error, created, updated"""


def _receipt(row) -> SubmissionReceipt | None:
    if row is None:
        return None
    value = dict(row)
    parsed = json.loads(value.pop("body"))
    value.update({**_BODY_DEFAULTS, **parsed}, durable=True)
    return value


def _validate_identity(request_id):
    if not isinstance(request_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", request_id):
        raise ValueError("Invalid submission request_id")


def _check_body(saved, body):
    if saved and any(
        saved.get(key, _BODY_DEFAULTS.get(key)) != body.get(key, _BODY_DEFAULTS.get(key))
        for key in _IDENTITY_KEYS
    ):
        raise ValueError("Submission identity already belongs to different content")
    return saved


class TurnSubmissions:
    def __init__(self, sessions):
        self.sessions = sessions

    def read(self, sid, request_id, *, db=None) -> SubmissionReceipt | None:
        _validate_identity(request_id)
        if db is not None:
            row = db.execute(
                f"SELECT {_COLUMNS} FROM turn_submissions WHERE session_id=? AND request_id=?",
                (sid, request_id),
            ).fetchone()
            return _receipt(row)
        with self.sessions.connect() as conn:
            row = conn.execute(
                f"SELECT {_COLUMNS} FROM turn_submissions WHERE session_id=? AND request_id=?",
                (sid, request_id),
            ).fetchone()
        return _receipt(row)

    def existing(self, sid, request_id, body: SubmissionBody) -> SubmissionReceipt | None:
        return _check_body(self.read(sid, request_id), body)

    def accept(self, sid, request_id, body: SubmissionBody, *, status="accepted", task_id=None) -> tuple[bool, SubmissionReceipt]:
        _validate_identity(request_id)
        now = time.time()
        with self.sessions.connect() as db:
            inserted = db.execute(
                "INSERT INTO turn_submissions "
                "(session_id, request_id, body, task_id, status, created, updated) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(session_id, request_id) DO NOTHING",
                (sid, request_id, json.dumps(body, ensure_ascii=False), task_id, status, now, now),
            ).rowcount
            saved = _check_body(self.read(sid, request_id, db=db), body)
        return bool(inserted), saved

    def pending_for_task(self, sid, task_id, *, db=None) -> SubmissionReceipt | None:
        if not task_id:
            return None
        sql = (
            f"SELECT {_COLUMNS} FROM turn_submissions "
            "WHERE session_id=? AND task_id=? AND status IN ('queued_steer','queued_interrupt','applying') "
            "ORDER BY created ASC, rowid ASC LIMIT 1"
        )
        if db is not None:
            return _receipt(db.execute(sql, (sid, task_id)).fetchone())
        with self.sessions.connect() as conn:
            return _receipt(conn.execute(sql, (sid, task_id)).fetchone())

    def pending_for_session(self, sid, *, db=None) -> SubmissionReceipt | None:
        sql = (
            f"SELECT {_COLUMNS} FROM turn_submissions "
            "WHERE session_id=? AND status IN ('queued_steer','queued_interrupt','applying') "
            "ORDER BY created ASC, rowid ASC LIMIT 1"
        )
        if db is not None:
            return _receipt(db.execute(sql, (sid,)).fetchone())
        with self.sessions.connect() as conn:
            return _receipt(conn.execute(sql, (sid,)).fetchone())

    def has_pending(self, sid, task_id=None) -> bool:
        with self.sessions.connect() as db:
            if task_id:
                row = db.execute(
                    "SELECT 1 FROM turn_submissions WHERE session_id=? AND task_id=? "
                    "AND status IN ('queued_steer','queued_interrupt','applying') LIMIT 1",
                    (sid, task_id),
                ).fetchone()
            else:
                row = db.execute(
                    "SELECT 1 FROM turn_submissions WHERE session_id=? "
                    "AND status IN ('queued_steer','queued_interrupt','applying') LIMIT 1",
                    (sid,),
                ).fetchone()
        return row is not None

    def enqueue_steer(
        self,
        sid,
        request_id,
        body: SubmissionBody,
        task_id: str,
        *,
        status: str = "queued_steer",
    ) -> tuple[bool, SubmissionReceipt]:
        _validate_identity(request_id)
        now = time.time()
        with self.sessions.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = self.read(sid, request_id, db=db)
            if existing is not None:
                return False, _check_body(existing, body)
            stopped = db.execute(
                "SELECT stop_requested FROM agent_sessions WHERE session_id=?", (sid,)
            ).fetchone()
            if stopped and stopped[0]:
                raise SteerConflict("session_stopping", "当前会话正在停止，无法接收新的纠偏")
            occupied = self.pending_for_task(sid, task_id, db=db)
            if occupied is not None:
                raise SteerConflict(
                    "slot_occupied",
                    "当前任务已有一条待处理纠偏，请先撤回或等待其接手后再发送",
                    current=occupied,
                )
            db.execute(
                "INSERT INTO turn_submissions "
                "(session_id, request_id, body, task_id, status, created, updated) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (sid, request_id, json.dumps(body, ensure_ascii=False), task_id, status, now, now),
            )
            saved = self.read(sid, request_id, db=db)
        return True, saved

    def claim_next(
        self,
        sid,
        task_id: str,
        *,
        expected_turn_id: str | None = None,
        request_id: str | None = None,
    ) -> tuple[SubmissionReceipt | None, str | None]:
        """Atomically transition one queued steer item to applying and return (receipt, previous_status)."""
        now = time.time()
        with self.sessions.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            stopped = db.execute(
                "SELECT stop_requested FROM agent_sessions WHERE session_id=?", (sid,)
            ).fetchone()
            if stopped and stopped[0]:
                return None, None
            if request_id:
                row = db.execute(
                    f"SELECT {_COLUMNS} FROM turn_submissions "
                    "WHERE session_id=? AND task_id=? AND request_id=? "
                    "AND status IN ('queued_steer','queued_interrupt')",
                    (sid, task_id, request_id),
                ).fetchone()
            else:
                row = db.execute(
                    f"SELECT {_COLUMNS} FROM turn_submissions "
                    "WHERE session_id=? AND task_id=? "
                    "AND status IN ('queued_steer','queued_interrupt') "
                    "ORDER BY created ASC, rowid ASC LIMIT 1",
                    (sid, task_id),
                ).fetchone()
            if row is None:
                return None, None
            receipt = _receipt(row)
            target_turn = receipt.get("expected_turn_id")
            if expected_turn_id and target_turn and target_turn != expected_turn_id:
                return None, None
            previous_status = receipt["status"]
            changed = db.execute(
                "UPDATE turn_submissions SET status='applying', updated=? "
                "WHERE session_id=? AND request_id=? AND status=?",
                (now, sid, receipt["request_id"], previous_status),
            ).rowcount
            if not changed:
                return None, None
            claimed = self.read(sid, receipt["request_id"], db=db)
        return claimed, previous_status

    def claim_interrupt_only(
        self,
        sid,
        task_id: str,
        *,
        expected_turn_id: str | None = None,
    ) -> SubmissionReceipt | None:
        """Atomically claim only a queued_interrupt item (never claiming soft queued_steer)."""
        now = time.time()
        with self.sessions.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            stopped = db.execute(
                "SELECT stop_requested FROM agent_sessions WHERE session_id=?", (sid,)
            ).fetchone()
            if stopped and stopped[0]:
                return None
            row = db.execute(
                f"SELECT {_COLUMNS} FROM turn_submissions "
                "WHERE session_id=? AND task_id=? AND status='queued_interrupt' "
                "ORDER BY created ASC, rowid ASC LIMIT 1",
                (sid, task_id),
            ).fetchone()
            if row is None:
                return None
            receipt = _receipt(row)
            target_turn = receipt.get("expected_turn_id")
            if expected_turn_id and target_turn and target_turn != expected_turn_id:
                return None
            changed = db.execute(
                "UPDATE turn_submissions SET status='applying', updated=? "
                "WHERE session_id=? AND request_id=? AND status='queued_interrupt'",
                (now, sid, receipt["request_id"]),
            ).rowcount
            if not changed:
                return None
            return self.read(sid, receipt["request_id"], db=db)

    def withdraw(self, sid, request_id) -> tuple[bool, SubmissionReceipt]:
        """Withdraw a queued submission. Returns (changed, receipt); raises SteerConflict if already claimed."""
        _validate_identity(request_id)
        now = time.time()
        with self.sessions.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current = self.read(sid, request_id, db=db)
            if current is None:
                raise KeyError("Unknown submission")
            if current["status"] == "withdrawn":
                return False, current
            if current["status"] not in QUEUED_STATUSES:
                raise SteerConflict(
                    "already_claimed",
                    "该纠偏已被引擎接手或已结束，无法撤回",
                    current=current,
                )
            db.execute(
                "UPDATE turn_submissions SET status='withdrawn', updated=? "
                "WHERE session_id=? AND request_id=? AND status IN ('queued_steer','queued_interrupt')",
                (now, sid, request_id),
            )
            updated = self.read(sid, request_id, db=db)
        return True, updated

    def promote(
        self,
        sid,
        request_id,
        *,
        expected_task_id: str | None = None,
        expected_turn_id: str | None = None,
    ) -> tuple[bool, SubmissionReceipt]:
        """Promote a queued_steer item to queued_interrupt without mutating body; idempotent if already queued_interrupt."""
        _validate_identity(request_id)
        now = time.time()
        with self.sessions.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current = self.read(sid, request_id, db=db)
            if current is None:
                raise KeyError("Unknown submission")
            if current["status"] == "queued_interrupt":
                return False, current
            if current["status"] != "queued_steer":
                raise SteerConflict(
                    "already_claimed",
                    "该纠偏已被引擎接手或已结束，无法升级为立即转向",
                    current=current,
                )
            stopped = db.execute(
                "SELECT stop_requested FROM agent_sessions WHERE session_id=?", (sid,)
            ).fetchone()
            if stopped and stopped[0]:
                raise SteerConflict(
                    "session_stopping",
                    "当前会话正在停止，无法升级该纠偏",
                    current=current,
                )
            if (
                expected_task_id
                and current.get("expected_task_id")
                and current["expected_task_id"] != expected_task_id
            ) or (
                expected_turn_id
                and current.get("expected_turn_id")
                and current["expected_turn_id"] != expected_turn_id
            ):
                raise SteerConflict(
                    "target_changed",
                    "目标轮次已变化，无法升级该排队项",
                    current=current,
                )
            db.execute(
                "UPDATE turn_submissions SET status='queued_interrupt', updated=? "
                "WHERE session_id=? AND request_id=? AND status='queued_steer'",
                (now, sid, request_id),
            )
            updated = self.read(sid, request_id, db=db)
        return True, updated

    def claim_interrupt_and_abandon_group(
        self,
        sid,
        task_id: str,
        turn_id: str,
        group_id: str,
    ) -> tuple[SubmissionReceipt | None, dict | None]:
        """Atomically claim one queued_interrupt and mark the active stream group abandoned in one transaction."""
        now = time.time()
        with self.sessions.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            sess = db.execute(
                "SELECT active_turn, stop_requested FROM agent_sessions WHERE session_id=?",
                (sid,),
            ).fetchone()
            if not sess or sess["stop_requested"] or sess["active_turn"] != turn_id:
                return None, None
            row = db.execute(
                f"SELECT {_COLUMNS} FROM turn_submissions "
                "WHERE session_id=? AND task_id=? AND status='queued_interrupt' "
                "ORDER BY created ASC, rowid ASC LIMIT 1",
                (sid, task_id),
            ).fetchone()
            if row is None:
                return None, None
            receipt = _receipt(row)
            target_turn = receipt.get("expected_turn_id")
            if target_turn and target_turn != turn_id:
                return None, None
            changed = db.execute(
                "UPDATE turn_submissions SET status='applying', updated=? "
                "WHERE session_id=? AND request_id=? AND status='queued_interrupt'",
                (now, sid, receipt["request_id"]),
            ).rowcount
            if not changed:
                return None, None
            payload = {
                "type": "stream.abandoned",
                "reason": "user_interrupt",
                "request_id": receipt["request_id"],
                "task_id": task_id,
            }
            cur = db.execute(
                "INSERT INTO agent_events(session_id,turn_id,group_id,event,created) VALUES(?,?,?,?,?)",
                (sid, turn_id, group_id, json.dumps(payload, ensure_ascii=False), now),
            )
            claimed = self.read(sid, receipt["request_id"], db=db)
            event = {
                **payload,
                "seq": cur.lastrowid,
                "session_id": sid,
                "turn_id": turn_id,
                "group_id": group_id,
                "created": now,
            }
        return claimed, event

    def release_pending(self, sid, task_id, *, status="expired_queued", error=None) -> list[str]:
        """Release any unclaimed queued steer when the owning turn terminates without handing off."""
        if not task_id:
            return []
        now = time.time()
        with self.sessions.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            ids = [
                r[0]
                for r in db.execute(
                    "SELECT request_id FROM turn_submissions "
                    "WHERE session_id=? AND task_id=? AND status IN ('queued_steer','queued_interrupt')",
                    (sid, task_id),
                ).fetchall()
            ]
            if ids:
                db.execute(
                    "UPDATE turn_submissions SET status=?, error=?, updated=? "
                    "WHERE session_id=? AND task_id=? AND status IN ('queued_steer','queued_interrupt')",
                    (status, error, now, sid, task_id),
                )
        return ids

    def fail_pending_for_approval(self, sid, task_id, *, error="approval_required") -> list[str]:
        """Release any unclaimed queued steer when a turn pauses for manual approval."""
        return self.release_pending(sid, task_id, status="failed", error=error)

    def update(self, sid, request_id, status, *, task_id=None, turn_id=None, error=None, db=None):
        if request_id is None:
            return
        params = (status, task_id, turn_id, error, time.time(), sid, request_id)
        sql = (
            "UPDATE turn_submissions SET status=?, task_id=COALESCE(?, task_id), "
            "turn_id=COALESCE(?, turn_id), error=?, updated=? "
            "WHERE session_id=? AND request_id=?"
        )
        if db is not None:
            db.execute(sql, params)
            return
        with self.sessions.connect() as conn:
            conn.execute(sql, params)

    def list(self, sid) -> list[SubmissionReceipt]:
        with self.sessions.connect() as db:
            rows = db.execute(
                f"SELECT {_COLUMNS} FROM turn_submissions WHERE session_id=? "
                "ORDER BY created DESC, rowid DESC LIMIT 100",
                (sid,),
            ).fetchall()
        return [_receipt(row) for row in reversed(rows)]

    @staticmethod
    def identity():
        return "submit-" + uuid.uuid4().hex
