"""Owned async loop: provider completion facts, ordered tools, durable intents."""
import asyncio
import copy
from dataclasses import dataclass
import inspect
import time
import uuid

from ..errors import ModelRequestError, error_info

from .context import Artifacts, ContextBuilder
from .delivery import FINAL_RESPONSE_INSTRUCTION, TERMINAL_NOTICES
from .messages import Message, StreamEvent, TurnResult, Usage
from .provider import HTTPProvider, provider_events
from .provider_capabilities import profile
from .session import ContextLimit, encode


class TextOutputLimit(ValueError):
    """A metered response exhausted its output without requesting any tool."""


SKIPPED_BY_STEER_RESULT = {
    'ok': False,
    'skipped': True,
    'dispatched': False,
    'error': 'skipped_before_execution_due_to_user_steer',
}

INTERRUPTED_BY_STEER_RESULT = {
    'ok': False,
    'interrupted': True,
    'dispatched': True,
    'error': 'interrupted_during_execution_due_to_user_steer',
}


class SteerController:
    """Per-turn steering handle: memory flags stay fast, SQLite receipts arbitrate claim."""

    def __init__(self, submissions, sessions, session_id: str, task_id: str, turn_id: str):
        self.submissions = submissions
        self.sessions = sessions
        self.session_id = session_id
        self.task_id = task_id
        self.turn_id = turn_id
        existing = submissions.pending_for_task(session_id, task_id) if task_id else None
        self.pending = existing is not None
        self.preempt_event = asyncio.Event()
        if existing and existing.get("status") == "queued_interrupt":
            self.preempt_event.set()
        self.claimed: dict | None = None
        self.claimed_mode: str | None = None

    def notify_queued(self, *, interrupt: bool = False):
        self.pending = True
        if interrupt:
            self.preempt_event.set()

    def clear_if_empty(self):
        if self.claimed is not None:
            return
        existing = self.submissions.pending_for_task(self.session_id, self.task_id) if self.task_id else None
        self.pending = existing is not None
        if not existing or existing.get("status") != "queued_interrupt":
            self.preempt_event.clear()

    def finish_reason(self) -> str:
        return "preempted" if self.claimed_mode == "interrupt" else "steered"

    def has_pending(self) -> bool:
        """Non-claiming fast check used by early speculative reads to defer without locking out withdraw."""
        if self.claimed is not None:
            return True
        if not self.pending or not self.task_id:
            return False
        return not self.sessions.stopped(self.session_id)

    def try_claim(self) -> dict | None:
        """Main-loop-only atomic claim (queued_* -> applying)."""
        if self.claimed is not None:
            return self.claimed
        if not self.pending or not self.task_id or self.sessions.stopped(self.session_id):
            return None
        row, prev_status = self.submissions.claim_next(
            self.session_id, self.task_id, expected_turn_id=self.turn_id
        )
        if row is None:
            self.clear_if_empty()
            return None
        self.claimed = row
        self.claimed_mode = "interrupt" if prev_status == "queued_interrupt" else "steer"
        return row

    def try_claim_interrupt(self, group_id: str) -> tuple[dict | None, dict | None]:
        """Atomically claim a queued_interrupt and record stream.abandoned for group_id."""
        if self.claimed is not None:
            return (self.claimed, None) if self.claimed_mode == "interrupt" else (None, None)
        if not self.task_id or self.sessions.stopped(self.session_id):
            self.preempt_event.clear()
            return None, None
        row, event = self.submissions.claim_interrupt_and_abandon_group(
            self.session_id, self.task_id, self.turn_id, group_id
        )
        if row is None:
            self.clear_if_empty()
            return None, None
        self.claimed = row
        self.claimed_mode = "interrupt"
        self.pending = True
        return row, event

    def try_claim_interrupt_only(self) -> dict | None:
        """Atomically claim only a queued_interrupt (used to preempt slow network reads without stealing soft steers)."""
        if self.claimed is not None:
            if self.claimed_mode == "interrupt":
                return self.claimed
            self.preempt_event.clear()
            return None
        if not self.task_id or self.sessions.stopped(self.session_id):
            self.preempt_event.clear()
            return None
        row = self.submissions.claim_interrupt_only(
            self.session_id, self.task_id, expected_turn_id=self.turn_id
        )
        if row is None:
            self.clear_if_empty()
            return None
        self.claimed = row
        self.claimed_mode = "interrupt"
        self.pending = True
        return row


@dataclass
class TurnOutcome:
    turn_id: str
    finish_reason: str
    text: str
    provider: str
    model: str
    steps: int
    elapsed_seconds: float
    error: dict | None = None
    claimed_submission: dict | None = None
    claimed_mode: str | None = None


