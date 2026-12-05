"""Concurrent sessions, serialized turns, and result Inbox wakeups.

Concurrency & locking invariants:
1. Per-session exclusivity: only one `_run` task executes per session (`running[sid]`),
   guarded by `SessionStore.turn_gate(sid)` across SQLite transactions and process restarts.
2. Live steering & preemption: `active_runs[sid]` holds the active `SteerController`.
   API calls persist queued steers/interrupts in `turn_submissions` first, then signal
   `controller.notify(...)` so the running engine wakes at the next step or stream boundary.
3. Stop scoping: `request_stop(sid)` fences active runs and cancels in-flight inbox items
   for that stop; any subsequent fresh user turn, workflow confirmation, or idle steer
   calls `clear_stop(sid)` so old stops never poison later work.
4. Background durable receipt delivery lives in `session_monitor.py` so this module stays
   focused on turn lifecycle, steering handoff, and cancellation.
"""

import asyncio
import json
import time
from dataclasses import dataclass, field

from . import session_monitor
from .agent.engine import SteerController
from .agent.messages import Message
from .agent.session import SessionBusy, StopRequestedDuringHandoff, encode
from .agent.provider_capabilities import session_settings
from .agent.prompt_registry import load
from .host import OwnedHost
from .projects import Projects
from .task_reports import build as report
from .turn_submissions import SteerConflict, TurnSubmissions

IDLE_STEER_CONTINUABLE_REASONS = frozenset({
    "completed",
    "needs_input",
    "waiting_for_configuration",
    "waiting_for_command",
    "waiting_for_ssh",
    "waiting_for_experiment",
})

WORKFLOW_RESULT_TOOLS = {
    "read_workflow", "propose_followup", "read_memory", "read_evidence",
    "read_context_artifact", "read_artifact", "get_experiment", "describe_catalog_algorithm",
}


@dataclass
class LiveResponse:
    turn_id: str
    block_id: str | None = None
    chunks: list[str] = field(default_factory=list)
    created: float = 0

    def snapshot(self):
        return {'turn_id': self.turn_id, 'block_id': self.block_id,
                'partial_text': ''.join(self.chunks), 'created': self.created}


