from .projects import resolve_session
"""Durable result-analysis requests. Model work runs outside the numerical supervisor.

External mode exposes the same evidence packet to a researcher/agent when no API is
configured. Its decisions are recorded as external, with no invented API usage.
"""
import json
import subprocess
import sys
import time
import uuid
from pathlib import Path

import psutil

from .config import Settings, write_json
from .experiments.service import ExperimentService
from .research_contracts import ResearchDecision, decision_schema
from .runtime import python_command, detached_process

_children = {}


ANALYSIS_INSTRUCTION = """Review the current research evidence and relevant memories using read-only tools.
Return only a ResearchDecision JSON: action experiment, stop, or clarify; rationale,
hypothesis, evidence references, optional proposal/questions, updated understanding,
with evidence-linked notes. Distinguish observation from
interpretation. Compare baseline, best, failures and current experiment. A completed
job is not proof of convergence. Propose only within the current approved policy;
ask for clarification/new authorization otherwise. Do not submit jobs yourself.
An experiment requires a discriminating hypothesis and evidence. Stop when the
question is answered or available evidence/budget does not justify another run.
Memory candidates are conditional observations, never automatic reviewed facts.
For a v1 explore contract, provide 2-4 alternatives with competing hypothesis predictions,
D/R/U/C/N ratings and reasons, risks, estimated costs, explicit changed/controlled
factors and parent runs. The runtime ranks candidates under the approved weights.
Initial experiments use pilot fidelity. Full requires a valid pilot parent;
heldout requires a valid full parent. These are evidence gates, not time budgets.
Output one JSON object without prose or Markdown. Omit optional/default fields.
Keep rationale to two sentences. Use at most two concise notes per understanding
category; do not restate configuration, source documents or logs in the decision.
Keep reasons and predictions brief; use exact approved parameter names and supplied
source IDs. Before any run exists, cite the supplied memory, not invented run/history IDs.
Approved parameter projections suffice; read full schemas only to resolve a specific ambiguity.
"""


