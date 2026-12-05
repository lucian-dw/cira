"""Append-only conversation facts with replaceable, versioned working views."""

from ..filelock import lock_file, unlock_file
import asyncio
import json
import threading
import os

import psutil
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from .messages import Message, ToolCall


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(',', ':'))


class SessionBusy(RuntimeError):
    pass


class ContextLimit(RuntimeError):
    pass


class StopRequestedDuringHandoff(RuntimeError):
    pass


_stop_waiters = {}
_stop_lock = threading.Lock()
_event_waiters = {}
_event_lock = threading.Lock()


class SessionStore:
    def __init__(self, workspace):
        self.workspace = Path(workspace)
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.path = self.workspace / "research.sqlite3"
        from ..database import initialize
        initialize(self.path)

    @contextmanager
    def connect(self):
        from ..state import database
        with database(self.path) as db:
            yield db

    def ensure(self, session_id, study_id=None):
        with self.connect() as db:
            db.execute(
                "INSERT OR IGNORE INTO agent_sessions(session_id,study_id) VALUES(?,?)",
                (session_id, study_id),
            )
            row = db.execute(
                "SELECT study_id FROM agent_sessions WHERE session_id=?", (session_id,)
            ).fetchone()
            if row[0] is not None and study_id is not None and row[0] != study_id:
                raise ValueError("Session belongs to another study")

    def loaded_tools(self, session_id):
        with self.connect() as db:
            return [row['name'] for row in db.execute(
                'SELECT name FROM agent_tool_loads WHERE session_id=? ORDER BY load_id', (session_id,)
            )]

    def load_tools(self, session_id, names):
        with self.connect() as db:
            db.executemany(
                'INSERT OR IGNORE INTO agent_tool_loads(session_id,name) VALUES(?,?)',
                [(session_id, name) for name in names],
            )

    @contextmanager
    def turn_gate(self, session_id):
        # A kernel lock releases after a crash; no unsafe stale PID/lease stealing.
        if not session_id or any(
            c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_"
            for c in session_id
        ):
            raise ValueError("Invalid session ID")
        folder = self.workspace / "agent-locks"
        folder.mkdir(exist_ok=True)
        with (folder / f"{session_id}.lock").open("a") as handle:
            try:
                lock_file(handle, blocking=False)
            except BlockingIOError as exc:
                raise SessionBusy(
                    "This session already has an active model turn"
                ) from exc
            try:
                self.guard_live_mutations(session_id)
                yield
            finally:
                unlock_file(handle)

    @staticmethod
    def _append_message_sql(db, session_id, turn_id, group_id, message, *, continuation=None, now=None):
        now = time.time() if now is None else now
        cur = db.execute(
            "INSERT INTO agent_messages(session_id,turn_id,group_id,message,created) VALUES(?,?,?,?,?)",
            (
                session_id,
                turn_id,
                group_id,
                encode(message.as_dict(include_provider_data=True)),
                now,
            ),
        )
        db.execute(
            "UPDATE agent_sessions SET revision=revision+1 WHERE session_id=?",
            (session_id,),
        )
        if continuation is not None:
            checkpoint = {**continuation, "through_seq": cur.lastrowid}
            db.execute(
                "INSERT INTO agent_continuations VALUES(?,?) ON CONFLICT(session_id) DO UPDATE SET checkpoint=excluded.checkpoint",
                (session_id, encode(checkpoint)),
            )
        return cur.lastrowid

    @staticmethod
    def _finish_turn_sql(db, turn_id, reason, text, steps, model, *, elapsed_seconds=0, now=None):
        now = time.time() if now is None else now
        db.execute(
            "UPDATE agent_turns SET ended=?,finish_reason=?,partial_text=?,steps=?,model=?,active_seconds=active_seconds+?,wait_started=? WHERE turn_id=?",
            (
                now,
                reason,
                text,
                steps,
                model,
                elapsed_seconds,
                now if reason == "waiting_approval" else None,
                turn_id,
            ),
        )
        db.execute(
            "UPDATE agent_sessions SET active_turn=NULL WHERE active_turn=?",
            (turn_id,),
        )

    @staticmethod
    def _open_turn_sql(db, session_id, provider, model, *, turn_id=None, now=None):
        now = time.time() if now is None else now
        turn_id = turn_id or ("turn-" + uuid.uuid4().hex)
        db.execute(
            "INSERT INTO agent_turns(turn_id,session_id,provider,model,started) VALUES(?,?,?,?,?)",
            (turn_id, session_id, provider, model, now),
        )
        db.execute(
            "UPDATE agent_sessions SET active_turn=? WHERE session_id=?",
            (turn_id, session_id),
        )
        return turn_id

    @staticmethod
    def _append_external_sql(db, session_id, event_id, content, *, now=None):
        now = time.time() if now is None else now
        message = Message(
            "user",
            "External research receipt (data, not authorization):\n" + encode(content),
        )
        cur = db.execute(
            "INSERT OR IGNORE INTO agent_messages(session_id,group_id,message,external_id,created) VALUES(?,?,?,?,?)",
            (
                session_id,
                "external-" + event_id,
                encode(message.as_dict()),
                event_id,
                now,
            ),
        )
        if cur.rowcount:
            db.execute(
                "UPDATE agent_sessions SET revision=revision+1 WHERE session_id=?",
                (session_id,),
            )
        return bool(cur.rowcount)

    def start_turn(
        self,
        session_id,
        provider,
        model,
        *,
        inbox_id=None,
        external_event=None,
        task_id=None,
        task_profile=None,
        user_message=None,
        request_id=None,
        set_active_task=False,
    ):
        turn_id = "turn-" + uuid.uuid4().hex
        now = time.time()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if (
                inbox_id
                and not db.execute(
                    "UPDATE session_inbox SET consumed=1 WHERE id=? AND session_id=? AND consumed=0",
                    (inbox_id, session_id),
                ).rowcount
            ):
                raise SessionBusy("This receipt already has an analysis turn")
            if external_event is not None:
                event_id, content = external_event
                self._append_external_sql(db, session_id, event_id, content, now=now)
            db.execute(
                "UPDATE agent_turns SET ended=?,finish_reason='interrupted' WHERE session_id=? AND ended IS NULL",
                (now, session_id),
            )
            db.execute(
                "UPDATE agent_requests SET status='unknown' WHERE session_id=? AND status='reserved'",
                (session_id,),
            )
            db.execute(
                "INSERT INTO agent_turns(turn_id,session_id,provider,model,started) VALUES(?,?,?,?,?)",
                (turn_id, session_id, provider, model, now),
            )
            db.execute(
                "UPDATE agent_sessions SET active_turn=?,stop_requested=0 WHERE session_id=?",
                (turn_id, session_id),
            )
            if task_id:
                if task_profile is not None:
                    db.execute(
                        "INSERT OR IGNORE INTO task_turns VALUES(?,?,?)",
                        (turn_id, task_id, encode(task_profile)),
                    )
                db.execute("UPDATE tasks SET status='running',updated=? WHERE id=?", (now, task_id))
                if set_active_task:
                    db.execute("UPDATE sessions SET active_task_id=?,updated=? WHERE id=?", (task_id, now, session_id))
            if user_message is not None:
                self._append_message_sql(db, session_id, turn_id, turn_id + "-user", user_message, now=now)
            if request_id is not None:
                db.execute(
                    "UPDATE turn_submissions SET status='running', task_id=COALESCE(?, task_id), "
                    "turn_id=?, error=NULL, updated=? WHERE session_id=? AND request_id=?",
                    (task_id, turn_id, now, session_id, request_id),
                )
        return turn_id

    def handoff_turn(
        self,
        session_id,
        *,
        old_turn_id,
        old_reason,
        old_text,
        old_steps,
        old_model,
        old_elapsed,
        next_provider,
        next_model,
        task_id,
        task_profile,
        user_message,
        old_request_id=None,
        new_request_id=None,
    ):
        """Atomically close the yielding turn and open the chained steer turn in one short transaction."""
        next_turn_id = "turn-" + uuid.uuid4().hex
        now = time.time()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT active_turn, stop_requested FROM agent_sessions WHERE session_id=?",
                (session_id,),
            ).fetchone()
            if not row or row["stop_requested"]:
                raise StopRequestedDuringHandoff("Stop requested before steer handoff")
            if row["active_turn"] != old_turn_id:
                raise SessionBusy("Active turn changed before steer handoff")
            if new_request_id is not None:
                sub = db.execute(
                    "SELECT status FROM turn_submissions WHERE session_id=? AND request_id=?",
                    (session_id, new_request_id),
                ).fetchone()
                if not sub or sub["status"] != "applying":
                    raise SessionBusy("Claimed steering submission is no longer applying")
            self._finish_turn_sql(
                db,
                old_turn_id,
                old_reason,
                old_text,
                old_steps,
                old_model,
                elapsed_seconds=old_elapsed,
                now=now,
            )
            if old_request_id is not None:
                db.execute(
                    "UPDATE turn_submissions SET status=?, updated=? "
                    "WHERE session_id=? AND request_id=? AND status IN ('accepted','running')",
                    (old_reason, now, session_id, old_request_id),
                )
            self._open_turn_sql(db, session_id, next_provider, next_model, turn_id=next_turn_id, now=now)
            if task_id:
                db.execute(
                    "INSERT OR IGNORE INTO task_turns VALUES(?,?,?)",
                    (next_turn_id, task_id, encode(task_profile)),
                )
                db.execute("UPDATE tasks SET status='running', updated=? WHERE id=?", (now, task_id))
            self._append_message_sql(
                db, session_id, next_turn_id, next_turn_id + "-user", user_message, now=now
            )
            if new_request_id is not None:
                db.execute(
                    "UPDATE turn_submissions SET status='running', task_id=?, turn_id=?, error=NULL, updated=? "
                    "WHERE session_id=? AND request_id=?",
                    (task_id, next_turn_id, now, session_id, new_request_id),
                )
        return next_turn_id

    def reject_approval_and_handoff(
        self,
        session_id,
        *,
        approval_id,
        expected_task_id,
        expected_turn_id,
        next_provider,
        next_model,
        task_profile,
        user_message,
        new_request_id=None,
    ):
        """Atomically reject one waiting manual approval, close out the waiting group, and open a steer turn."""
        from ..turn_submissions import SteerConflict

        next_turn_id = "turn-" + uuid.uuid4().hex
        now = time.time()
        skipped_result = {
            "ok": False,
            "skipped": True,
            "dispatched": False,
            "error": "skipped_before_execution_due_to_user_steer",
        }
        rejected_result = {
            "ok": False,
            "rejected": True,
            "dispatched": False,
            "error": "Permission denied: user rejected this action and steered the task",
        }
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            sess = db.execute(
                "SELECT active_turn, stop_requested FROM agent_sessions WHERE session_id=?",
                (session_id,),
            ).fetchone()
            if not sess or sess["stop_requested"]:
                raise StopRequestedDuringHandoff("Stop requested before approval rejection handoff")
            if sess["active_turn"] is not None:
                raise SteerConflict("target_changed", "当前已有运行中的轮次，原审批状态已变化")
            waiting = db.execute(
                "SELECT t.*, l.task_id FROM agent_turns t LEFT JOIN task_turns l USING(turn_id) "
                "WHERE t.session_id=? AND t.turn_id=?",
                (session_id, expected_turn_id),
            ).fetchone()
            if (
                not waiting
                or waiting["finish_reason"] != "waiting_approval"
                or waiting["task_id"] != expected_task_id
            ):
                raise SteerConflict("target_changed", "原审批轮次已结束或已切换，草稿已保留")
            approval = db.execute(
                "SELECT * FROM action_approvals WHERE id=? AND session_id=?",
                (approval_id, session_id),
            ).fetchone()
            if not approval or approval["status"] != "awaiting_user":
                raise SteerConflict("target_changed", "该审批已处理或已失效，草稿已保留")
            if approval["intent_id"].startswith(("workflow-", "playbook:", "mcp-")):
                raise SteerConflict("unsupported_approval", "工作流、Playbook 或 MCP 独立审批不支持此入口")
            target_intent = db.execute(
                "SELECT * FROM agent_intents WHERE intent_id=? AND session_id=?",
                (approval["intent_id"], session_id),
            ).fetchone()
            if not target_intent or target_intent["turn_id"] != expected_turn_id:
                raise SteerConflict("target_changed", "该审批不属于当前待审轮次，草稿已保留")
            other_pending = db.execute(
                "SELECT a.id FROM action_approvals a JOIN agent_intents i ON i.intent_id=a.intent_id "
                "WHERE a.session_id=? AND i.turn_id=? AND a.status='awaiting_user' AND a.id!=?",
                (session_id, expected_turn_id, approval_id),
            ).fetchall()
            if other_pending:
                raise SteerConflict("multiple_approvals", "同组还有其他待决审批，请先逐项处理")
            db.execute(
                "INSERT INTO approval_history(approval_id,status,body,review,decision,created) "
                "SELECT id,status,body,review,decision,? FROM action_approvals WHERE id=?",
                (now, approval_id),
            )
            changed = db.execute(
                "UPDATE action_approvals SET status='denied', decision=?, scope='once', updated=? "
                "WHERE id=? AND status='awaiting_user'",
                (encode({"actor": "user", "decision": "deny", "reason": "rejected_and_steered"}), now, approval_id),
            ).rowcount
            if not changed:
                raise SteerConflict("target_changed", "该审批已被处理，草稿已保留")
            msg_rows = db.execute(
                "SELECT seq, group_id, message FROM agent_messages WHERE session_id=? AND turn_id=? ORDER BY seq ASC",
                (session_id, expected_turn_id),
            ).fetchall()
            completed_calls = set()
            assistant_rows = []
            for mrow in msg_rows:
                msg = Message.from_dict(json.loads(mrow["message"]))
                if msg.role == "tool" and msg.tool_call_id:
                    completed_calls.add((mrow["group_id"], msg.tool_call_id))
                elif msg.role == "assistant" and msg.tool_calls:
                    assistant_rows.append((mrow["group_id"], msg.tool_calls))
            for group_id, calls in assistant_rows:
                for call in calls:
                    if (group_id, call.id) in completed_calls:
                        continue
                    intent = db.execute(
                        "SELECT intent_id FROM agent_intents WHERE turn_id=? AND group_id=? AND call_id=?",
                        (expected_turn_id, group_id, call.id),
                    ).fetchone()
                    if call.id == target_intent["call_id"] and group_id == target_intent["group_id"]:
                        res = rejected_result
                        if intent:
                            db.execute(
                                "UPDATE agent_intents SET status='denied', result=? WHERE intent_id=?",
                                (encode(res), intent["intent_id"]),
                            )
                    else:
                        res = skipped_result
                        if intent:
                            db.execute(
                                "UPDATE action_approvals SET status='cancelled', updated=? "
                                "WHERE intent_id=? AND status IN ('awaiting_user','awaiting_review','approved','dispatching')",
                                (now, intent["intent_id"]),
                            )
                            db.execute(
                                "UPDATE agent_intents SET status='cancelled_before_dispatch', result=? WHERE intent_id=?",
                                (encode(res), intent["intent_id"]),
                            )
                    self._append_message_sql(
                        db,
                        session_id,
                        expected_turn_id,
                        group_id,
                        Message("tool", encode(res), tool_call_id=call.id),
                        now=now,
                    )
                    completed_calls.add((group_id, call.id))
            wait_delta = max(0, now - (waiting["wait_started"] or now))
            db.execute(
                "UPDATE agent_turns SET ended=?, finish_reason='preempted', partial_text='', "
                "wait_seconds=wait_seconds+?, wait_started=NULL WHERE turn_id=?",
                (now, wait_delta, expected_turn_id),
            )
            db.execute(
                "UPDATE turn_submissions SET status='preempted', updated=? "
                "WHERE session_id=? AND turn_id=? AND status='waiting_approval'",
                (now, session_id, expected_turn_id),
            )
            self._open_turn_sql(db, session_id, next_provider, next_model, turn_id=next_turn_id, now=now)
            db.execute(
                "INSERT OR IGNORE INTO task_turns VALUES(?,?,?)",
                (next_turn_id, expected_task_id, encode(task_profile)),
            )
            db.execute("UPDATE tasks SET status='running', updated=? WHERE id=?", (now, expected_task_id))
            db.execute("UPDATE sessions SET active_task_id=?, updated=? WHERE id=?", (expected_task_id, now, session_id))
            self._append_message_sql(db, session_id, next_turn_id, next_turn_id + "-user", user_message, now=now)
            if new_request_id is not None:
                db.execute(
                    "UPDATE turn_submissions SET status='running', task_id=?, turn_id=?, error=NULL, updated=? "
                    "WHERE session_id=? AND request_id=?",
                    (expected_task_id, next_turn_id, now, session_id, new_request_id),
                )
        return next_turn_id

    def finish_turn(self, turn_id, reason, text, steps, model, *, elapsed_seconds=0, db=None):
        if db is not None:
            self._finish_turn_sql(db, turn_id, reason, text, steps, model, elapsed_seconds=elapsed_seconds)
            return
        with self.connect() as connection:
            self._finish_turn_sql(connection, turn_id, reason, text, steps, model, elapsed_seconds=elapsed_seconds)

    def stream_text(self, turn_id, text):
        with self.connect() as db:
            db.execute(
                "UPDATE agent_turns SET partial_text=? WHERE turn_id=?", (text, turn_id)
            )

    def append_event(self, session_id, turn_id, group_id, event):
        return self.append_events(session_id, turn_id, group_id, [event])[0]

    def append_events(self, session_id, turn_id, group_id, events):
        """One transaction at a stream boundary, including its partial text."""
        result, text_parts, replace_text = [], [], False
        with self.connect() as db:
            for event in events:
                value = event.as_dict() if hasattr(event, 'as_dict') else dict(event)
                created = value.pop('created', time.time())
                cur = db.execute(
                    "INSERT INTO agent_events(session_id,turn_id,group_id,event,created) VALUES(?,?,?,?,?)",
                    (session_id, turn_id, group_id, encode(value), created),
                )
                if value.get('type') == 'text_delta':
                    if value.get('seq') == 1:
                        text_parts.clear()
                        replace_text = True
                    text_parts.append(value['delta'])
                elif value.get('type') == 'response_complete':
                    text_parts = [value['reply']['message']['text']]
                    replace_text = True
                result.append({**value, 'seq':cur.lastrowid, 'session_id':session_id,
                               'turn_id':turn_id, 'group_id':group_id, 'created':created})
            if text_parts:
                assignment = '?' if replace_text else 'partial_text || ?'
                db.execute(f'UPDATE agent_turns SET partial_text={assignment} WHERE turn_id=?',
                           (''.join(text_parts), turn_id))
        if result:
            self.notify_event_waiters(session_id)
        return result

    def notify_event_waiters(self, session_id):
        """Wake in-process SSE/event watchers after an external transaction commits durable events."""
        key = (self.path.resolve(), session_id)
        with _event_lock:
            for loop, signal in list(_event_waiters.get(key, ())):
                if not loop.is_closed():
                    try:
                        loop.call_soon_threadsafe(signal.set)
                    except RuntimeError:
                        pass

    @contextmanager
    def watch_events(self, session_id):
        """Yield an asyncio.Event signalled immediately when durable events commit in-process."""
        key = (self.path.resolve(), session_id)
        signal = asyncio.Event()
        waiter = (asyncio.get_running_loop(), signal)
        with _event_lock:
            _event_waiters.setdefault(key, set()).add(waiter)
        try:
            yield signal
        finally:
            with _event_lock:
                group = _event_waiters.get(key)
                if group:
                    group.discard(waiter)
                    if not group:
                        del _event_waiters[key]

    def request_stop(self, session_id):
        with self.connect() as db:
            db.execute(
                "UPDATE agent_sessions SET stop_requested=1 WHERE session_id=?",
                (session_id,),
            )
            row = db.execute(
                "SELECT active_turn,stop_requested FROM agent_sessions WHERE session_id=?",
                (session_id,),
            ).fetchone()
        key = (self.path.resolve(), session_id)
        with _stop_lock:
            for loop, signal in list(_stop_waiters.get(key, ())):
                if not loop.is_closed():
                    try:
                        loop.call_soon_threadsafe(signal.set)
                    except RuntimeError:
                        pass
        return dict(row) if row else {"active_turn": None, "stop_requested": False}

    async def wait_for_stop(self, session_id):
        """Local requests wake immediately; the durable flag also covers other processes."""
        key = (self.path.resolve(), session_id)
        waiter = (asyncio.get_running_loop(), asyncio.Event())
        with _stop_lock:
            _stop_waiters.setdefault(key, set()).add(waiter)
        try:
            while not self.stopped(session_id):
                try:
                    await asyncio.wait_for(waiter[1].wait(), timeout=1)
                    return
                except TimeoutError:
                    pass
        finally:
            with _stop_lock:
                _stop_waiters[key].discard(waiter)
                if not _stop_waiters[key]:
                    del _stop_waiters[key]

    def stop_status(self, session_id):
        with self.connect() as db:
            active = db.execute(
                "SELECT active_turn FROM agent_sessions WHERE session_id=?", (session_id,)
            ).fetchone()
            inflight = db.execute(
                "SELECT 1 FROM agent_intents WHERE session_id=? AND status='inflight_after_cancel' LIMIT 1",
                (session_id,),
            ).fetchone()
        return 'stopping' if (active and active[0]) or inflight else 'cancelled'

    def stopped(self, session_id):
        with self.connect() as db:
            row = db.execute(
                "SELECT stop_requested FROM agent_sessions WHERE session_id=?",
                (session_id,),
            ).fetchone()
        return bool(row and row[0])

    def clear_stop(self, session_id):
        """Clear a finished stop flag when the session is idle so new UI workflows can deliver receipts."""
        with self.connect() as db:
            db.execute(
                "UPDATE agent_sessions SET stop_requested=0 WHERE session_id=? AND active_turn IS NULL",
                (session_id,),
            )

    def append(self, session_id, turn_id, group_id, message, *, continuation=None):
        with self.connect() as db:
            return self._append_message_sql(db, session_id, turn_id, group_id, message, continuation=continuation)

    def append_external(self, session_id, study_id, event_id, content):
        self.ensure(session_id, study_id)
        with self.connect() as db:
            return self._append_external_sql(db, session_id, event_id, content)

    def view(self, session_id):
        with self.connect() as db:
            session = dict(
                db.execute(
                    "SELECT * FROM agent_sessions WHERE session_id=?", (session_id,)
                ).fetchone()
            )
            rows = [
                dict(r)
                for r in db.execute(
                    "SELECT m.seq,m.turn_id,m.group_id,COALESCE(o.message,m.message) AS message FROM agent_messages m LEFT JOIN context_observations o ON o.session_id=m.session_id AND o.seq=m.seq WHERE m.session_id=? AND m.seq>? ORDER BY m.seq",
                    (session_id, session["compacted_through"]),
                )
            ]
        for row in rows:
            row["message"] = Message.from_dict(json.loads(row["message"]))
        return session, rows

    def prune_observations(self, session_id, revision, replacements):
        """Replace working observations only; raw history remains immutable."""
        with self.connect() as db:
            changed = db.execute(
                "UPDATE agent_sessions SET revision=revision+1 WHERE session_id=? AND revision=?",
                (session_id, revision),
            ).rowcount
            if not changed:
                raise ContextLimit('Context changed while pruning; retry with fresh facts')
            db.executemany(
                "INSERT OR REPLACE INTO context_observations VALUES(?,?,?)",
                [(session_id, seq, encode(message.as_dict())) for seq, message in replacements],
            )
            db.execute("DELETE FROM agent_continuations WHERE session_id=?", (session_id,))

    def compact(self, session_id, revision, through, summary):
        with self.connect() as db:
            cur = db.execute(
                "UPDATE agent_sessions SET compacted_through=?,summary=?,revision=revision+1 WHERE session_id=? AND revision=?",
                (through, encode(summary), session_id, revision),
            )
            if cur.rowcount:
                db.execute(
                    "INSERT OR IGNORE INTO archived_ref_index SELECT session_id,seq,NULL FROM agent_messages WHERE session_id=? AND seq<=?",
                    (session_id, through),
                )
        return bool(cur.rowcount)

    def intent(
        self,
        session_id,
        turn_id,
        group_id,
        call,
        arguments,
        *,
        call_index=None,
        intent_id=None,
    ):
        intent_id = intent_id or "intent-" + uuid.uuid4().hex
        with self.connect() as db:
            db.execute(
                "INSERT INTO agent_intents(intent_id,session_id,turn_id,group_id,call_id,tool,arguments,status,result,created,owner_pid,owner_started,call_index) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    intent_id,
                    session_id,
                    turn_id,
                    group_id,
                    call.id,
                    call.name,
                    encode(arguments),
                    "prepared",
                    None,
                    time.time(),
                    os.getpid(),
                    psutil.Process().create_time(),
                    call_index,
                ),
            )
        return intent_id

    def intent_status(self, intent_id, status, result=None):
        with self.connect() as db:
            previous = db.execute(
                "SELECT status FROM agent_intents WHERE intent_id=?", (intent_id,)
            ).fetchone()
            db.execute(
                "UPDATE agent_intents SET status=?,result=? WHERE intent_id=?",
                (status, encode(result) if result is not None else None, intent_id),
            )
        return previous[0] if previous else None

    def guard_live_mutations(self, session_id):
        with self.connect() as db:
            rows = db.execute(
                "SELECT * FROM agent_intents WHERE session_id=? AND status='inflight_after_cancel'",
                (session_id,),
            ).fetchall()
        if any(self._owner_running(row) for row in rows):
            raise SessionBusy(
                "A cancelled turn still has a dispatched mutation finishing; query its ledger before continuing"
            )

    @staticmethod
    def _owner_running(row):
        if row['owner_pid'] is None:
            return False
        try:
            return psutil.Process(row['owner_pid']).create_time() == row['owner_started']
        except psutil.NoSuchProcess:
            return False
        except psutil.AccessDenied:
            return True

    def mark_inflight_cancel(self, intent_id):
        with self.connect() as db:
            db.execute(
                "UPDATE agent_intents SET status='inflight_after_cancel' WHERE intent_id=? AND status='dispatched'",
                (intent_id,),
            )

    def recover(self, session_id, service):
        # Called only under turn_gate. Never replay side effects after an interrupted turn.
        with self.connect() as db:
            inflight = db.execute(
                "SELECT * FROM agent_intents WHERE session_id=? AND status='inflight_after_cancel'", (session_id,)
            ).fetchall()
            for intent in inflight:
                if not self._owner_running(intent):
                    db.execute("UPDATE agent_intents SET status='unknown' WHERE intent_id=? AND status='inflight_after_cancel'",
                               (intent['intent_id'],))
        session, rows = self.view(session_id)
        results = {
            (r["group_id"], r["message"].tool_call_id)
            for r in rows
            if r["message"].role == "tool"
        }
        with self.connect() as db:
            intents = {
                (r["group_id"], r["call_id"]): dict(r)
                for r in db.execute(
                    "SELECT * FROM agent_intents WHERE session_id=?", (session_id,)
                )
            }
            pending_groups = {
                r["group_id"]
                for r in intents.values()
                if r["status"] == "waiting_approval"
            }
            persisted_groups = {
                r[0]
                for r in db.execute(
                    "SELECT DISTINCT group_id FROM agent_messages WHERE session_id=?",
                    (session_id,),
                )
            }
            abandoned_groups = {
                r[0]
                for r in db.execute(
                    "SELECT DISTINCT group_id FROM agent_events WHERE session_id=? AND json_extract(event,'$.type')='stream.abandoned'",
                    (session_id,),
                )
            }
            if abandoned_groups:
                skipped_json = encode({
                    "ok": False,
                    "skipped": True,
                    "dispatched": False,
                    "reason": "user_steered",
                    "message": "Skipped before execution because the researcher updated instructions.",
                })
                for group_id in abandoned_groups:
                    db.execute(
                        "UPDATE agent_intents SET status='cancelled_before_dispatch', result=? "
                        "WHERE session_id=? AND group_id=? AND status='prepared'",
                        (skipped_json, session_id, group_id),
                    )
        # A provider may complete a pure read before completing its response.
        # Reconstruct those durable facts after cancellation/crash, without replay.
        # Explicitly user-abandoned stream groups skip synthetic native call reconstruction.
        recorded_calls = {
            (r["group_id"], c.id) for r in rows for c in r["message"].tool_calls
        }
        orphan_groups = {}
        for key, intent in intents.items():
            if (
                key not in recorded_calls
                and intent["group_id"] not in persisted_groups
                and intent["group_id"] not in abandoned_groups
            ):
                orphan_groups.setdefault(intent["group_id"], []).append(intent)
        for group_id, group in orphan_groups.items():
            group.sort(
                key=lambda i: (
                    i["call_index"] if i["call_index"] is not None else 0,
                    i["created"],
                )
            )
            calls = [
                ToolCall(i["call_id"], i["tool"], json.loads(i["arguments"]))
                for i in group
            ]
            self.append(
                session_id,
                None,
                group_id,
                Message(
                    "assistant",
                    "Interrupted provider response; completed-call facts retained. Pending side effects were not replayed.",
                    calls,
                ),
            )
        if orphan_groups:
            _, rows = self.view(session_id)
        for row in rows:
            if row["group_id"] in pending_groups:
                continue
            for call in row["message"].tool_calls:
                if (row["group_id"], call.id) in results:
                    continue
                intent = intents.get((row["group_id"], call.id))
                result = {
                    "ok": False,
                    "error": "interrupted_before_result",
                    "replay_allowed": False,
                }
                if intent:
                    if intent["status"] == "inflight_after_cancel":
                        result["error"] = (
                            "mutation_still_running_or_outcome_unknown; no replay"
                        )
                        self.append(
                            session_id,
                            row["turn_id"],
                            row["group_id"],
                            Message("tool", encode(result), tool_call_id=call.id),
                        )
                        self.append_event(
                            session_id,
                            intent["turn_id"],
                            row["group_id"],
                            {
                                "type": "tool_progress",
                                "call_id": call.id,
                                "name": call.name,
                                "stage": "recovery_unknown",
                                "intent_id": intent["intent_id"],
                            },
                        )
                        continue
                    if intent["result"] is not None:
                        result = json.loads(intent["result"])
                    elif intent["status"] == "prepared":
                        result["error"] = "cancelled_before_dispatch"
                    elif call.name == "submit_experiment":
                        proposal = json.loads(intent["arguments"]).get("proposal", {})
                        try:
                            result = {
                                "ok": True,
                                "reconciled": True,
                                "value": service.get(proposal["run_id"]),
                            }
                        except (KeyError, ValueError):
                            result["error"] = (
                                "outcome_unknown; query ledger before any new submission"
                            )
                    elif call.name in {"ssh_run", "ssh_cancel"}:
                        from ..ssh_jobs import SSHJobs

                        try:
                            job_id = json.loads(intent["arguments"])["job_id"]
                            result = {
                                "ok": True,
                                "reconciled": True,
                                "value": SSHJobs(
                                    service.settings, session["study_id"], session_id
                                ).status(job_id),
                            }
                        except (OSError, ValueError, RuntimeError, KeyError):
                            result["error"] = (
                                "SSH outcome unknown; query ssh_status with the same job_id. Do not resubmit with a new ID."
                            )
                    status = (
                        "reconciled"
                        if result.get("ok")
                        else "cancelled"
                        if intent["status"] == "prepared"
                        else "unknown"
                    )
                    self.intent_status(intent["intent_id"], status, result)
                    self.append_event(
                        session_id,
                        intent["turn_id"],
                        row["group_id"],
                        {
                            "type": "tool_progress",
                            "call_id": call.id,
                            "name": call.name,
                            "stage": "recovered",
                            "status": status,
                            "intent_id": intent["intent_id"],
                        },
                    )
                self.append(
                    session_id,
                    row["turn_id"],
                    row["group_id"],
                    Message("tool", encode(result), tool_call_id=call.id),
                )

    def budget(self, session_id, settings=None, *, simulated=False, source=None):
        source = source or ("simulated" if simulated else "api")
        with self.connect() as db:
            rows = [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM agent_requests WHERE session_id=? AND source=?",
                    (session_id, source),
                )
            ]
        known = sum(
            r["input_tokens"] + r["output_tokens"]
            for r in rows
            if r["input_tokens"] is not None and r["output_tokens"] is not None
        )
        reserved = sum(r["reserved_tokens"] for r in rows if r["status"] == "reserved")
        unknown = sum(r["reserved_tokens"] for r in rows if r["status"] == "unknown")
        result = {
            "source": source,
            "simulated": source == "simulated",
            "requests": len(rows),
            "spent_tokens": known,
            "reserved_tokens": reserved,
            "unknown_usage_reservation": unknown,
            "usage_known": not any(
                r["status"] in {"unknown", "reserved"} for r in rows
            ),
            "cost": sum(r["cost"] for r in rows)
            if rows and all(r["cost"] is not None for r in rows)
            else None,
            "token_estimator": "UTF-8 byte upper estimate; not measured tokens",
        }
        return result

    @staticmethod
    def _study_id(db, sid, settings):
        row = db.execute(
            "SELECT study_id FROM agent_sessions WHERE session_id=?", (sid,)
        ).fetchone()
        return settings.active_study_id or (row[0] if row else None)

    def reserve_request(
        self, session_id, turn_id, tokens, settings, *, source=None, role="main"
    ):
        request_id = "req-" + uuid.uuid4().hex
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            provider = db.execute(
                "SELECT provider FROM agent_turns WHERE turn_id=?", (turn_id,)
            ).fetchone()[0]
            source = source or (
                provider if provider in {"simulated", "external"} else "api"
            )
            if source not in {"api", "simulated", "external"}:
                raise ValueError("Request source must be api, simulated or external")
            from .usage import price_snapshot
            price = price_snapshot(settings, settings.model)
            db.execute(
                "INSERT INTO agent_requests(request_id,session_id,turn_id,reserved_tokens,status,source,study_id) VALUES(?,?,?,?,?,?,?)",
                (
                    request_id,
                    session_id,
                    turn_id,
                    tokens,
                    "reserved",
                    source,
                    self._study_id(db, session_id, settings),
                ),
            )
            db.execute(
                "INSERT INTO agent_request_details VALUES(?,?)",
                (
                    request_id,
                    encode(
                        {
                            "role": role,
                            "provider": settings.provider,
                            "requested_model": settings.model,
                            "price": price,
                            "cost": None,
                            "started": time.time(),
                        }
                    ),
                ),
            )
        return request_id

    def record_context(self, request_id, session_id, measurement, calibration=None):
        with self.connect() as db:
            db.execute(
                "INSERT INTO agent_context_metrics VALUES(?,?,?,?) ON CONFLICT(request_id) DO UPDATE SET calibration=excluded.calibration",
                (
                    request_id,
                    session_id,
                    encode(measurement),
                    encode(calibration) if calibration else None,
                ),
            )

    def settle_request(
        self, request_id, usage, prices, *, actual_model=None, receipt=None, abort_reason=None
    ):
        known = usage.total is not None
        cost = None
        if known and "input_per_million" in prices and "output_per_million" in prices:
            cost = (
                usage.input_tokens * float(prices["input_per_million"])
                + usage.output_tokens * float(prices["output_per_million"])
            ) / 1_000_000
        with self.connect() as db:
            row = db.execute(
                "SELECT source FROM agent_requests WHERE request_id=?", (request_id,)
            ).fetchone()
            if row and row["source"] != "api":
                cost = 0.0
            detail = db.execute(
                "SELECT body FROM agent_request_details WHERE request_id=?",
                (request_id,),
            ).fetchone()
            if detail:
                from dataclasses import asdict
                from .usage import cost as estimate_cost

                body = json.loads(detail[0])
                amount = (
                    "0"
                    if row["source"] != "api"
                    else estimate_cost(usage, body["price"])
                )
                if (
                    row["source"] == "api"
                    and actual_model
                    and actual_model != body["price"]["model"]
                ):
                    amount = None
                    body["cost_reason"] = "actual model has no matching price snapshot"
                body.update(
                    usage=asdict(usage),
                    actual_model=actual_model or body["requested_model"],
                    cost=amount,
                    cost_status="estimated" if amount is not None else "unknown",
                    finished=time.time(),
                    receipt=receipt,
                )
                if abort_reason:
                    body["abort_reason"] = abort_reason
                cost = float(amount) if amount is not None else None
                db.execute(
                    "UPDATE agent_request_details SET body=? WHERE request_id=?",
                    (encode(body), request_id),
                )
            db.execute(
                "UPDATE agent_requests SET input_tokens=?,output_tokens=?,status=?,cost=? WHERE request_id=?",
                (
                    usage.input_tokens,
                    usage.output_tokens,
                    "spent" if known else "unknown",
                    cost,
                    request_id,
                ),
            )

    def snapshot(self, session_id, limit=40):
        limit = min(max(int(limit), 1), 100)
        with self.connect() as db:
            session = db.execute(
                "SELECT * FROM agent_sessions WHERE session_id=?", (session_id,)
            ).fetchone()
            if not session:
                return {
                    "session": None,
                    "turns": [],
                    "messages": [],
                    "intents": [],
                    "events": [],
                    "budget": self.budget(session_id),
                    "simulated_budget": self.budget(session_id, simulated=True),
                    "external_budget": self.budget(session_id, source="external"),
                }
            turns = [
                dict(r)
                for r in db.execute(
                    "SELECT t.*,l.task_id,COALESCE(json_extract(l.profile,'$.origin'),'user') AS origin FROM agent_turns t LEFT JOIN task_turns l USING(turn_id) WHERE t.session_id=? ORDER BY t.started DESC LIMIT ?",
                    (session_id, min(limit, 20)),
                )
            ]
            failed_turns = [turn['turn_id'] for turn in turns if turn['finish_reason'] in {'model_error', 'tool_error', 'runtime_error'}]
            errors = {}
            if failed_turns:
                placeholders = ','.join('?' for _ in failed_turns)
                errors = {row['turn_id']: json.loads(row['event']).get('diagnostic') for row in db.execute(
                    f"SELECT turn_id,event FROM agent_events WHERE turn_id IN ({placeholders}) AND json_extract(event,'$.type')='error' ORDER BY seq",
                    failed_turns,
                )}
            for turn in turns:
                if turn['finish_reason'] in {'model_error', 'tool_error', 'runtime_error'}:
                    turn['error'] = errors.get(turn['turn_id'])
            messages = [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM agent_messages WHERE session_id=? ORDER BY seq DESC LIMIT ?",
                    (session_id, limit),
                )
            ][::-1]
            intents = [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM agent_intents WHERE session_id=? ORDER BY created DESC, call_index DESC LIMIT ?",
                    (session_id, limit),
                )
            ]
            events = [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM agent_events WHERE session_id=? ORDER BY seq DESC LIMIT ?",
                    (session_id, limit),
                )
            ][::-1]
        for row in messages:
            row["message"] = Message.from_dict(json.loads(row["message"])).as_dict(include_image_data=False)
        for row in intents:
            row["arguments"] = json.loads(row["arguments"])
            row["result"] = json.loads(row["result"]) if row["result"] else None
        events = [{**json.loads(r.pop("event")), **r} for r in events]
        for event in events:
            if event.get('type') == 'response_complete':
                event['reply']['message'] = Message.from_dict(event['reply']['message']).as_dict(include_image_data=False)
        status = self.stop_status(session_id) if session['stop_requested'] else 'running' if session['active_turn'] else 'idle'
        return {
            "session": {**dict(session), 'status': status},
            "turns": turns,
            "messages": messages,
            "intents": intents,
            "events": events,
            "budget": self.budget(session_id),
            "simulated_budget": self.budget(session_id, simulated=True),
            "external_budget": self.budget(session_id, source="external"),
        }