class SessionRuntime:
    def __init__(self, service):
        self.service = service
        self.projects = Projects(service.settings)
        self.running = {}
        self.active_runs = {}
        self.background = set()
        self.subscribers, self.live = {}, {}
        self.monitor_health = {"status": "starting"}
        self._inbox_retry = {}
        self.submissions = TurnSubmissions(self.projects.sessions)
        self._recover_orphans()

    def subscribe(self, sid):
        queue = asyncio.Queue(maxsize=2048)
        self.subscribers.setdefault(sid, set()).add(queue)
        return queue

    def unsubscribe(self, sid, queue):
        self.subscribers[sid].discard(queue)
        if not self.subscribers[sid]:
            del self.subscribers[sid]

    def publish(self, event):
        sid = event['session_id']
        if event['type'] == 'text_delta':
            live = self.live.get(sid)
            if live is None or live.block_id != event['block_id']:
                live = self.live[sid] = LiveResponse(event['turn_id'], event['block_id'])
            live.chunks.append(event['delta'])
            live.created = event['created']
        elif event['type'] == 'response_complete':
            self.live[sid] = LiveResponse(event['turn_id'], chunks=[event['reply']['message']['text']],
                                          created=event['created'])
        if not event.get('ephemeral'):
            return
        for queue in list(self.subscribers.get(sid, ())):
            if queue.full():
                # Only transient deltas live here. Durable events are replayed
                # independently from SQLite; request a snapshot after overflow.
                while not queue.empty():
                    queue.get_nowait()
                import uuid
                queue.put_nowait({"type":"stream_resync", "session_id":sid,
                    "turn_id":event["turn_id"], "created":time.time(), "ephemeral":True,
                    "stream_id":"resync-"+uuid.uuid4().hex})
            queue.put_nowait(event)

    def live_snapshot(self, sid):
        live = self.live.get(sid)
        return live.snapshot() if live else {}

    def _recover_orphans(self):
        sessions = self.projects.sessions
        with sessions.connect() as db:
            ids = [
                r[0]
                for r in db.execute(
                    "SELECT session_id FROM agent_sessions s WHERE active_turn IS NOT NULL "
                    "OR EXISTS (SELECT 1 FROM agent_intents i WHERE i.session_id=s.session_id AND i.status='inflight_after_cancel') "
                    "OR EXISTS (SELECT 1 FROM turn_submissions r WHERE r.session_id=s.session_id AND r.status IN ('accepted','running','queued_steer','queued_interrupt','applying'))"
                )
            ]
        for sid in ids:
            try:
                with sessions.turn_gate(sid):
                    with sessions.connect() as db:
                        # Older versions could save the turn before updating its receipt.
                        db.execute(
                            "UPDATE turn_submissions AS r SET status=t.finish_reason, error=NULL, updated=? "
                            "FROM agent_turns AS t WHERE r.session_id=? AND r.turn_id=t.turn_id "
                            "AND t.session_id=r.session_id AND r.status IN ('accepted','running') "
                            "AND t.ended IS NOT NULL AND t.finish_reason IS NOT NULL",
                            (time.time(), sid),
                        )
                        # Never replay an unowned request: it may already have
                        # produced side effects before the process stopped.
                        db.execute(
                            "UPDATE turn_submissions SET status='interrupted', error=?, updated=? "
                            "WHERE session_id=? AND status IN ('accepted','running')",
                            ("Process stopped; inspect saved messages before starting a new request", time.time(), sid),
                        )
                        db.execute(
                            "UPDATE turn_submissions SET status='expired_queued', error=?, updated=? "
                            "WHERE session_id=? AND status IN ('queued_steer','queued_interrupt','applying')",
                            ("上次未送达，可放入输入框重新发送", time.time(), sid),
                        )
                        pending = db.execute(
                            "SELECT i.turn_id FROM agent_intents i JOIN agent_sessions s ON s.active_turn=i.turn_id WHERE s.session_id=? AND i.status='waiting_approval' LIMIT 1",
                            (sid,),
                        ).fetchone()
                        if pending:
                            db.execute(
                                "UPDATE agent_turns SET ended=?,finish_reason='waiting_approval',wait_started=COALESCE(wait_started,?) WHERE turn_id=?",
                                (time.time(), time.time(), pending[0]),
                            )
                            db.execute(
                                "UPDATE agent_sessions SET active_turn=NULL WHERE session_id=?",
                                (sid,),
                            )
                    if pending:
                        continue
                    sessions.recover(sid, self.service)
                    with sessions.connect() as db:
                        stopped_tasks = [row[0] for row in db.execute(
                            "SELECT id FROM tasks WHERE session_id=? AND status='stopping'", (sid,)
                        )]
                    for task_id in stopped_tasks:
                        report(self.service, task_id, status='cancelled')
                    with sessions.connect() as db:
                        row = db.execute(
                            "SELECT active_turn FROM agent_sessions WHERE session_id=?",
                            (sid,),
                        ).fetchone()
                        if not row or not row[0]:
                            continue
                        tid = row[0]
                        link = db.execute(
                            "SELECT task_id FROM task_turns WHERE turn_id=?", (tid,)
                        ).fetchone()
                        db.execute(
                            "UPDATE agent_turns SET ended=?,finish_reason='interrupted' WHERE turn_id=? AND ended IS NULL",
                            (time.time(), tid),
                        )
                        db.execute(
                            "UPDATE agent_sessions SET active_turn=NULL WHERE session_id=?",
                            (sid,),
                        )
                        db.execute(
                            "UPDATE agent_requests SET status='unknown' WHERE session_id=? AND status='reserved'",
                            (sid,),
                        )
                    if link:
                        report(self.service, link[0], status="interrupted")
                    sessions.append_event(
                        sid,
                        tid,
                        tid,
                        {
                            "type": "turn.paused",
                            "status": "interrupted",
                            "task_id": link[0] if link else None,
                        },
                    )
            except SessionBusy:
                continue

    def _is_running(self, sid: str) -> bool:
        return sid in self.running and not self.running[sid].done()

    def has_active_work(self, sid: str) -> bool:
        """True when a session has an active turn, pending approval, or waiting background command."""
        if self._is_running(sid):
            return True
        with self.projects.sessions.connect() as db:
            if db.execute(
                "SELECT 1 FROM tasks WHERE session_id=? AND status NOT IN ('completed','cancelled','failed') LIMIT 1",
                (sid,),
            ).fetchone():
                return True
            if db.execute(
                "SELECT 1 FROM agent_turns WHERE session_id=? AND (finish_reason IS NULL OR finish_reason IN "
                "('waiting_approval','waiting_for_command','waiting_for_ssh','waiting_for_experiment')) LIMIT 1",
                (sid,),
            ).fetchone():
                return True
            if db.execute(
                "SELECT 1 FROM action_approvals WHERE session_id=? AND status IN ('awaiting_user','awaiting_review','approved') LIMIT 1",
                (sid,),
            ).fetchone():
                return True
            if db.execute(
                "SELECT 1 FROM turn_submissions WHERE session_id=? AND status IN ('accepted','running','queued_steer','queued_interrupt','applying') LIMIT 1",
                (sid,),
            ).fetchone():
                return True
            if db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='scientific_records'"
            ).fetchone() and db.execute(
                "SELECT 1 FROM scientific_records WHERE kind='workflow' "
                "AND json_extract(body,'$.session_id')=? "
                "AND json_extract(body,'$.status') NOT IN ('completed','completed_with_failures','failed','cancelled') LIMIT 1",
                (sid,),
            ).fetchone():
                return True
            if db.execute(
                "SELECT 1 FROM jobs j JOIN session_studies ss ON ss.study_id=j.study_id "
                "WHERE ss.owner_session_id=? AND j.status IN ('queued','running','cancelling','unknown') LIMIT 1",
                (sid,),
            ).fetchone():
                return True
        return False

    def prepare_attachments(self, sid: str, attachment_ids, *, session=None):
        """Decode and validate attachment images & manifest (safe to run in a threadpool)."""
        attachment_ids = list(attachment_ids or ())
        if not attachment_ids:
            return [], ""
        session = session or self.projects.session(sid)
        from .agent.attachments import AttachmentStore
        store = AttachmentStore(self.service.settings.workspace, sid)
        selected, caps, _ = session_settings(self.service.settings, session)
        images = store.images(attachment_ids, caps, token_budget=selected.context_image_tokens)
        suffix = "\nSelected attachments (source data):\n" + encode(store.describe(attachment_ids))
        return images, suffix

    def _is_stopping(self, sid: str) -> bool:
        sessions = self.projects.sessions
        if sessions.stopped(sid) and sessions.stop_status(sid) == "stopping":
            return True
        with sessions.connect() as db:
            inflight = db.execute(
                "SELECT 1 FROM agent_intents WHERE session_id=? AND status='inflight_after_cancel' LIMIT 1",
                (sid,),
            ).fetchone()
        return bool(inflight)

    def _waiting_approval_target(self, sid: str) -> dict | None:
        """Return waiting_approval turn + its actionable manual approvals (excluding workflow/playbook/mcp)."""
        sessions = self.projects.sessions
        with sessions.connect() as db:
            waiting = db.execute(
                "SELECT t.turn_id, l.task_id FROM agent_turns t LEFT JOIN task_turns l USING(turn_id) "
                "WHERE t.session_id=? AND t.finish_reason='waiting_approval' ORDER BY t.started DESC LIMIT 1",
                (sid,),
            ).fetchone()
            if not waiting:
                return None
            has_table = db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='action_approvals'"
            ).fetchone()
            if not has_table:
                return None
            approvals = [
                dict(r)
                for r in db.execute(
                    "SELECT a.id, a.intent_id FROM action_approvals a "
                    "JOIN agent_intents i ON i.intent_id=a.intent_id "
                    "WHERE a.session_id=? AND i.turn_id=? AND a.status='awaiting_user' "
                    "ORDER BY a.created ASC",
                    (sid, waiting["turn_id"]),
                ).fetchall()
                if not r["intent_id"].startswith(("workflow-", "playbook:", "mcp-"))
            ]
        return {
            "task_id": waiting["task_id"],
            "turn_id": waiting["turn_id"],
            "approvals": approvals,
        }

    def steering_state(self, sid: str) -> dict:
        """Authoritative steering target & available Phase 1+2 actions for UI snapshot."""
        session = self.projects.session(sid)
        active = self.active_runs.get(sid) if self._is_running(sid) else None
        stopping = self._is_stopping(sid)
        if active and active.get("turn_id") and not stopping:
            task_id = active["task_id"]
            turn_id = active["turn_id"]
            pending = self.submissions.pending_for_task(sid, task_id)
            if pending is None:
                actions = ["steer", "interrupt"]
            elif pending["status"] == "queued_steer":
                actions = ["withdraw", "promote"]
            elif pending["status"] == "queued_interrupt":
                actions = ["withdraw"]
            else:
                actions = []
            return {
                "task_id": task_id,
                "turn_id": turn_id,
                "approval_id": None,
                "actions": actions,
                "pending": pending,
            }
        pending = self.submissions.pending_for_session(sid)
        if not stopping:
            waiting = self._waiting_approval_target(sid)
            if waiting and waiting["task_id"]:
                single = waiting["approvals"][0]["id"] if len(waiting["approvals"]) == 1 else None
                return {
                    "task_id": waiting["task_id"],
                    "turn_id": waiting["turn_id"],
                    "approval_id": single,
                    "actions": ["reject_and_steer"] if single else [],
                    "pending": pending,
                }
        return {
            "task_id": session["active_task_id"],
            "turn_id": None,
            "approval_id": None,
            "actions": [],
            "pending": pending,
        }

    def withdraw(self, sid: str, request_id: str):
        """Withdraw a queued steering submission; idempotent on already-withdrawn receipts."""
        changed, receipt = self.submissions.withdraw(sid, request_id)
        if changed:
            active = self.active_runs.get(sid)
            if active and active.get("controller") is not None:
                active["controller"].clear_if_empty()
            self.projects.sessions.append_event(
                sid,
                None,
                request_id,
                {
                    "type": "submission.changed",
                    "request_id": request_id,
                    "task_id": receipt.get("task_id"),
                    "status": "withdrawn",
                },
            )
        return receipt

    def promote(self, sid: str, request_id: str):
        """Promote a queued_steer submission to queued_interrupt and signal the active stream."""
        active = self.active_runs.get(sid) if self._is_running(sid) else None
        if not active or not active.get("turn_id"):
            existing = self.submissions.read(sid, request_id)
            if existing is None:
                raise KeyError("Unknown submission")
            if existing["status"] == "queued_interrupt":
                return existing
            raise SteerConflict(
                "target_changed",
                "当前没有运行中的目标轮次，无法升级该排队项",
                current=self.steering_state(sid),
            )
        changed, receipt = self.submissions.promote(
            sid,
            request_id,
            expected_task_id=active["task_id"],
            expected_turn_id=active["turn_id"],
        )
        if changed:
            if active.get("controller") is not None:
                active["controller"].notify_queued(interrupt=True)
            self.projects.sessions.append_event(
                sid,
                active["turn_id"],
                request_id,
                {
                    "type": "submission.changed",
                    "request_id": request_id,
                    "task_id": receipt.get("task_id"),
                    "status": "queued_interrupt",
                },
            )
        return receipt

    def _validate_reject_approval_target(
        self, sid: str, expected_task_id: str, expected_turn_id: str, expected_approval_id: str
    ):
        """Synchronously pre-verify the target manual approval before accepting a reject-and-steer request."""
        if self._is_running(sid):
            raise SteerConflict(
                "target_changed",
                "当前已有运行中的轮次，原审批状态已变化",
                current=self.steering_state(sid),
            )
        waiting = self._waiting_approval_target(sid)
        if (
            not waiting
            or waiting["task_id"] != expected_task_id
            or waiting["turn_id"] != expected_turn_id
        ):
            raise SteerConflict(
                "target_changed",
                "原审批轮次已结束或已切换，草稿已保留",
                current=self.steering_state(sid),
            )
        ids = [a["id"] for a in waiting["approvals"]]
        if expected_approval_id not in ids:
            with self.projects.sessions.connect() as db:
                row = db.execute(
                    "SELECT intent_id, status FROM action_approvals WHERE id=? AND session_id=?",
                    (expected_approval_id, sid),
                ).fetchone()
            if row and row["intent_id"].startswith(("workflow-", "playbook:", "mcp-")):
                raise SteerConflict(
                    "unsupported_approval",
                    "工作流、Playbook 或 MCP 独立审批不支持此入口",
                    current=self.steering_state(sid),
                )
            raise SteerConflict(
                "target_changed",
                "该审批已处理或不属于当前待审轮次，草稿已保留",
                current=self.steering_state(sid),
            )
        if len(ids) > 1:
            raise SteerConflict(
                "multiple_approvals",
                "同组还有其他待决审批，请先逐项处理",
                current=self.steering_state(sid),
            )

    def _validate_idle_steer_target(self, sid: str, expected_task_id: str, expected_turn_id: str):
        """Verify target turn is the latest turn of active_task_id and ended in a continuable state."""
        session = self.projects.session(sid)
        if session["active_task_id"] != expected_task_id:
            raise SteerConflict(
                "target_changed",
                "当前任务已切换，草稿已保留，请确认后再发送",
                current=self.steering_state(sid),
            )
        with self.projects.sessions.connect() as db:
            waiting = db.execute(
                "SELECT turn_id FROM agent_turns WHERE session_id=? AND finish_reason='waiting_approval' LIMIT 1",
                (sid,),
            ).fetchone()
            if waiting:
                raise SteerConflict(
                    "approval_required",
                    "当前有待人工审批的操作，请先处理审批后再继续",
                    current=self.steering_state(sid),
                )
            latest = db.execute(
                "SELECT t.turn_id, t.finish_reason FROM agent_turns t "
                "JOIN task_turns l USING(turn_id) "
                "WHERE t.session_id=? AND l.task_id=? ORDER BY t.started DESC, t.rowid DESC LIMIT 1",
                (sid, expected_task_id),
            ).fetchone()
        if not latest or latest["turn_id"] != expected_turn_id:
            raise SteerConflict(
                "target_changed",
                "目标轮次已有后继推进，草稿已保留，请确认后再发送",
                current=self.steering_state(sid),
            )
        if latest["finish_reason"] not in IDLE_STEER_CONTINUABLE_REASONS:
            raise SteerConflict(
                "target_not_continuable",
                "目标轮次未处于可接续状态，草稿已保留",
                current=self.steering_state(sid),
            )

    def submit(
        self,
        sid,
        instruction="",
        *,
        resume=False,
        task_id=None,
        attachment_ids=(),
        origin="user",
        inbox_id=None,
        external_event=None,
        request_id=None,
        mode="auto",
        expected_task_id=None,
        expected_turn_id=None,
        expected_approval_id=None,
        prepared_attachments=None,
    ):
        attachment_ids = list(attachment_ids or ())
        mode = (mode or "auto").strip()
        if mode not in {"auto", "steer", "interrupt"}:
            raise ValueError(f"Unsupported submission mode: {mode}")
        body = {
            "instruction": instruction,
            "resume": bool(resume),
            "attachment_ids": attachment_ids,
        }
        if mode != "auto" or expected_task_id is not None or expected_turn_id is not None or expected_approval_id is not None:
            body.update(
                mode=mode,
                expected_task_id=expected_task_id,
                expected_turn_id=expected_turn_id,
                expected_approval_id=expected_approval_id,
            )
        if origin in {"user", "steer"}:
            request_id = self.submissions.identity() if request_id is None else request_id
            saved = self.submissions.existing(sid, request_id, body)
            if saved:
                return saved
        else:
            request_id = None

        if mode in {"steer", "interrupt"}:
            if resume:
                raise ValueError("运行中纠偏或立即转向不能与 resume 同时使用")
            if mode == "steer" and expected_approval_id is not None:
                raise ValueError("排队纠偏不能携带 expected_approval_id")
            if not expected_task_id or not expected_turn_id:
                raise ValueError("运行中纠偏与立即转向必须提供目标任务和轮次")
            session = self.projects.session(sid)
            if session["deleted"]:
                raise KeyError("Chat was deleted")
            if session["archived"]:
                raise ValueError("Restore this archived session first")
            if not instruction.strip() and not attachment_ids:
                raise ValueError("Enter a task")
            if self._is_stopping(sid):
                raise SteerConflict("session_stopping", "当前会话正在停止，无法接收新的纠偏", current=self.steering_state(sid))
            # Validate attachments & vision BEFORE touching active state or approvals.
            images, suffix = (
                prepared_attachments
                if prepared_attachments is not None
                else self.prepare_attachments(sid, attachment_ids, session=session)
            )
            effective_instruction = (instruction.strip() or "请分析所附图片或文件的主要内容。") + suffix
            if expected_approval_id is not None:
                # Explicit "reject and steer": must match the designated waiting manual approval, never demote.
                self.projects.sessions.guard_live_mutations(sid)
                self._validate_reject_approval_target(
                    sid, expected_task_id, expected_turn_id, expected_approval_id
                )
                inserted, saved = self.submissions.accept(
                    sid, request_id, body, status="accepted", task_id=expected_task_id
                )
                if not inserted:
                    return saved
                self.running[sid] = asyncio.create_task(
                    self._run(
                        sid,
                        effective_instruction,
                        expected_task_id,
                        False,
                        "steer",
                        None,
                        None,
                        images,
                        request_id,
                        reject_approval_id=expected_approval_id,
                        reject_approval_turn_id=expected_turn_id,
                    )
                )
                self.running[sid].add_done_callback(
                    lambda t: t.exception() if not t.cancelled() else None
                )
                return self.submissions.read(sid, request_id)
            if self._is_running(sid):
                active = self.active_runs.get(sid)
                if (
                    not active
                    or not active.get("turn_id")
                    or active.get("task_id") != expected_task_id
                    or active.get("turn_id") != expected_turn_id
                ):
                    raise SteerConflict(
                        "target_changed",
                        "目标轮次已变化或尚未就绪，草稿已保留，请确认后再发送",
                        current=self.steering_state(sid),
                    )
                target_status = "queued_interrupt" if mode == "interrupt" else "queued_steer"
                inserted, saved = self.submissions.enqueue_steer(
                    sid, request_id, body, expected_task_id, status=target_status
                )
                if inserted:
                    if active.get("controller") is not None:
                        active["controller"].notify_queued(interrupt=(mode == "interrupt"))
                    self.projects.sessions.append_event(
                        sid,
                        expected_turn_id,
                        request_id,
                        {
                            "type": "submission.changed",
                            "request_id": request_id,
                            "task_id": expected_task_id,
                            "status": target_status,
                        },
                    )
                return saved
            # Target turn may have just ended naturally in the same task.
            self.projects.sessions.guard_live_mutations(sid)
            self._validate_idle_steer_target(sid, expected_task_id, expected_turn_id)
            inserted, saved = self.submissions.accept(
                sid, request_id, body, status="accepted", task_id=expected_task_id
            )
            if not inserted:
                return saved
            self.running[sid] = asyncio.create_task(
                self._run(
                    sid,
                    effective_instruction,
                    expected_task_id,
                    False,
                    "steer",
                    None,
                    None,
                    images,
                    request_id,
                    expected_idle_turn_id=expected_turn_id,
                )
            )
            self.running[sid].add_done_callback(
                lambda t: t.exception() if not t.cancelled() else None
            )
            return self.submissions.read(sid, request_id)

        if self._is_running(sid):
            raise SessionBusy("This session already has a running turn")
        self.projects.sessions.guard_live_mutations(sid)
        session = self.projects.session(sid)
        if session["deleted"]:
            raise KeyError("Chat was deleted")
        if session["archived"]:
            raise ValueError("Restore this archived session first")
        with self.projects.sessions.connect() as db:
            waiting = db.execute(
                "SELECT t.turn_id,l.task_id FROM agent_turns t LEFT JOIN task_turns l USING(turn_id) WHERE t.session_id=? AND t.finish_reason='waiting_approval' ORDER BY t.started DESC LIMIT 1",
                (sid,),
            ).fetchone()
        if waiting and not resume:
            raise SessionBusy("Resolve the waiting approval first")
        if resume and not waiting:
            instruction = instruction.strip() or (
                "Continue the current user task from its saved progress. Check pending jobs and existing "
                "receipts first, reuse completed work, and carry out the remaining steps."
            )
        if not resume and not instruction.strip():
            if not attachment_ids:
                raise ValueError("Enter a task")
            instruction = "请分析所附图片或文件的主要内容。"
        task_instruction = instruction
        if request_id is not None:
            inserted, saved = self.submissions.accept(sid, request_id, body)
            if not inserted:
                return saved
        try:
            images, suffix = (
                prepared_attachments
                if prepared_attachments is not None
                else self.prepare_attachments(sid, attachment_ids, session=session)
            )
            instruction += suffix
            task_id = (
                task_id
                or (waiting["task_id"] if resume and waiting else None)
                or (session["active_task_id"] if resume else self.projects.start_task(sid, task_instruction))
            )
            if resume and not task_id:
                raise ValueError("No task to resume")
            self.submissions.update(sid, request_id, "accepted", task_id=task_id)
            self.running[sid] = asyncio.create_task(
                self._run(
                    sid,
                    instruction,
                    task_id,
                    resume and waiting is not None,
                    origin,
                    inbox_id,
                    external_event,
                    images,
                    request_id,
                )
            )
            self.running[sid].add_done_callback(
                lambda t: t.exception() if not t.cancelled() else None
            )
            if request_id is not None:
                return self.submissions.read(sid, request_id)
            return {"session_id": sid, "task_id": task_id, "status": "queued"}
        except Exception as exc:
            self.submissions.update(sid, request_id, "failed", error=str(exc)[:1000])
            raise

    async def _run(
        self,
        sid,
        instruction,
        task_id,
        resume,
        origin,
        inbox_id=None,
        external_event=None,
        images=None,
        request_id=None,
        expected_idle_turn_id=None,
        reject_approval_id=None,
        reject_approval_turn_id=None,
    ):
        sessions = self.projects.sessions
        current_tid = None
        current_request_id = request_id
        current_origin = origin
        current_instruction = instruction
        current_images = images or []
        current_resume = resume

        try:
            session = self.projects.session(sid)
            settings, caps, window = session_settings(self.service.settings, session)
            if current_resume:
                with sessions.connect() as db:
                    frozen = db.execute(
                        "SELECT l.profile FROM task_turns l JOIN agent_turns t USING(turn_id) WHERE t.session_id=? AND t.finish_reason='waiting_approval' ORDER BY t.started DESC LIMIT 1",
                        (sid,),
                    ).fetchone()
                if frozen:
                    from .config import Settings
                    frozen_profile = json.loads(frozen[0])
                    settings = Settings.model_validate(frozen_profile["settings"])
                    caps = frozen_profile.get("capabilities", caps)
                    window = frozen_profile.get("window", window)

            def build_engine(turn_settings, turn_origin):
                host = OwnedHost(turn_settings, read_only=False)
                _, _, engine = host.prepare_engine(
                    self.service,
                    turn_settings.active_study_id,
                    session_id=sid,
                    frozen_settings=True,
                    task_id=task_id,
                    tool_names=WORKFLOW_RESULT_TOOLS if turn_origin == "workflow" else None,
                    request_role="workflow" if turn_origin == "workflow" else "main",
                )
                return engine

            engine = build_engine(settings, current_origin)
            sessions.ensure(sid, settings.active_study_id)

            with sessions.turn_gate(sid):
                sessions.guard_live_mutations(sid)
                sessions.recover(sid, self.service)
                if expected_idle_turn_id is not None:
                    self._validate_idle_steer_target(sid, task_id, expected_idle_turn_id)
                with sessions.connect() as db:
                    waiting = db.execute(
                        "SELECT * FROM agent_turns WHERE session_id=? AND finish_reason='waiting_approval' ORDER BY started DESC LIMIT 1",
                        (sid,),
                    ).fetchone()
                if waiting and not current_resume and not reject_approval_id:
                    raise SessionBusy("Resolve or cancel the pending approval before sending another turn")

                task_profile = {
                    "settings": settings.model_dump(mode="json"),
                    "capabilities": caps,
                    "window": window,
                    "origin": current_origin,
                }
                if reject_approval_id is not None:
                    current_tid = sessions.reject_approval_and_handoff(
                        sid,
                        approval_id=reject_approval_id,
                        expected_task_id=task_id,
                        expected_turn_id=reject_approval_turn_id,
                        next_provider=engine.provider.provider,
                        next_model=engine.provider.model,
                        task_profile=task_profile,
                        user_message=Message("user", current_instruction, images=current_images),
                        new_request_id=current_request_id,
                    )
                    sessions.append_event(
                        sid,
                        reject_approval_turn_id,
                        reject_approval_id,
                        {
                            "type": "approval.resolved",
                            "approval_id": reject_approval_id,
                            "status": "denied",
                        },
                    )
                    sessions.append_event(
                        sid,
                        reject_approval_turn_id,
                        reject_approval_turn_id,
                        {
                            "type": "turn.paused",
                            "task_id": task_id,
                            "status": "preempted",
                            "report_ref": task_id,
                        },
                    )
                    initial_steps = 0
                elif current_resume:
                    if waiting is None:
                        raise ValueError("No approval turn to resume")
                    current_tid = waiting["turn_id"]
                    with sessions.connect() as db:
                        db.execute(
                            "UPDATE agent_turns SET ended=NULL,finish_reason=NULL,wait_seconds=wait_seconds+?,wait_started=NULL WHERE turn_id=?",
                            (max(0, time.time() - (waiting["wait_started"] or time.time())), current_tid),
                        )
                        db.execute(
                            "UPDATE agent_sessions SET active_turn=?,stop_requested=0 WHERE session_id=?",
                            (current_tid, sid),
                        )
                        if task_id:
                            db.execute("UPDATE tasks SET status='running',updated=? WHERE id=?", (time.time(), task_id))
                    self.submissions.update(sid, current_request_id, "running", turn_id=current_tid, task_id=task_id)
                    initial_steps = waiting["steps"]
                else:
                    current_tid = sessions.start_turn(
                        sid,
                        engine.provider.provider,
                        engine.provider.model,
                        inbox_id=inbox_id,
                        external_event=external_event,
                        task_id=task_id,
                        task_profile=task_profile,
                        user_message=Message("user", current_instruction, images=current_images),
                        request_id=current_request_id,
                        set_active_task=bool(task_id and current_origin in {"user", "steer", "workflow", "receipt"}),
                    )
                    initial_steps = 0

                sessions.append_event(
                    sid,
                    current_tid,
                    current_tid,
                    {
                        "type": "turn.started",
                        "task_id": task_id,
                        "profile": caps,
                        "window": window,
                    },
                )
                if current_origin == "user":
                    title_task = asyncio.create_task(
                        self._title(sid, task_id, current_tid, current_instruction, settings)
                    )
                    self.background.add(title_task)
                    title_task.add_done_callback(self.background.discard)

                while True:
                    controller = SteerController(self.submissions, sessions, sid, task_id, current_tid)
                    self.active_runs[sid] = {
                        "task_id": task_id,
                        "turn_id": current_tid,
                        "controller": controller,
                    }
                    outcome = await engine.execute_turn(
                        self.service,
                        settings.active_study_id,
                        sid,
                        current_tid,
                        task_id=task_id,
                        on_event=self.publish,
                        resume=current_resume,
                        steer=controller,
                        initial_steps=initial_steps,
                    )
                    current_resume = False
                    initial_steps = 0

                    claimed = outcome.claimed_submission
                    if (
                        claimed is None
                        and not sessions.stopped(sid)
                        and outcome.finish_reason in IDLE_STEER_CONTINUABLE_REASONS
                    ):
                        claimed, _ = self.submissions.claim_next(
                            sid, task_id, expected_turn_id=current_tid
                        )

                    if (
                        claimed is not None
                        and not sessions.stopped(sid)
                        and outcome.finish_reason in IDLE_STEER_CONTINUABLE_REASONS | {"steered", "preempted"}
                    ):
                        next_req_id = claimed["request_id"]
                        try:
                            next_session = self.projects.session(sid)
                            if next_session["deleted"] or next_session["archived"]:
                                raise StopRequestedDuringHandoff("Session was archived or deleted before steer handoff")
                            settings, caps, window = session_settings(self.service.settings, next_session)
                            next_images, next_suffix = await asyncio.to_thread(
                                self.prepare_attachments,
                                sid,
                                claimed.get("attachment_ids") or (),
                                session=next_session,
                            )
                            next_instruction = (
                                (claimed.get("instruction") or "").strip()
                                or "请分析所附图片或文件的主要内容。"
                            ) + next_suffix
                            next_engine = build_engine(settings, "steer")
                            next_profile = {
                                "settings": settings.model_dump(mode="json"),
                                "capabilities": caps,
                                "window": window,
                                "origin": "steer",
                            }
                            self.live.pop(sid, None)
                            next_tid = sessions.handoff_turn(
                                sid,
                                old_turn_id=current_tid,
                                old_reason=outcome.finish_reason,
                                old_text=outcome.text,
                                old_steps=outcome.steps,
                                old_model=outcome.model,
                                old_elapsed=outcome.elapsed_seconds,
                                next_provider=next_engine.provider.provider,
                                next_model=next_engine.provider.model,
                                task_id=task_id,
                                task_profile=next_profile,
                                user_message=Message("user", next_instruction, images=next_images),
                                old_request_id=current_request_id,
                                new_request_id=next_req_id,
                            )
                        except (StopRequestedDuringHandoff, asyncio.CancelledError):
                            self.submissions.update(sid, next_req_id, "cancelled")
                            outcome.finish_reason = "cancelled"
                        except Exception as handoff_err:
                            # Keep the old turn's real result intact and fail only the un-delivered steer item.
                            self.submissions.update(
                                sid,
                                next_req_id,
                                "failed",
                                error=("接续新轮失败；原轮结果已保留：" + str(handoff_err))[:1000],
                            )
                            sessions.append_event(
                                sid,
                                current_tid,
                                next_req_id,
                                {
                                    "type": "submission.changed",
                                    "request_id": next_req_id,
                                    "task_id": task_id,
                                    "status": "failed",
                                },
                            )
                        else:
                            if outcome.finish_reason == "completed":
                                self._record_answer(sid, current_tid)
                            sessions.append_event(
                                sid,
                                current_tid,
                                current_tid,
                                {
                                    "type": "turn.completed"
                                    if outcome.finish_reason == "completed"
                                    else "turn.paused",
                                    "task_id": task_id,
                                    "status": outcome.finish_reason,
                                    "report_ref": task_id,
                                },
                            )
                            sessions.append_event(
                                sid,
                                next_tid,
                                next_tid,
                                {
                                    "type": "turn.started",
                                    "task_id": task_id,
                                    "profile": caps,
                                    "window": window,
                                    "origin": "steer",
                                },
                            )
                            current_tid = next_tid
                            current_request_id = next_req_id
                            current_origin = "steer"
                            engine = next_engine
                            continue

                    # Finalize the last turn in this worker run.
                    release_status = "cancelled" if sessions.stopped(sid) or outcome.finish_reason == "cancelled" else "expired_queued"
                    released = self.submissions.release_pending(
                        sid,
                        task_id,
                        status=release_status,
                        error=None if release_status == "cancelled" else f"原轮以 {outcome.finish_reason} 结束，未执行该排队纠偏",
                    )
                    for req_id in released:
                        sessions.append_event(
                            sid,
                            current_tid,
                            req_id,
                            {
                                "type": "submission.changed",
                                "request_id": req_id,
                                "task_id": task_id,
                                "status": release_status,
                            },
                        )
                    with sessions.connect() as db:
                        sessions.finish_turn(
                            current_tid,
                            outcome.finish_reason,
                            outcome.text,
                            outcome.steps,
                            outcome.model,
                            elapsed_seconds=outcome.elapsed_seconds,
                            db=db,
                        )
                        self.submissions.update(sid, current_request_id, outcome.finish_reason, db=db)
                    if outcome.finish_reason == "completed":
                        self._record_answer(sid, current_tid)
                    if task_id:
                        report(
                            self.service,
                            task_id,
                            status=sessions.stop_status(sid)
                            if outcome.finish_reason == "cancelled"
                            else outcome.finish_reason,
                        )
                    sessions.append_event(
                        sid,
                        current_tid,
                        current_tid,
                        {
                            "type": "turn.completed"
                            if outcome.finish_reason == "completed"
                            else "turn.paused",
                            "task_id": task_id,
                            "status": outcome.finish_reason,
                            "report_ref": task_id,
                        },
                    )
                    break
        except asyncio.CancelledError:
            self.submissions.update(sid, current_request_id, "cancelled")
            raise
        except Exception as exc:
            if isinstance(exc, SessionBusy) and inbox_id:
                return
            if current_tid is not None:
                try:
                    released = self.submissions.release_pending(
                        sid,
                        task_id,
                        status="expired_queued",
                        error="当前轮次异常终止，未执行该排队纠偏",
                    )
                    for req_id in released:
                        sessions.append_event(
                            sid,
                            current_tid,
                            req_id,
                            {
                                "type": "submission.changed",
                                "request_id": req_id,
                                "task_id": task_id,
                                "status": "expired_queued",
                            },
                        )
                    with sessions.connect() as db:
                        still_open = db.execute(
                            "SELECT model FROM agent_turns WHERE turn_id=? AND finish_reason IS NULL",
                            (current_tid,),
                        ).fetchone()
                        if still_open:
                            sessions.finish_turn(
                                current_tid,
                                "runtime_error",
                                str(exc)[:1000],
                                0,
                                still_open["model"],
                                db=db,
                            )
                        self.submissions.update(
                            sid, current_request_id, "failed", error=str(exc)[:1000], db=db
                        )
                except Exception:
                    self.submissions.update(sid, current_request_id, "failed", error=str(exc)[:1000])
            else:
                self.submissions.update(sid, current_request_id, "failed", error=str(exc)[:1000])
            if task_id and current_tid is None and current_origin == "user" and not current_resume:
                with sessions.connect() as db:
                    db.execute(
                        "UPDATE tasks SET status=?,updated=? WHERE id=?",
                        ("error", time.time(), task_id),
                    )
            from .errors import error_info

            sessions.append_event(
                sid,
                current_tid,
                task_id,
                {
                    "type": "error",
                    "task_id": task_id,
                    "diagnostic": error_info(exc, stage="local"),
                    "error": str(exc)[:1000],
                },
            )
        finally:
            self.active_runs.pop(sid, None)
            self.live.pop(sid, None)

    def _record_answer(self, sid, turn_id):
        from .agent.answer_quality import answer_artifact
        from .agent.context import Artifacts
        sessions = self.projects.sessions
        try:
            with sessions.connect() as db:
                rows = db.execute(
                    "SELECT message FROM agent_messages WHERE session_id=? AND turn_id=? ORDER BY seq DESC",
                    (sid, turn_id),
                ).fetchall()
            for row in rows:
                message = json.loads(row["message"])
                if message.get("role") == "assistant" and not message.get("tool_calls") and message.get("text"):
                    value = answer_artifact(message["text"], session_id=sid, turn_id=turn_id)
                    ref = Artifacts(sessions, sid, None).spill(value, threshold=0)
                    sessions.append_event(sid, turn_id, turn_id, {
                        "type": "answer.quality_checked", "answer_id": value["id"],
                        "source_sha256": value["source_sha256"], "artifact_ref": ref.get("reference"),
                        "finding_count": len(value["quality"]["findings"]), "mutated": False,
                    })
                    return
        except Exception:
            # Reporting diagnostics must not change an already committed task result.
            import logging
            logging.getLogger(__name__).exception("Answer diagnostic artifact could not be recorded")

    async def _title(self, sid, task_id, tid, instruction, settings):
        from .agent.roles import call_role
        from .project_models import SessionTitle

        session = self.projects.session(sid)
        if session["title_origin"] != "temporary":
            return
        with self.projects.sessions.connect() as db:
            first = db.execute(
                "SELECT id,goal FROM tasks WHERE session_id=? ORDER BY created LIMIT 1",
                (sid,),
            ).fetchone()
            if first:
                task_id, instruction = first["id"], first["goal"]
                first_turn = db.execute(
                    "SELECT turn_id FROM task_turns l JOIN agent_turns t USING(turn_id) WHERE l.task_id=? ORDER BY t.started LIMIT 1",
                    (task_id,),
                ).fetchone()
                if first_turn:
                    tid = first_turn[0]
            inserted = db.execute(
                "INSERT OR IGNORE INTO session_titles VALUES(?,?,'pending')",
                (sid, session["title_revision"]),
            ).rowcount
        if not inserted:
            return
        status = "failed"
        try:
            schema = SessionTitle.model_json_schema()
            text, _ = await call_role(
                settings,
                self.projects.sessions,
                sid,
                tid,
                "title",
                [
                    Message("system", load("session-title")),
                    Message("user", encode({"source_request": instruction[:600]})),
                ],
                schema=schema,
                max_tokens=96,
                input_limit=2048,
            )
            title = SessionTitle.model_validate_json(text).title.strip()
            if not title:
                raise ValueError("Empty title")
            with self.projects.sessions.connect() as db:
                changed = db.execute(
                    "UPDATE sessions SET title=?,title_origin='model',title_revision=title_revision+1 WHERE id=? AND title_revision=? AND title_origin='temporary'",
                    (title, sid, session["title_revision"]),
                ).rowcount
            status = "applied" if changed else "stale"
            report(self.service, task_id)
            self.projects.sessions.append_event(
                sid,
                tid,
                tid,
                {"type": "session.updated", "title_updated": bool(changed)},
            )
        except (ValueError, RuntimeError, TimeoutError):
            pass
        finally:
            with self.projects.sessions.connect() as db:
                db.execute(
                    "UPDATE session_titles SET status=? WHERE session_id=?",
                    (status, sid),
                )

    async def monitor(self):
        await session_monitor.monitor_loop(self)

    async def _monitor_cycle(self):
        await session_monitor.monitor_cycle(self)

    def _note_analysis_blocked(self, entry, visibility, status=None):
        session_monitor.note_analysis_blocked(self, entry, visibility, status=status)

    async def cancel(self, sid, *, wait_commands: bool = False, all_tasks: bool = False):
        self.projects.sessions.request_stop(sid)
        task_id = self.projects.session(sid)["active_task_id"]
        with self.projects.sessions.connect() as db:
            if all_tasks:
                task_ids = [
                    row[0]
                    for row in db.execute(
                        "SELECT id FROM tasks WHERE session_id=? AND status NOT IN ('completed','cancelled','failed')",
                        (sid,),
                    ).fetchall()
                ]
            elif task_id:
                row = db.execute(
                    "SELECT id FROM tasks WHERE id=? AND status NOT IN ('completed','cancelled','failed')",
                    (task_id,),
                ).fetchone()
                task_ids = [row[0]] if row else []
            else:
                task_ids = []
            for tid in task_ids:
                db.execute("UPDATE tasks SET status='cancelled',updated=? WHERE id=?", (time.time(), tid))
                db.execute("UPDATE session_inbox SET consumed=2 WHERE task_id=? AND consumed=0", (tid,))
            if all_tasks or not task_id:
                db.execute(
                    "UPDATE turn_submissions SET status='cancelled', updated=? "
                    "WHERE session_id=? AND status IN ('queued_steer','queued_interrupt','applying')",
                    (time.time(), sid),
                )
            else:
                db.execute(
                    "UPDATE turn_submissions SET status='cancelled', updated=? "
                    "WHERE session_id=? AND (task_id=? OR task_id IS NULL) AND status IN ('queued_steer','queued_interrupt','applying')",
                    (time.time(), sid, task_id),
                )
        active = self.active_runs.get(sid)
        if active and active.get("controller") is not None:
            active["controller"].clear_if_empty()
        if sid in self.running and not self.running[sid].done():
            self.running[sid].cancel()
            await asyncio.gather(self.running[sid], return_exceptions=True)
        try:
            with self.projects.sessions.turn_gate(sid):
                with self.projects.sessions.connect() as db:
                    # A just-queued coroutine can be cancelled before _run starts.
                    for tid in task_ids:
                        db.execute(
                            "UPDATE turn_submissions SET status='cancelled', updated=? "
                            "WHERE session_id=? AND task_id=? AND status IN ('accepted','running','queued_steer','queued_interrupt','applying')",
                            (time.time(), sid, tid),
                        )
                        db.execute(
                            "UPDATE agent_turns SET finish_reason='cancelled',wait_seconds=wait_seconds+MAX(0,?-COALESCE(wait_started,?)),wait_started=NULL WHERE session_id=? AND turn_id IN (SELECT turn_id FROM task_turns WHERE task_id=?) AND finish_reason IN ('waiting_approval','waiting_for_command','waiting_for_ssh','waiting_for_experiment')",
                            (time.time(), time.time(), sid, tid),
                        )
                    db.execute(
                        "UPDATE action_approvals SET status='cancelled' WHERE session_id=? AND status IN ('awaiting_user','awaiting_review','approved')",
                        (sid,),
                    )
                    db.execute(
                        "UPDATE agent_intents SET status='cancelled',result=? WHERE session_id=? AND status='waiting_approval'",
                        (encode({"ok": False, "error": "Approval cancelled by user"}), sid),
                    )
                self.projects.sessions.recover(sid, self.service)
        except SessionBusy:
            # An already dispatched synchronous mutation owns its late receipt.
            # Accept the stop without stealing its gate or replaying its work.
            pass
        status = self.projects.sessions.stop_status(sid)
        for tid in task_ids:
            report(self.service, tid, status=status)
            if wait_commands:
                await self._cancel_commands(sid, tid)
            else:
                cancel = asyncio.create_task(self._cancel_commands(sid, tid))
                self.background.add(cancel)
                cancel.add_done_callback(self.background.discard)
        if all_tasks:
            await self._cancel_session_workflows(sid)
        self.projects.sessions.append_event(
            sid, None, sid, {"type": "turn.stopping" if status == "stopping" else "turn.cancelled", "task_id": task_id, "status": status}
        )
        return {"status": status, "session_id": sid}

    async def _cancel_session_workflows(self, sid):
        """Cancel active DomainFlows workflows and standalone study runs when retiring a session."""
        from .domain_flows.service import DONE, DomainFlows

        flows = DomainFlows(self.service)
        workflows = [
            wf
            for wf in flows.records.list("workflow", filters={"session_id": sid})
            if wf.get("status") not in DONE
        ]
        for wf in workflows:
            try:
                await asyncio.to_thread(flows.control, wf["id"], "cancel")
            except (KeyError, ValueError, RuntimeError, OSError):
                continue
        with self.projects.sessions.connect() as db:
            active_runs = [
                row[0]
                for row in db.execute(
                    "SELECT j.run_id FROM jobs j JOIN session_studies ss ON ss.study_id=j.study_id "
                    "WHERE ss.owner_session_id=? AND j.status IN ('queued','running','cancelling','unknown')",
                    (sid,),
                ).fetchall()
            ]
        for run_id in active_runs:
            try:
                await asyncio.to_thread(self.service.cancel, run_id)
            except (KeyError, ValueError, RuntimeError, OSError):
                continue

    async def _cancel_commands(self, sid, task_id):
        await session_monitor.cancel_commands(self, sid, task_id)

    async def close(self):
        tasks = [t for t in [*self.running.values(), *self.background] if not t.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