class AnalysisQueue:
    def __init__(self, service):
        self.service, self.store, self.settings = service, service.store, service.settings
        self.settings.refresh_api()

    def get(self, analysis_id):
        with self.store.connect() as db:
            row = db.execute('SELECT * FROM research_analyses WHERE analysis_id=?', (analysis_id,)).fetchone()
        if not row:
            raise KeyError(analysis_id)
        value = dict(row)
        for key in ('packet', 'decision'):
            value[key] = json.loads(value[key]) if value[key] else None
        return value

    def list(self, study_id):
        with self.store.connect() as db:
            ids = [r[0] for r in db.execute('SELECT analysis_id FROM research_analyses WHERE study_id=? ORDER BY created', (study_id,))]
        return [self.get(aid) for aid in ids]

    def update(self, analysis_id, **values):
        allowed = {'status', 'packet', 'decision', 'source', 'error', 'pid', 'process_started', 'turn_id'}
        if values.keys() - allowed:
            raise ValueError('Unknown analysis field')
        for key in ('packet', 'decision'):
            if key in values and values[key] is not None:
                values[key] = json.dumps(values[key], ensure_ascii=False, allow_nan=False)
        values['updated'] = time.time()
        with self.store.connect() as db:
            db.execute('UPDATE research_analyses SET '+','.join(k+'=?' for k in values)+' WHERE analysis_id=?', (*values.values(), analysis_id))

    def request(self, study_id, trigger):
        spec = self.store.spec(study_id)
        aid = 'analysis-' + uuid.uuid4().hex
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            existing = db.execute('SELECT analysis_id FROM research_analyses WHERE study_id=? AND trigger=?', (study_id, trigger)).fetchone()
            if existing:
                return self.get(existing[0])
            status = 'pending'
            now = time.time()
            db.execute('INSERT INTO research_analyses(analysis_id,study_id,trigger,mode,status,created,updated) VALUES(?,?,?,?,?,?,?)', (aid, study_id, trigger, spec.analysis_mode, status, now, now))
        if status == 'pending':
            self.prepare(aid)
        return self.get(aid)

    def prepare(self, analysis_id):
        from .context import SYSTEM_RULES, build_context
        from .agent.registry import research_registry
        from .agent.session import SessionStore
        item = self.get(analysis_id)
        sid = resolve_session(self.settings,item['study_id'])
        sessions = SessionStore(self.settings.workspace)
        sessions.ensure(sid, item['study_id'])
        packet = {'analysis_id': analysis_id, 'study_id': item['study_id'], 'trigger': item['trigger'],
                  'mode': item['mode'], 'instruction': ANALYSIS_INSTRUCTION,
                  'system_rules': SYSTEM_RULES, 'facts': json.loads(build_context(self.service, item['study_id'])),
                  'decision_schema': decision_schema(exploration=self.store.spec(item['study_id']).research_intent=='explore'),
                  'tools': [s.wire() for s in research_registry(self.service, item['study_id'], sessions, sid).snapshot().values() if s.read_only],
                  'model_usage': sessions.budget(sid, self.settings),
                  'evidence_boundary': 'external agent decisions are not API calls; numerical execution is recorded per run'}
        folder = self.settings.workspace / 'analyses' / analysis_id
        write_json(folder / 'request.json', packet)
        self.update(analysis_id, packet=packet, status='waiting_external' if item['mode'] == 'external' else 'pending', error=None)
        sessions.append_external(sid, item['study_id'], analysis_id+'-request',
            {'kind': 'analysis_requested', 'analysis_id': analysis_id, 'trigger': item['trigger'],
             'mode': item['mode'], 'request_path': str(folder / 'request.json')})
        return packet

    def receive(self, analysis_id, decision, *, source='external-agent'):
        item = self.get(analysis_id)
        from .research_scheduler import prepare_decision
        candidate = ResearchDecision.model_validate(decision)
        from .evidence import EvidenceResolver
        EvidenceResolver(self.service,item['study_id']).require(candidate.references())
        # A retry compares the already normalized decision; it does not rerank against a later budget.
        if item['decision'] is not None and candidate.model_dump(mode='json') == item['decision']:
            return item
        value = prepare_decision(self.service, item['study_id'], candidate).model_dump(mode='json')
        if item['decision'] is not None:
            if item['decision'] != value:
                raise ValueError('This analysis already has a different decision; create a new analysis to revise it')
            if item['status'] not in {'applied', 'needs_input', 'cancelled', 'budget_exhausted'}:
                self.update(analysis_id, status='decision_ready')
            return self.get(analysis_id)
        if item['status'] in {'cancelled', 'budget_exhausted'}:
            raise ValueError('Analysis is cancelled or its budget is exhausted')
        from .agent.session import SessionStore
        with SessionStore(self.settings.workspace).turn_gate(resolve_session(self.settings,item['study_id'])):
            self.update(analysis_id, decision=value, source=source, status='decision_ready', error=None)
            write_json(self.settings.workspace / 'analyses' / analysis_id / 'decision.json',
                       {'source': source, 'decision': value, 'api_usage': 'see session ledger' if source == 'model-api' else 'not applicable'})
        return self.get(analysis_id)

    def dispatch(self):
        """A short supervisor tick: no model requests or numerical waits here."""
        from .domain_flows.research import ResearchController
        for pid, child in list(_children.items()):
            if child.poll() is not None:
                del _children[pid]
        with self.store.connect() as db:
            ids = [r[0] for r in db.execute("SELECT analysis_id FROM research_analyses WHERE status IN ('pending','running','cancel_requested','decision_ready','finalizing','failed') ORDER BY created")]
        for aid in ids:
            item = self.get(aid)
            state, spec = self.store.state(item['study_id']), self.store.spec(item['study_id'])
            if item['decision'] and any(d.get('decision_id') == aid for d in state.decisions):
                ResearchController(self.service).apply_decision(aid)
                continue
            if item['status'] == 'failed':
                continue
            if state.paused or state.plan_stale or not state.goal_authorized or not spec.policy.enabled:
                continue
            if item['status'] == 'decision_ready':
                ResearchController(self.service).apply_decision(aid)
                continue
            if item['status'] in {'running', 'cancel_requested'}:
                try:
                    process = psutil.Process(item['pid'])
                    alive = process.create_time() == item['process_started'] and process.status() != psutil.STATUS_ZOMBIE
                except (psutil.NoSuchProcess, psutil.AccessDenied, TypeError):
                    alive = False
                if not alive and time.time()-item['updated'] > 5:
                    # A killed model request may have incurred usage. It is not replayed silently.
                    self.update(aid, status='interrupted', error='Analysis process ended; resume explicitly using saved evidence and request budget.')
                continue
            if item['mode'] == 'external':
                self.prepare(aid)
                continue
            if not self.settings.api_enabled:
                self.update(aid, status='blocked', error='API is disabled; use an explicitly external decision or enable the configured API.')
                continue
            from .agent.session import SessionStore, SessionBusy
            with SessionStore(self.settings.workspace).connect() as db:
                if db.execute("SELECT 1 FROM agent_turns WHERE session_id=? AND finish_reason='waiting_approval'",(resolve_session(self.settings,item['study_id']),)).fetchone():continue
            try:
                with SessionStore(self.settings.workspace).turn_gate(resolve_session(self.settings,item['study_id'])):
                    log_path = self.settings.workspace / 'analyses' / aid / 'analysis.log'
                    with log_path.open('ab') as log:
                        child = subprocess.Popen(python_command('cira.analysis', self.settings.config_path, aid),
                            stdin=subprocess.DEVNULL, stdout=log, stderr=log, **detached_process())
                    _children[child.pid] = child
                    self.update(aid, status='running', pid=child.pid, process_started=psutil.Process(child.pid).create_time())
            except SessionBusy:
                continue

    def resume(self, analysis_id):
        item = self.get(analysis_id)
        if item['status'] not in {'interrupted', 'cancelled', 'blocked', 'failed', 'model_error', 'runtime_error', 'deadline', 'tool_error', 'budget_exhausted', 'step_limit', 'context_limit'}:
            raise ValueError('Only interrupted, cancelled, blocked or failed analysis can be resumed')
        if item['decision']:
            self.update(analysis_id, status='decision_ready', error=None)
            return self.get(analysis_id)
        return self.prepare(analysis_id)

    def cancel(self, analysis_id):
        from .agent.session import SessionStore
        item = self.get(analysis_id)
        if item['status'] in {'applied', 'finalizing', 'needs_input'}:
            return item
        if item['status'] == 'running':
            self.update(analysis_id, status='cancel_requested')
            sessions = SessionStore(self.settings.workspace)
            with sessions.connect() as db:
                row = db.execute('SELECT active_turn FROM agent_sessions WHERE session_id=?', (resolve_session(self.settings,item['study_id']),)).fetchone()
            if row and item['turn_id'] == row[0]:
                sessions.request_stop(resolve_session(self.settings,item['study_id']))
        else:
            self.update(analysis_id, status='cancelled')
        return self.get(analysis_id)

    def run(self, analysis_id, *, host=None):
        from .host import OwnedHost
        item = self.get(analysis_id)
        if item['status'] in {'cancelled', 'cancel_requested'}:
            self.update(analysis_id, status='cancelled')
            return self.get(analysis_id)
        if item['mode'] == 'external' and host is None:
            return self.prepare(analysis_id)
        state = self.store.state(item['study_id'])
        if state.paused or not state.goal_authorized:
            return item
        packet = self.prepare(analysis_id)
        self.update(analysis_id, status='running', pid=psutil.Process().pid, process_started=psutil.Process().create_time())
        host = host or OwnedHost(self.settings, read_only=True)
        try:
            schema = packet['decision_schema']
            def started(turn_id):
                from .agent.session import SessionStore
                self.update(analysis_id, turn_id=turn_id)
                if self.get(analysis_id)['status'] == 'cancel_requested':
                    SessionStore(self.settings.workspace).request_stop(resolve_session(self.settings,item['study_id']))
            instruction = 'Analyze the current facts for '+analysis_id+'. Use supplied evidence before requesting more. Return the concise decision JSON.'
            if self.store.spec(item['study_id']).research_intent=='explore':
                instruction += ' For an experiment return exactly two concise alternatives. Keep each rating reason/prediction under 12 words and omit default fields. A mandatory baseline may compete with one lower-priority contrast.'
            ready_refs=[j['reference'] for j in packet['facts']['selected_experiments']]
            ready_refs += [c['reference'] for c in packet['facts']['experience']]
            instruction += '\nReady evidence references: '+json.dumps(ready_refs)+'. Case, algorithm and protocol IDs are metadata, not evidence record IDs.'
            draft=None
            rules=ANALYSIS_INSTRUCTION
            from .agent.session import SessionStore
            with SessionStore(self.settings.workspace).connect() as db:
                context_start=db.execute('SELECT seq FROM agent_messages WHERE external_id=?',(analysis_id+'-request',)).fetchone()[0]
            for attempt in range(self.settings.decision_max_repairs+1):
                text = host.turn(self.service, item['study_id'], instruction, on_turn_start=started, read_tools_only=True, request_role='analysis',output_schema=schema,extra_system='\n'+rules,context_start_seq=context_start)
                self.update(analysis_id, turn_id=host.last_result.turn_id)
                if host.last_result.finish_reason != 'completed':
                    self.update(analysis_id, status=host.last_result.finish_reason, error=text)
                    return self.get(analysis_id)
                try:
                    scope='json'
                    candidate=json.loads(text)
                    if draft is not None:
                        if set(candidate)!={'evidence'}:raise ValueError('Return only the corrected evidence field')
                        candidate={**draft,**candidate}
                    from .evidence import EvidenceResolver
                    scope='schema'
                    typed=ResearchDecision.model_validate(candidate)
                    scope='evidence'
                    EvidenceResolver(self.service,item['study_id']).require(typed.evidence)
                    scope='schema'
                    EvidenceResolver(self.service,item['study_id']).require(typed.references())
                    scope='admission'
                    if typed.action=='experiment' and self.store.spec(item['study_id']).research_intent=='reproduce':
                        proposal=typed.proposal.model_copy(update={'design':typed.design.model_dump(mode='json') if typed.design else None})
                        self.service.resolve(self.store.spec(item['study_id']),proposal)
                    self.receive(analysis_id, candidate, source='model-api' if host.last_result.provider != 'simulated' else 'simulated-model')
                    break
                except ValueError as exc:
                    if attempt==self.settings.decision_max_repairs:raise
                    errors=exc.errors(include_input=False) if hasattr(exc,'errors') else [{'path':'decision','reason':str(exc)}]
                    if scope=='evidence':
                        draft=candidate
                        schema={'type':'object','properties':{'evidence':packet['decision_schema']['properties']['evidence']},
                            'required':['evidence'],'additionalProperties':False,'$defs':{'EvidenceRef':packet['decision_schema']['$defs']['EvidenceRef']}}
                        rules='Repair evidence references only. Return one JSON object with the evidence field. The existing decision remains unchanged until all references validate.'
                        instruction='Use existing kind/id pairs from '+json.dumps(ready_refs)+'. Errors: '+str(exc)
                    else:
                        if scope!='json':draft=None;schema=packet['decision_schema'];rules=ANALYSIS_INSTRUCTION
                        instruction='Repair the previous JSON only. Do not submit experiments or invent evidence. Validation errors:\n'+json.dumps(errors,default=str)
            from .domain_flows.research import ResearchController
            return ResearchController(self.service).apply_decision(analysis_id)
        except (ValueError, RuntimeError, KeyError) as exc:
            self.update(analysis_id, status='failed', error=f'{type(exc).__name__}: {exc}')
            return self.get(analysis_id)

    async def read_tool(self, analysis_id, name, arguments):
        """External-agent tool work uses the same catalog and durable transcript."""
        from .agent.registry import research_registry
        from .agent.session import SessionStore, encode
        from .agent.context import Artifacts
        from .agent.messages import Message, ToolCall
        item = self.get(analysis_id)
        sid = resolve_session(self.settings,item['study_id'])
        sessions = SessionStore(self.settings.workspace)
        sessions.ensure(sid, item['study_id'])
        spec = research_registry(self.service, item['study_id'], sessions, sid).snapshot()[name]
        if not spec.read_only:
            raise ValueError('Analysis tools are read-only; submit the structured decision to Workflow')
        args = spec.prepare(arguments)
        with sessions.turn_gate(sid):
            sessions.recover(sid, self.service)
            tid = sessions.start_turn(sid, 'external-agent', 'human-or-codex')
            call = ToolCall('external-'+uuid.uuid4().hex, name, args)
            group = tid+'-tool'
            sessions.append(sid, tid, group, Message('assistant', 'External agent evidence read for '+analysis_id, [call]))
            intent = sessions.intent(sid, tid, group, call, args)
            sessions.intent_status(intent, 'dispatched')
            sessions.append_event(sid, tid, group, {'type': 'tool_progress', 'call_id': call.id, 'name': name, 'stage': 'dispatched', 'effect': 'read', 'source': 'external-agent'})
            try:
                result = {'ok': True, 'value': Artifacts(sessions, sid, item['study_id']).spill(await spec.execute(args))}
                sessions.intent_status(intent, 'completed', result)
            except (ValueError, KeyError, OSError) as exc:
                result = {'ok': False, 'error': str(exc)}
                sessions.intent_status(intent, 'failed', result)
            sessions.append_event(sid, tid, group, {'type': 'tool_progress', 'call_id': call.id, 'name': name, 'stage': 'completed' if result['ok'] else 'failed', 'effect': 'read', 'source': 'external-agent'})
            sessions.append(sid, tid, group, Message('tool', encode(result), tool_call_id=call.id))
            sessions.finish_turn(tid, 'completed', 'External evidence read; no API request', 0, 'human-or-codex')
            return result


def main():
    service = ExperimentService(Settings.load(sys.argv[1]))
    AnalysisQueue(service).run(sys.argv[2])


if __name__ == '__main__':
    main()