class AgentEngine:
    def __init__(self, settings, sessions, registry, provider):
        self.settings, self.sessions, self.registry, self.provider = settings, sessions, registry, provider

    async def execute_turn(
        self,
        service,
        study_id,
        sid,
        tid,
        *,
        task_id=None,
        on_text=None,
        on_event=None,
        resume=False,
        steer: SteerController | None = None,
        initial_steps=0,
    ) -> TurnOutcome:
        """Run one already-opened turn while the caller owns turn_gate(sid) and turn lifecycle commits."""
        active_started = time.monotonic()
        from ..action_policy import ActionPolicy
        self.policy = ActionPolicy(service, sid, self.settings.model_copy(update={"active_study_id": study_id}))
        self.turn_id = tid
        self.task_id = self.policy.task_id = task_id
        state = {'steps': initial_steps, 'text': '', 'model': self.provider.model}

        async def advance():
            if resume:
                reason = await self._resume_tools(study_id, sid, tid, on_event, steer=steer)
                if reason:
                    return reason
            return await self._loop(service, study_id, sid, tid, state, on_text, on_event, steer=steer)

        task = asyncio.create_task(advance())
        stop = asyncio.create_task(self.sessions.wait_for_stop(sid))
        reason = 'interrupted'
        try:
            await asyncio.wait({task, stop}, return_when=asyncio.FIRST_COMPLETED)
            reason = 'cancelled'
            if task.done():
                reason = await task
            else:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        except asyncio.CancelledError:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            reason = 'cancelled'
        finally:
            stop.cancel()
            await asyncio.gather(stop, return_exceptions=True)
            # Complete interrupted tool groups from durable facts, without replay.
            if reason != 'waiting_approval':
                self.policy.cancel_turn(tid)
                if reason not in {'steered', 'preempted'}:
                    self.sessions.recover(sid, service)
            elif steer is not None:
                released_ids = steer.submissions.fail_pending_for_approval(sid, self.task_id)
                for req_id in released_ids:
                    self.sessions.append_event(
                        sid,
                        tid,
                        req_id,
                        {
                            'type': 'submission.changed',
                            'request_id': req_id,
                            'task_id': self.task_id,
                            'status': 'failed',
                            'error': 'approval_required',
                        },
                    )
                steer.clear_if_empty()
            if not state['text'].strip() and reason not in {'steered', 'preempted'}:
                state['text'] = TERMINAL_NOTICES.get(reason, '')
        return TurnOutcome(
            turn_id=tid,
            finish_reason=reason,
            text=state['text'],
            provider=self.provider.provider,
            model=state['model'],
            steps=state['steps'],
            elapsed_seconds=time.monotonic() - active_started,
            error=state.get('error'),
            claimed_submission=steer.claimed if steer is not None else None,
            claimed_mode=steer.claimed_mode if steer is not None else None,
        )

    async def run(self, service, study_id, instruction, *, session_id=None, on_text=None, on_event=None, on_turn_start=None, resume=False, inbox_id=None, images=None):
        sid = session_id or f'research-{study_id}'
        self.sessions.ensure(sid, study_id)
        from ..projects import Projects
        projects = Projects(self.settings)
        with self.sessions.turn_gate(sid):
            self.sessions.guard_live_mutations(sid)
            self.sessions.recover(sid, service)
            with self.sessions.connect() as db:
                waiting = db.execute("SELECT * FROM agent_turns WHERE session_id=? AND finish_reason='waiting_approval' ORDER BY started DESC LIMIT 1", (sid,)).fetchone()
            if waiting and not resume:
                from .session import SessionBusy
                raise SessionBusy('Resolve or cancel the pending approval before sending another turn')
            if resume:
                if waiting is None:
                    raise ValueError('No approval turn to resume')
                tid = waiting['turn_id']
                with self.sessions.connect() as db:
                    db.execute('UPDATE agent_turns SET ended=NULL,finish_reason=NULL,wait_seconds=wait_seconds+?,wait_started=NULL WHERE turn_id=?', (max(0, time.time() - (waiting['wait_started'] or time.time())), tid))
                    db.execute('UPDATE agent_sessions SET active_turn=?,stop_requested=0 WHERE session_id=?', (tid, sid))
            else:
                tid = self.sessions.start_turn(sid, self.provider.provider, self.provider.model, inbox_id=inbox_id)
            if on_turn_start:
                on_turn_start(tid)
            owner = projects.session(sid)['active_task_id']
            with self.sessions.connect() as db:
                linked = db.execute('SELECT task_id FROM task_turns WHERE turn_id=?', (tid,)).fetchone()
            if linked:
                owner = linked[0]
            role = getattr(self.provider, 'request_role', 'main')
            if role == 'analysis' and study_id:
                with self.sessions.connect() as db:
                    row = db.execute('SELECT task_id FROM session_studies WHERE study_id=?', (study_id,)).fetchone()
                if row and row[0]:
                    owner = row[0]
            if owner:
                with self.sessions.connect() as db:
                    db.execute('INSERT OR IGNORE INTO task_turns VALUES(?,?,?)', (tid, owner, encode({'settings': self.settings.model_dump(mode='json'), 'origin': 'analysis' if role == 'analysis' else 'user', 'role': role})))
            if not resume:
                self.sessions.append(sid, tid, tid + '-user', Message('user', instruction, images=images or []))
            outcome = await self.execute_turn(
                service,
                study_id,
                sid,
                tid,
                task_id=owner,
                on_text=on_text,
                on_event=on_event,
                resume=resume,
                initial_steps=waiting['steps'] if resume else 0,
            )
            self.sessions.finish_turn(tid, outcome.finish_reason, outcome.text, outcome.steps, outcome.model, elapsed_seconds=outcome.elapsed_seconds)
            if owner:
                from ..task_reports import build
                build(service, owner, status=self.sessions.stop_status(sid) if outcome.finish_reason == 'cancelled' else outcome.finish_reason)
            return TurnResult(tid, outcome.finish_reason, outcome.text, outcome.provider, outcome.model, outcome.steps, self.sessions.budget(sid, self.settings, source=self._source()), outcome.error)

    async def _resume_tools(self, study_id, sid, tid, on_event, *, steer: SteerController | None = None):
        _, rows = self.sessions.view(sid)
        completed = {(r['group_id'], r['message'].tool_call_id) for r in rows if r['message'].role == 'tool'}
        specs = {**self.registry.snapshot(), **self.registry.provider_snapshot(self.sessions, sid)}
        artifacts = Artifacts(self.sessions, sid, study_id)
        boundary = None
        steered = False
        for row in rows:
            if row['turn_id'] != tid:
                continue
            for call in row['message'].tool_calls:
                if (row['group_id'], call.id) in completed:
                    continue
                with self.sessions.connect() as db:
                    intent = db.execute('SELECT * FROM agent_intents WHERE turn_id=? AND call_id=?', (tid, call.id)).fetchone()
                emit = self._emitter(sid, tid, row['group_id'], on_event)
                if intent is None:
                    result = {'ok': False, 'error': 'Tool call has no prepared intent; not dispatched on resume'}
                elif intent['result']:
                    import json
                    result = json.loads(intent['result'])
                elif intent['status'] in {'prepared', 'waiting_approval'}:
                    if steered or (steer is not None and steer.try_claim() is not None):
                        steered = True
                        self.policy.cancel_intent(intent['intent_id'])
                        result = dict(SKIPPED_BY_STEER_RESULT)
                        self.sessions.intent_status(intent['intent_id'], 'cancelled_before_dispatch', result)
                        emit(StreamEvent('tool_progress', index=intent['call_index'], call_id=call.id, name=call.name, data={'stage': 'cancelled', 'skipped': True, 'intent_id': intent['intent_id']}))
                    else:
                        import json
                        item = {'call': call, 'index': intent['call_index'], 'spec': specs[call.name], 'args': specs[call.name].prepare(json.loads(intent['arguments'])),
                                'intent': intent['intent_id'], 'error': None, 'task': None}
                        result = await self._execute(item, sid, study_id, artifacts, emit, asyncio.Semaphore(4), steer=steer)
                        if result.get('skipped') and result.get('dispatched') is False:
                            steered = True
                else:
                    result = {'ok': False, 'error': 'Outcome unknown; inspect the original job/receipt before retrying'}
                if result.get('approval_required'):
                    return 'waiting_approval'
                self.sessions.append(sid, tid, row['group_id'], Message('tool', encode(result), tool_call_id=call.id))
                if not steered:
                    if call.name in {'run_command', 'ssh_run'} and result.get('ok') and result.get('value', {}).get('status') in {'running', 'resource_wait'}:
                        boundary = 'waiting_for_command' if call.name == 'run_command' else 'waiting_for_ssh'
                    elif call.name == 'submit_experiment' and result.get('ok'):
                        boundary = 'waiting_for_experiment'
                    elif call.name == 'draft_study' and result.get('ok'):
                        boundary = 'needs_input'
        if steered:
            return steer.finish_reason() if steer is not None else 'steered'
        return boundary

    def _source(self):
        return self.provider.provider if self.provider.provider in {'simulated', 'external'} else 'api'

    def _emitter(self, sid, tid, group_id, on_event):
        loop = asyncio.get_running_loop()
        buffered, sequences = [], {}

        def notify(value):
            if on_event:
                try:
                    result = on_event(value)
                    if inspect.isawaitable(result):
                        task = asyncio.create_task(result)
                        task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)
                except Exception:
                    # A disconnected observer cannot invalidate a durable tool outcome.
                    pass

        def flush():
            if buffered:
                self.sessions.append_events(sid, tid, group_id, buffered)
                buffered.clear()

        def emit(event):
            try:
                same_loop = asyncio.get_running_loop() is loop
            except RuntimeError:
                same_loop = False
            if not same_loop:
                if not loop.is_closed():
                    loop.call_soon_threadsafe(emit, event)
                return
            value = event.as_dict() if hasattr(event, 'as_dict') else dict(event)
            if value['type'] in {'text_delta','tool_arguments_delta'}:
                block = group_id if value['type'] == 'text_delta' else f"{group_id}:tool:{value.get('index', 0)}"
                sequences[block] = sequences.get(block, 0) + 1
                value.update(block_id=block, seq=sequences[block],
                             stream_id='stream-'+uuid.uuid4().hex, created=time.time())
                buffered.append(value)
                value = {**value, 'ephemeral':True, 'session_id':sid,
                         'turn_id':tid, 'group_id':group_id}
            else:
                flush()
                value = self.sessions.append_event(sid, tid, group_id, value)
            notify(value)
            return value
        emit.flush = flush
        return emit

    @staticmethod
    def _effect(spec):
        return getattr(spec, 'effect', 'experiment' if spec.mutates_experiment else 'read' if spec.read_only else 'state')

    def _prepare(self, call, index, specs, sid, tid, group_id, emit):
        item = {'call': call, 'index': index, 'spec': None, 'args': None, 'intent': None, 'error': None, 'task': None}
        try:
            spec = specs[call.name]
            args = spec.prepare(call.arguments)
            intent = self.sessions.intent(sid, tid, group_id, call, args, call_index=index)
            item.update(spec=spec, args=args, intent=intent)
            emit(StreamEvent('tool_progress', index=index, call_id=call.id, name=call.name, data={'stage': 'prepared', 'effect': self._effect(spec), 'intent_id': intent}))
        except Exception as exc:
            item['error'] = {'ok': False, 'error': f'{type(exc).__name__}: {exc}', 'diagnostic': error_info(exc, tool=call.name)}
            emit(StreamEvent('tool_progress', index=index, call_id=call.id, name=call.name, data={'stage': 'validation_failed', **item['error']}))
        return item

    async def _execute(self, item, sid, study_id, artifacts, emit, read_slots, *, steer: SteerController | None = None, early: bool = False):
        call, spec, args, intent = (item[k] for k in ('call', 'spec', 'args', 'intent'))
        if item['error']:
            return item['error']
        pure_read = self._effect(spec) == 'read'

        def progress(stage, **data):
            emit(StreamEvent('tool_progress', index=item['index'], call_id=call.id, name=call.name, data={'stage': stage, 'effect': self._effect(spec), 'intent_id': intent, **data}))

        def skip_for_steer():
            self.policy.cancel_intent(intent)
            result = dict(SKIPPED_BY_STEER_RESULT)
            self.sessions.intent_status(intent, 'cancelled_before_dispatch', result)
            progress('cancelled', skipped=True)
            return result

        async def dispatch():
            if self.sessions.stopped(sid):
                result = {'ok': False, 'error': 'cancelled_before_dispatch'}
                self.sessions.intent_status(intent, 'cancelled', result)
                progress('cancelled')
                return result
            if steer is not None:
                if early:
                    if steer.has_pending():
                        return {'_deferred_by_steer': True}
                elif steer.try_claim() is not None:
                    return skip_for_steer()
            try:
                permit = item.pop('deferred_permit', None)
                if permit is None:
                    permit = await self.policy.authorize(item, self.turn_id)
            except (ValueError, PermissionError) as exc:
                result = {'ok': False, 'error': str(exc), 'diagnostic': error_info(exc, tool=call.name)}
                self.sessions.intent_status(intent, 'denied', result)
                progress('denied', reason=str(exc))
                return result
            # Check steering BEFORE handling ask/deny/allow so a steer arriving
            # during slow auto_review preempts stale approval/dispatch cleanly.
            if early and (permit['status'] == 'ask' or (steer is not None and steer.has_pending())):
                # The main dispatcher decides whether to present a speculative approval.
                item['deferred_permit'] = permit
                return {'_deferred_by_steer': True}
            if not early and steer is not None and steer.try_claim() is not None:
                return skip_for_steer()
            if permit['status'] == 'ask':
                self.sessions.intent_status(intent, 'waiting_approval')
                progress('waiting_approval', approval_id=permit['approval_id'], reason=permit['reason'])
                return {'ok': False, 'approval_required': permit['approval_id']}
            if permit['status'] == 'deny':
                result = {'ok': False, 'error': 'Permission denied: ' + permit['reason']}
                self.sessions.intent_status(intent, 'denied', result)
                progress('denied', **permit)
                return result
            if self.sessions.stopped(sid):
                self.policy.cancel_intent(intent)
                result = {'ok': False, 'error': 'cancelled_before_dispatch'}
                self.sessions.intent_status(intent, 'cancelled', result)
                progress('cancelled')
                return result
            self.sessions.intent_status(intent, 'dispatched')
            progress('dispatched')
            try:
                settled = {}
                def record_outcome(value, error):
                    self.policy.complete(intent,error is None)
                    if error is None:
                        saved = {'ok': True, 'value': artifacts.spill(value, run_id=args.get('run_id') or args.get('proposal', {}).get('run_id'))}
                        settled['result'] = saved
                        previous = self.sessions.intent_status(intent, 'completed', saved)
                        if previous == 'inflight_after_cancel':
                            self.sessions.append_external(sid, study_id, 'late-' + intent, {'kind': 'late_tool_outcome', 'call_id': call.id, 'result': saved})
                    else:
                        previous = self.sessions.intent_status(intent, 'failed', {'ok': False, 'error': f'{type(error).__name__}: {str(error)[:1000]}'})
                    if previous == 'inflight_after_cancel':
                        if self.task_id:
                            from ..task_reports import build
                            build(self.policy.service, self.task_id, status=self.sessions.stop_status(sid))
                        progress('completed' if error is None else 'failed', late=True, **({'error': str(error)[:1000]} if error else {}))
                value = await spec.execute(args, on_outcome=record_outcome if not pure_read else None)
                result = settled.get('result')
                if result is None:
                    result = {'ok': True, 'value': artifacts.spill(value, run_id=args.get('run_id') or args.get('proposal', {}).get('run_id'))}
                self.sessions.intent_status(intent, 'completed', result)
                self.policy.complete(intent,True)
                progress('completed')
                return result
            except asyncio.CancelledError:
                if pure_read and steer is not None and steer.claimed_mode == 'interrupt':
                    raise
                if pure_read or inspect.iscoroutinefunction(spec.handler):
                    self.sessions.intent_status(intent, 'unknown')
                    progress('outcome_unknown')
                else:
                    self.sessions.mark_inflight_cancel(intent)
                    progress('inflight_after_cancel')
                raise
            except Exception as exc:
                result = {'ok': False, 'error': f'{type(exc).__name__}: {str(exc)[:1000]}', 'diagnostic': error_info(exc, tool=call.name)}
                self.sessions.intent_status(intent, 'failed', result)
                self.policy.complete(intent,False)
                progress('failed', error=result['error'], diagnostic=result['diagnostic'])
                return result

        if pure_read:
            async with read_slots:
                return await dispatch()
        return await dispatch()

    async def _stream_step(self, provider, messages, catalog, output, specs, sid, tid, group_id, study_id, artifacts, state, on_text, emit, settle_reply, *, steer: SteerController | None = None, prepared: dict | None = None, stream_state: dict | None = None):
        """Run only the completed pure-read prefix while the provider is streaming."""
        prepared = {} if prepared is None else prepared
        stream_state = {'response_complete_received': False, 'abandoned_by_interrupt': False} if stream_state is None else stream_state
        reply, text_parts, early_cursor = None, [], 0
        self.sessions.stream_text(tid,'')
        text_buffer, last_text_at = [], 0.
        request_started=time.monotonic();first_text=None
        def flush_text():
            nonlocal text_buffer,last_text_at
            if not text_buffer:return
            state['text'] = ''.join(text_parts)
            emit(StreamEvent('text_delta',delta=''.join(text_buffer)))
            text_buffer.clear()
            last_text_at = time.monotonic()
        read_slots = asyncio.Semaphore(4)
        success = False
        if hasattr(provider, 'last_receipt'):
            provider.last_receipt = None
        events = provider_events(provider, messages, catalog, max_tokens=output)
        try:
            async for event in events:
                if event.type == 'error':
                    if event.data.get('diagnostic'):
                        raise ModelRequestError(event.data['diagnostic'])
                    raise ValueError(event.data.get('error', 'Provider stream failed'))
                if reply is not None:
                    raise ValueError('Provider emitted events after response_complete')
                if event.type == 'text_delta':
                    if first_text is None:
                        first_text=time.monotonic()
                        if hasattr(provider,'last_receipt') and provider.last_receipt is not None:
                            provider.last_receipt['ttft_ms']=round((first_text-request_started)*1000)
                    text_parts.append(event.delta)
                    text_buffer.append(event.delta)
                    if on_text:
                        on_text(''.join(text_parts))
                    if time.monotonic()-last_text_at>=.08:flush_text()
                    continue
                flush_text()
                emit(event)
                if event.type == 'tool_call_complete':
                    call, index = copy.deepcopy(event.tool_call), event.index
                    if call is None or not call.id or not call.name or not isinstance(index, int) or index < 0:
                        raise ValueError('Provider supplied an incomplete tool_call_complete event')
                    if index in prepared or any(i['call'].id == call.id for i in prepared.values()):
                        raise ValueError('Provider repeated a completed tool call index or ID')
                    prepared[index] = self._prepare(call, index, specs, sid, tid, group_id, emit)
                    while early_cursor in prepared:
                        item = prepared[early_cursor]
                        if item['spec'] is None or self._effect(item['spec']) != 'read' or not getattr(item['spec'], 'allow_early_read', True):
                            break
                        if steer is not None and steer.has_pending():
                            # Defer launching new early reads without claiming so withdraw/promote stays open.
                            break
                        item['task'] = asyncio.create_task(self._execute(item, sid, study_id, artifacts, emit, read_slots, steer=steer, early=True))
                        early_cursor += 1
                    # Give dispatched reads an opportunity even if the transport has
                    # several already-buffered deltas ready to deliver.
                    await asyncio.sleep(0)
                elif event.type == 'response_complete':
                    stream_state['response_complete_received'] = True
                    reply = copy.deepcopy(event.reply)
                    if reply is None:
                        raise ValueError('response_complete is missing its authoritative reply')
                    settle_reply(reply)
            if reply is None:
                raise ValueError('Model stream ended without response_complete')
            if reply.finish_reason == 'length' and not prepared and not reply.message.tool_calls:
                raise TextOutputLimit('模型在完成回答前达到单次输出上限。会话记录已保存，可继续当前任务。')
            if reply.finish_reason not in {'stop', 'tool_calls'}:
                raise ValueError(f'Model did not complete ({reply.finish_reason}); pending tools were not executed')
            calls = reply.message.tool_calls
            if len({c.id for c in calls}) != len(calls) or any(not c.id or not c.name for c in calls):
                raise ValueError('Model returned duplicate or missing tool call IDs')
            text = ''.join(text_parts)
            if text and text != reply.message.text:
                raise ValueError('Final response text differs from streamed text')
            for index, item in prepared.items():
                if index >= len(calls) or calls[index] != item['call']:
                    raise ValueError('Final response changed a provider-completed tool call')
            # A final response itself completes any calls not signalled separately.
            for index, call in enumerate(calls):
                if index not in prepared:
                    emit(StreamEvent('tool_call_complete', index=index, tool_call=call, data={'completion_source': 'response_complete'}))
                    prepared[index] = self._prepare(call, index, specs, sid, tid, group_id, emit)
            success = True
            return reply, [prepared[i] for i in range(len(calls))], read_slots
        finally:
            await events.aclose()
            flush_text()
            emit.flush()
            if not success and not stream_state.get('abandoned_by_interrupt'):
                tasks = [i['task'] for i in prepared.values() if i['task'] is not None]
                for task in tasks:
                    if not task.done():
                        task.cancel()
                if tasks:
                    await asyncio.gather(*tasks, return_exceptions=True)

    async def _loop(self, service, study_id, sid, tid, state, on_text, on_event, *, steer: SteerController | None = None):
        from .continuation import ContinuationContext
        context = ContextBuilder(self.sessions, self.settings)
        context.output_schema=getattr(self.provider,'output_schema',None)
        context.native_schema=getattr(self.provider,'native_schema',False)
        context.context_start_seq=getattr(self.provider,'context_start_seq',0)
        context.extra_system=getattr(self.provider,'extra_system','')
        context.task_id=self.task_id
        context.request_role=getattr(self.provider, 'request_role', 'main')
        context.provider_name=self.provider.provider
        context.protocol=getattr(self.provider, "api_format", None)
        continuation = ContinuationContext(self.sessions, self.settings, self.provider)
        artifacts = Artifacts(self.sessions, sid, study_id)
        finalizing = False
        provider = self.provider
        capabilities = profile(self.settings) if isinstance(provider, HTTPProvider) else None
        while True:
            if steer is not None and steer.try_claim() is not None:
                return steer.finish_reason()
            # Steps count progress; completion, durable waits and user stops own the boundary.
            step = state['steps']
            state['steps'] = step+1
            visible = self.registry.provider_snapshot(self.sessions, sid)
            # Keep direct/remembered calls compatible; disclosure never changes
            # the scoped execution bindings or their live permission checks.
            specs = {**self.registry.snapshot(), **visible}
            catalog = [spec.wire() for spec in visible.values()]
            if finalizing:
                # A delivery retry is text-only. Even a provider that ignores the
                # empty catalog cannot dispatch a previously disclosed tool.
                specs, catalog = {}, []
            group_id = tid + f'-step-{step}'
            emit = self._emitter(sid, tid, group_id, on_event)
            request_id, prepared, prepared_map, stage = None, [], {}, 'context'
            try:
                output_reserve = self.settings.model_output_tokens
                messages = await context.abuild(sid, service, study_id, catalog, provider=self.provider, turn_id=tid, output_reserve=output_reserve)
                response_schema=context.output_schema if context.native_schema else None
                messages = continuation.prepare(sid, messages, catalog, output_reserve, response_schema=response_schema)
                if continuation.reset_reason:
                    emit({'type': 'continuation_reset', 'reason': continuation.reset_reason})
                if steer is not None and steer.try_claim() is not None:
                    # Compaction (if any) already committed; avoid paying for a stale LLM call.
                    state['steps'] = step
                    return steer.finish_reason()
                from .token_meter import TokenMeter
                meter = TokenMeter(sessions=self.sessions, provider=self.provider.provider, model=self.provider.model, role=context.request_role, protocol=getattr(self.provider, "api_format", None))
                measured = meter.measure(messages, catalog, response_schema=response_schema)
                prompt_tokens = measured['total']
                from .window_policy import for_settings
                if not for_settings(self.settings, prompt_tokens)['fits']:
                    raise ContextLimit('Working context exceeds the configured window; narrow the request')
                # Reserve space when assembling history, then let the reply use the available window.
                room = self.settings.model_context_tokens - prompt_tokens - self.settings.context_tool_reserve
                output = provider.reply_limit(capabilities, room) if capabilities is not None else output_reserve
                request_id = self.sessions.reserve_request(sid, tid, prompt_tokens + (output or output_reserve), self.settings, role=getattr(self.provider,'request_role','main'))
                self.sessions.record_context(request_id, sid, measured)
                if hasattr(provider,'on_payload'):
                    from .wire import record_wire
                    provider.on_payload = lambda payload, rid=request_id: record_wire(self.sessions, sid, rid, payload, getattr(provider,'scope',{}), role=context.request_role)
                def settle_reply(reply):
                    nonlocal request_id
                    self.sessions.settle_request(request_id, reply.usage, self.settings.model_prices, actual_model=reply.actual_model,receipt=getattr(provider,'last_receipt',None))
                    self.sessions.record_context(request_id, sid, measured, meter.calibration(measured, reply.usage))
                    request_id = None
                    state['model'] = reply.actual_model or self.provider.model
                stage = 'provider'
                stream_state = {'response_complete_received': False, 'abandoned_by_interrupt': False}
                abandoned_event = None
                try:
                    if steer is None:
                        reply, prepared, read_slots = await self._stream_step(
                            provider, messages, catalog, output, specs, sid, tid, group_id,
                            study_id, artifacts, state, on_text, emit, settle_reply,
                            steer=None, prepared=prepared_map, stream_state=stream_state,
                        )
                    else:
                        stream_task = asyncio.create_task(
                            self._stream_step(
                                provider, messages, catalog, output, specs, sid, tid, group_id,
                                study_id, artifacts, state, on_text, emit, settle_reply,
                                steer=steer, prepared=prepared_map, stream_state=stream_state,
                            )
                        )
                        try:
                            while not stream_task.done():
                                wait_preempt = asyncio.create_task(steer.preempt_event.wait())
                                try:
                                    await asyncio.wait({stream_task, wait_preempt}, return_when=asyncio.FIRST_COMPLETED)
                                finally:
                                    if not wait_preempt.done():
                                        wait_preempt.cancel()
                                        await asyncio.gather(wait_preempt, return_exceptions=True)
                                if stream_task.done():
                                    break
                                if stream_state['response_complete_received']:
                                    # Authoritative response_complete already arrived; wait for normal validation & settlement.
                                    break
                                claimed, abandoned_event = steer.try_claim_interrupt(group_id)
                                if claimed is None:
                                    # Stale interrupt signal (withdrawn or demoted); continue streaming.
                                    continue
                                stream_state['abandoned_by_interrupt'] = True
                                stream_task.cancel()
                                await asyncio.gather(stream_task, return_exceptions=True)
                                break
                        except BaseException:
                            if not stream_task.done():
                                stream_task.cancel()
                                await asyncio.gather(stream_task, return_exceptions=True)
                            raise
                        if not stream_state['abandoned_by_interrupt']:
                            reply, prepared, read_slots = await stream_task
                except TextOutputLimit:
                    if finalizing or context.request_role not in {'main', 'workflow'} or context.output_schema:
                        raise
                    if steer is not None and steer.try_claim() is not None:
                        return steer.finish_reason()
                    finalizing = True
                    context.extra_system += ('\nThe previous response reached its output limit. Answer the current question '
                                             'directly and concisely from the available evidence. Return text only.')
                    if getattr(provider, 'native_schema', False) and provider.provider.startswith('deepseek'):
                        provider = copy.copy(provider)
                        provider.reasoning_effort = 'none'
                        provider.scope = {**provider.scope, 'reasoning_effort': 'none'}
                        continuation = ContinuationContext(self.sessions, self.settings, provider)
                    emit({'type': 'answer.finalizing', 'reason': 'output_limit'})
                    continue
                if stream_state['abandoned_by_interrupt']:
                    stage = 'local'
                    if request_id is not None:
                        from .usage import usage_from
                        raw_partial = getattr(provider, 'last_partial_usage', None)
                        partial_usage = (
                            usage_from(raw_partial, getattr(provider, 'api_format', 'chat-completions'))
                            if raw_partial
                            else Usage()
                        )
                        self.sessions.settle_request(
                            request_id,
                            partial_usage,
                            self.settings.model_prices,
                            actual_model=state.get('model') or provider.model,
                            receipt=getattr(provider, 'last_receipt', None),
                            abort_reason='user_interrupt',
                        )
                        request_id = None
                    # Settle already-dispatched early reads cleanly and cancel unstarted prepared intents.
                    for idx in sorted(prepared_map):
                        item = prepared_map[idx]
                        if item['task'] is not None:
                            outcome = await item['task']
                            if outcome.get('_deferred_by_steer') and item['intent']:
                                self.policy.cancel_intent(item['intent'])
                                skipped = dict(SKIPPED_BY_STEER_RESULT)
                                self.sessions.intent_status(item['intent'], 'cancelled_before_dispatch', skipped)
                                emit(StreamEvent('tool_progress', index=item['index'], call_id=item['call'].id, name=item['call'].name,
                                                 data={'stage': 'cancelled', 'skipped': True, 'effect': self._effect(item['spec']) if item['spec'] else 'read', 'intent_id': item['intent']}))
                        elif item['intent']:
                            self.policy.cancel_intent(item['intent'])
                            skipped = dict(SKIPPED_BY_STEER_RESULT)
                            self.sessions.intent_status(item['intent'], 'cancelled_before_dispatch', skipped)
                            emit(StreamEvent('tool_progress', index=item['index'], call_id=item['call'].id, name=item['call'].name,
                                             data={'stage': 'cancelled', 'skipped': True, 'effect': self._effect(item['spec']) if item['spec'] else 'state', 'intent_id': item['intent']}))
                    prepared_map.clear()
                    prepared = []
                    # Abandoned visible fragments remain in durable text_delta/stream.abandoned events only.
                    state['text'] = ''
                    emit.flush()
                    if abandoned_event is not None:
                        self.sessions.notify_event_waiters(sid)
                        if on_event:
                            try:
                                res = on_event(abandoned_event)
                                if inspect.isawaitable(res):
                                    t = asyncio.create_task(res)
                                    t.add_done_callback(lambda fut: fut.exception() if not fut.cancelled() else None)
                            except Exception:
                                pass
                    return 'preempted'
                if finalizing and reply.message.tool_calls:
                    raise ValueError('结果说明请求返回了工具调用，未再次执行工具；原执行记录已保留。')
                stage = 'local'
                self.sessions.append(sid, tid, group_id, reply.message,
                                     continuation=continuation.checkpoint(messages, reply.message))
                calls = reply.message.tool_calls
                # Clear intermediate prose once tool calls commit so a steered exit never duplicates it as a final answer.
                state['text'] = '' if calls else reply.message.text
                if not calls:
                    if reply.message.text.strip():
                        return 'completed'
                    if finalizing or context.request_role not in {'main', 'workflow'} or context.output_schema:
                        raise ValueError('模型未生成结果说明；已完成的执行记录已保留，请继续请求总结。')
                    if steer is not None and steer.try_claim() is not None:
                        return steer.finish_reason()
                    finalizing = True
                    context.extra_system += '\n' + FINAL_RESPONSE_INSTRUCTION
                    emit({'type': 'answer.finalizing'})
                    continue
                # A state/experiment write is a barrier. Results retain response order
                # and each call records its actual execution or skipped outcome.
                results, index, steered = [], 0, False

                async def settle_remaining(start_idx):
                    for item in prepared[start_idx:]:
                        if item['task'] is not None:
                            outcome = await item['task']
                            if not outcome.get('_deferred_by_steer'):
                                results.append(outcome)
                                continue
                        if item['error']:
                            results.append(item['error'])
                            continue
                        if item['intent']:
                            self.policy.cancel_intent(item['intent'])
                            skipped = dict(SKIPPED_BY_STEER_RESULT)
                            self.sessions.intent_status(item['intent'], 'cancelled_before_dispatch', skipped)
                            emit(StreamEvent('tool_progress', index=item['index'], call_id=item['call'].id, name=item['call'].name,
                                             data={'stage': 'cancelled', 'skipped': True, 'effect': self._effect(item['spec']) if item['spec'] else 'state', 'intent_id': item['intent']}))
                            results.append(skipped)
                        else:
                            results.append(dict(SKIPPED_BY_STEER_RESULT))

                while index < len(prepared):
                    if steer is not None and steer.try_claim() is not None:
                        steered = True
                        await settle_remaining(index)
                        break
                    item = prepared[index]
                    if item['spec'] is not None and self._effect(item['spec']) == 'read':
                        end = index + 1
                        while end < len(prepared) and prepared[end]['spec'] is not None and self._effect(prepared[end]['spec']) == 'read' and end - index < 4:
                            end += 1
                        batch = prepared[index:end]
                        tasks = []
                        for read in batch:
                            if read['task'] is None:
                                read['task'] = asyncio.create_task(self._execute(read, sid, study_id, artifacts, emit, read_slots, steer=steer))
                            tasks.append(read['task'])
                        interruptible_batch = steer is not None and any(
                            not getattr(read['spec'], 'allow_early_read', True) for read in batch
                        )
                        if interruptible_batch:
                            pending_tasks = {t for t in tasks if not t.done()}
                            interrupted_batch = False
                            while pending_tasks:
                                wait_preempt = asyncio.create_task(steer.preempt_event.wait())
                                try:
                                    done, _ = await asyncio.wait(
                                        {*pending_tasks, wait_preempt},
                                        return_when=asyncio.FIRST_COMPLETED,
                                    )
                                finally:
                                    if not wait_preempt.done():
                                        wait_preempt.cancel()
                                        await asyncio.gather(wait_preempt, return_exceptions=True)
                                pending_tasks -= done
                                if not pending_tasks:
                                    break
                                if wait_preempt in done and steer.try_claim_interrupt_only() is not None:
                                    for t in list(pending_tasks):
                                        if not t.done():
                                            t.cancel()
                                    await asyncio.gather(*pending_tasks, return_exceptions=True)
                                    interrupted_batch = True
                                    break
                            if interrupted_batch:
                                steered = True
                                for read in batch:
                                    t = read['task']
                                    was_cancelled = t.cancelled()
                                    exc = None if was_cancelled else t.exception()
                                    if was_cancelled or isinstance(exc, asyncio.CancelledError):
                                        interrupted = dict(INTERRUPTED_BY_STEER_RESULT)
                                        if read['intent']:
                                            self.policy.cancel_intent(read['intent'])
                                            self.sessions.intent_status(read['intent'], 'cancelled', interrupted)
                                            emit(StreamEvent('tool_progress', index=read['index'], call_id=read['call'].id, name=read['call'].name,
                                                             data={'stage': 'cancelled', 'interrupted': True, 'effect': 'read', 'intent_id': read['intent']}))
                                        results.append(interrupted)
                                    elif exc is not None:
                                        raise exc
                                    else:
                                        outcome = t.result()
                                        if outcome.get('_deferred_by_steer'):
                                            skipped = dict(SKIPPED_BY_STEER_RESULT)
                                            if read['intent']:
                                                self.policy.cancel_intent(read['intent'])
                                                self.sessions.intent_status(read['intent'], 'cancelled_before_dispatch', skipped)
                                                emit(StreamEvent('tool_progress', index=read['index'], call_id=read['call'].id, name=read['call'].name,
                                                                 data={'stage': 'cancelled', 'skipped': True, 'effect': 'read', 'intent_id': read['intent']}))
                                            results.append(skipped)
                                        else:
                                            results.append(outcome)
                                await settle_remaining(end)
                                break
                            batch_outcomes = [t.result() for t in tasks]
                        else:
                            batch_outcomes = await asyncio.gather(*tasks)
                        deferred_indices = [i for i, outcome in enumerate(batch_outcomes) if outcome.get('_deferred_by_steer')]
                        if deferred_indices:
                            # Resolve deferred reads in the committed tool group.
                            if steer is not None and steer.try_claim() is not None:
                                steered = True
                                for i, read in enumerate(batch):
                                    if i not in deferred_indices:
                                        results.append(batch_outcomes[i])
                                    elif read['intent']:
                                        self.policy.cancel_intent(read['intent'])
                                        skipped = dict(SKIPPED_BY_STEER_RESULT)
                                        self.sessions.intent_status(read['intent'], 'cancelled_before_dispatch', skipped)
                                        emit(StreamEvent('tool_progress', index=read['index'], call_id=read['call'].id, name=read['call'].name,
                                                         data={'stage': 'cancelled', 'skipped': True, 'effect': 'read', 'intent_id': read['intent']}))
                                        results.append(skipped)
                                    else:
                                        results.append(dict(SKIPPED_BY_STEER_RESULT))
                                await settle_remaining(end)
                                break
                            retry_tasks = [
                                asyncio.create_task(self._execute(batch[i], sid, study_id, artifacts, emit, read_slots, steer=steer))
                                for i in deferred_indices
                            ]
                            retried = dict(zip(deferred_indices, await asyncio.gather(*retry_tasks)))
                            batch_outcomes = [retried.get(i, batch_outcomes[i]) for i in range(len(batch))]
                        results.extend(batch_outcomes)
                        index = end
                        if any(r.get('skipped') and r.get('dispatched') is False for r in batch_outcomes):
                            steered = True
                            await settle_remaining(index)
                            break
                    else:
                        outcome = await self._execute(item, sid, study_id, artifacts, emit, read_slots, steer=steer)
                        results.append(outcome)
                        index += 1
                        if outcome.get('skipped') and outcome.get('dispatched') is False:
                            steered = True
                            await settle_remaining(index)
                            break
                    if any(r.get('approval_required') for r in results):
                        break
                for call, result in zip(calls, results):
                    if result.get('approval_required'):
                        continue
                    self.sessions.append(sid, tid, group_id, Message('tool', encode(result), tool_call_id=call.id))
                if any(r.get('approval_required') for r in results):
                    state['text'] = '等待权限审批'
                    return 'waiting_approval'
                if steered:
                    return steer.finish_reason() if steer is not None else 'steered'
                if any(c.name == 'request_clarification' and r.get('ok') for c, r in zip(calls, results)):
                    state['text'] = 'Researcher clarification is required before continuing.'
                    return 'needs_input'
                if any(c.name=='draft_study' and r.get('ok') for c,r in zip(calls,results)):
                    state['text']='研究草案已保存，等待批准数据、评价协议与预算。'
                    return 'needs_input'
                if any(c.name=='propose_scientific_workflow' and r.get('ok') for c,r in zip(calls,results)):
                    state['text']='工作流草稿已保存，请在工作流面板检查并确认。'
                    return 'waiting_for_configuration'
                pending_ssh = any(c.name in {'ssh_run','run_command'} and r.get('ok') and r.get('value', {}).get('status') in {'running','resource_wait'}
                                  for c, r in zip(calls, results))
                if pending_ssh:
                    waiting = any(r.get('value', {}).get('status') == 'resource_wait' for r in results)
                    if waiting:
                        state['text'] = 'GPU 资源忙碌，原任务排队等待；可查询状态或取消。'
                    elif any(c.name == 'run_command' for c in calls):
                        state['text'] = '命令正在执行，可通过 command_status 查询。'
                    else:
                        state['text'] = 'SSH command is running; its durable job_id and output remain available through ssh_status.'
                    if self._source() == 'api':
                        state['text'] += ' The worker will return its receipt and continue this session.'
                    return 'waiting_for_command' if any(c.name=='run_command' for c in calls) else 'waiting_for_ssh'
                if any(c.name == 'submit_experiment' and r.get('ok') for c, r in zip(calls, results)):
                    state['text'] = 'Experiment submitted; persistent monitor will return its outcome to this session.'
                    return 'waiting_for_experiment'
            except ContextLimit as exc:
                state['text'] = str(exc)
                return 'context_limit'
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                state['error'] = error_info(exc, provider=self.provider.provider, model=self.provider.model,
                                            url=getattr(self.provider, 'url', ''), secret=getattr(self.provider, 'key', ''),
                                            stage=stage)
                state['text'] = state['error']['message'] + ': ' + state['error']['detail']
                emit(StreamEvent('error', data={'error': state['text'], 'diagnostic': state['error']}))
                return 'runtime_error' if state['error']['type'] == 'RUNTIME_ERROR' else 'model_error'
            finally:
                items = prepared or list(prepared_map.values())
                tasks = [i['task'] for i in items if i['task'] is not None]
                for task in tasks:
                    if not task.done():
                        task.cancel()
                if tasks:
                    await asyncio.gather(*tasks, return_exceptions=True)
                if request_id:
                    self.sessions.settle_request(request_id, Usage(), {})
