"""Research evidence selection, compaction accounting and retained source access."""
import asyncio
import json
from pathlib import Path

import pytest

from cira.agent.attachments import AttachmentStore
from cira.agent.context import Artifacts, ContextBuilder, complete_groups
from cira.agent.messages import Message, ModelReply, ToolCall, Usage
from cira.agent.session import ContextLimit, SessionStore
from cira.config import Settings
from cira.context import SYSTEM_RULES, build_context
from cira.experiments.service import ExperimentService
from cira.models import RunProposal, RunResult, StudySpec
from cira.research_contracts import ResearchUnderstanding

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def service(tmp_path):
    settings = Settings(workspace=tmp_path / 'workspace', data_root=tmp_path / 'data', knowledge_root=ROOT / 'knowledge',
                        model_context_tokens=12000)
    service = ExperimentService(settings)
    service.store.create_study(StudySpec.model_validate_json((ROOT / 'examples/fake-study.json').read_text()))
    return service


def session(service):
    sessions = SessionStore(service.settings.workspace)
    sessions.ensure('context-test', 'fake-demo')
    tid = sessions.start_turn('context-test', 'test-api', 'test-summary')
    return sessions, tid


def long_history(sessions, tid):
    for i in range(4):
        sessions.append('context-test', tid, f'past-{i}', Message('assistant', f'Observed source {i}: ' + 'a' * 1800))
    sessions.append('context-test', tid, 'request', Message('user', 'Keep failed hypotheses and choose the next comparison.'))


def test_too_small_window_fails_without_discarding_source_history(service):
    service.settings.model_context_tokens=8000
    sessions,tid=session(service)
    long_history(sessions,tid)
    before=sessions.view('context-test')
    with pytest.raises(ContextLimit):
        ContextBuilder(sessions,service.settings).build('context-test',service,'fake-demo',[])
    after=sessions.view('context-test')
    assert after[0]['compacted_through']==before[0]['compacted_through']
    assert [row['message'].text for row in after[1]]==[row['message'].text for row in before[1]]


def test_selected_evidence_outlives_recent_window_and_uses_actual_conditions(service, monkeypatch):
    spec = service.store.spec('fake-demo')
    service.settings.cases[spec.case_id] = {'problem': {'observation': {'domain': 'travel_time', 'units': 's'},
                                                       'forward_model': {'model_id': 'straight_ray_tomography'}}}
    for index in range(9):
        run_id = f'run-{index}'
        run = service.resolve(spec, RunProposal(run_id=run_id, seconds=10))
        result = RunResult(run_id=run_id, status='failed' if index == 2 else 'completed', simulated=True,
                           evaluation_status='invalid' if index == 2 else 'valid', metrics={'image.rmse': 0.01 if index == 1 else index+1},
                           stop_reason='numerical_failure' if index == 2 else 'native_limit', artifacts={'curve': str(Path(run.output_dir) / 'curve.json')})
        with service.store.connect() as db:
            db.execute('INSERT INTO jobs(job_id,run_id,study_id,spec,status,created,result) VALUES(?,?,?,?,?,?,?)',
                       ('job-' + run_id, run_id, 'fake-demo', run.model_dump_json(), result.status, index, result.model_dump_json()))
    state = service.store.state('fake-demo')
    state.baseline_run_id = 'run-0'
    state.understanding = {'comparison_run_ids': ['run-3'], 'counterexamples': [{'text': 'Unstable iteration', 'references': [{'kind': 'run', 'id': 'run-2'}]}]}
    service.store.save_state(state)
    captured = {}
    def recall(self, query, conditions, limit, **options):
        captured.update(query=query, conditions=conditions, limit=limit)
        return []
    monkeypatch.setattr('cira.context.Knowledge.recall', recall)
    facts = json.loads(build_context(service, 'fake-demo', query='What failed?'))
    selected = {row['run_id']: row for row in facts['selected_experiments']}
    assert {'run-0', 'run-1', 'run-2', 'run-3'} <= selected.keys()
    assert facts['current_best_run_id'] == 'run-1'
    assert 'current_best_comparable' in selected['run-1']['selection_roles']
    assert selected['run-2']['stop_reason'] == 'numerical_failure'
    assert selected['run-1']['artifacts'] == [{'kind': 'artifact', 'id': 'run-1:curve'}]
    assert captured['conditions']['observation_domain'] == 'travel_time'
    assert captured['conditions']['physics_model'] == 'straight_ray_tomography'
    assert 'What failed?' in captured['query']
    state.paused = True
    service.store.save_state(state)
    assert json.loads(build_context(service, 'fake-demo'))['state']['paused'] is True


def test_attachment_preview_unicode_range_and_study_scope(service):
    attachments = AttachmentStore(service.settings.workspace, 'fake-demo')
    text = '实验数据🙂' * 2000
    saved = attachments.save('../../unsafe-name.txt', text)
    assert saved['characters'] == len(text) and saved['bytes'] == len(text.encode('utf-8'))
    assert len(saved['preview']) == 700 and saved['truncated']
    restarted = AttachmentStore(service.settings.workspace, 'fake-demo')
    first = restarted.read(saved['attachment_id'], 695, 33)
    second = restarted.read(saved['attachment_id'], first['next_offset'], 50)
    assert first['text'] + second['text'] == text[695:778]
    assert restarted.describe([saved['attachment_id'], saved['attachment_id']]) == [saved]
    with pytest.raises(ValueError, match='published'):
        AttachmentStore(service.settings.workspace, 'another-study').read(saved['attachment_id'])
    with pytest.raises(ValueError, match='limit'):
        attachments.read(saved['attachment_id'], limit=20000)


def test_local_structured_compaction_keeps_notes_instruction_groups_and_raw_history(service):
    sessions, tid = session(service)
    fields = ('hypotheses', 'findings', 'counterexamples', 'rationale', 'open_questions')
    understanding = {key: [{'text': key + ': preserve this statement', 'references': []}] for key in fields}
    sessions.append('context-test', tid, 'structured', Message('assistant', json.dumps({'understanding': understanding})))
    long_history(sessions, tid)
    sessions.append('context-test', tid, 'last-tool', Message('assistant', tool_calls=[ToolCall('inspect', 'inspect_case', {})]))
    sessions.append('context-test', tid, 'last-tool', Message('tool', '{"simulated":true}', tool_call_id='inspect'))
    built = ContextBuilder(sessions, service.settings).build('context-test', service, 'fake-demo', [])
    assert built[0].text.startswith(SYSTEM_RULES)
    assert any(m.role == 'user' and m.text.startswith('Keep failed') for m in built)
    current, rows = sessions.view('context-test')
    summary = json.loads(current['summary'])
    assert summary['kind'] == 'deterministic_structured_extracts_not_semantic'
    assert all(summary['understanding'][key][0]['text'] == understanding[key][0]['text'] for key in fields)
    assert all(summary['understanding'][key][0]['references'][0]['id'].startswith('context-test:') for key in fields)
    assert len(rows) == 3 and complete_groups(rows)
    assert rows[0]['message'].role == 'user'  # Recent-budget retention preserves the current request itself.
    with sessions.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM agent_messages').fetchone()[0] == 8


def test_compaction_reserves_space_for_fixed_context_and_tools(tmp_path):
    from cira.projects import Projects
    from cira.agent.token_meter import TokenMeter

    settings = Settings(workspace=tmp_path / 'state', data_root=tmp_path,
                        knowledge_root=tmp_path / 'knowledge', model_context_tokens=24000,
                        model_output_tokens=512, context_tool_reserve=512)
    service, projects = ExperimentService(settings), Projects(settings)
    sid = projects.create_session(projects.open(str(tmp_path), trusted=True)['id'])['id']
    sessions = projects.sessions
    for index in range(20):
        sessions.append(sid, None, f'past-{index}', Message('assistant', 'Observation: ' + 'x' * 800))
    request = 'Continue from these observations.'
    sessions.append(sid, None, 'request', Message('user', request))
    tools = [{'type': 'function', 'function': {'name': 'inspect', 'description': 'd' * 13000,
                                             'parameters': {'type': 'object'}}}]

    builder = ContextBuilder(sessions, settings)
    built = builder.build(sid, service, None, tools, output_reserve=512)

    assert TokenMeter().measure(built, tools)['total'] <= builder.window['input_limit']
    assert any(message.role == 'user' and message.text == request for message in built)
    current, rows = sessions.view(sid)
    assert current['compacted_through'] > 0 and complete_groups(rows)
    summary = json.loads(current['summary'])
    assert summary['source']['through_seq'] == current['compacted_through']
    with sessions.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM agent_messages WHERE session_id=?', (sid,)).fetchone()[0] == 21


class SemanticProvider:
    provider, model = 'test-api', 'test-summary'

    def __init__(self, service, *, invalid=False):
        self.service, self.invalid, self.requests = service, invalid, []

    async def complete(self, messages, tools, *, max_tokens, on_text=None):
        self.requests.append((messages, tools, max_tokens))
        payload = json.loads(messages[-1].text)
        checkpoint = payload['checkpoint']
        understanding = checkpoint['research_understanding']
        checkpoint['important_refs'] = [payload['source_records'][0]['reference']]
        note = {'text': 'Source observations remain provisional.',
                'references': [{'kind': 'run', 'id': 'invented-run'}] if self.invalid else [payload['source_records'][0]['reference']]}
        understanding['findings'].append(note)
        state = self.service.store.state('fake-demo')
        state.paused = True  # Current facts must refresh after the awaited call.
        self.service.store.save_state(state)
        return ModelReply(Message('assistant', json.dumps(checkpoint)), Usage(11, 7), 'stop', self.model)


def test_semantic_summary_is_independently_metered_and_refreshes_authoritative_state(service, monkeypatch):
    service.settings.api_enabled = True
    sessions, tid = session(service)
    long_history(sessions, tid)
    provider = SemanticProvider(service)
    service.settings.summary_context_tokens = 24000
    monkeypatch.setattr("cira.agent.roles.create_provider", lambda settings: provider)
    built = asyncio.run(ContextBuilder(sessions, service.settings).abuild('context-test', service, 'fake-demo', [], provider=provider, turn_id=tid))
    assert len(provider.requests) == 1
    assert json.loads(built[1].text.split('\n', 1)[1])['state']['paused'] is True
    assert built[0].text.startswith(SYSTEM_RULES)
    current, _ = sessions.view('context-test')
    summary = json.loads(current['summary'])
    assert summary['kind'] == 'validated_semantic_summary'
    assert summary['current_instruction']['text'].startswith('Keep failed')
    with sessions.connect() as db:
        requests = list(db.execute('SELECT * FROM agent_requests'))
        assert len(requests) == len(provider.requests)
        assert all(r['turn_id'] == tid and r['status'] == 'spent' for r in requests)
        assert db.execute('SELECT COUNT(*) FROM agent_messages').fetchone()[0] == 5
    assert sessions.budget('context-test')['spent_tokens'] == 18 * len(provider.requests)
    artifact = Artifacts(sessions, 'context-test', 'fake-demo').read(summary['summary_attempt_ids'][0], limit=16000)
    assert 'raw_candidate' in artifact['text'] and 'semantic_summary_attempt' in artifact['text']


def test_unknown_summary_reference_rejected_with_saved_candidate_and_labelled_fallback(service, monkeypatch):
    service.settings.api_enabled = True
    sessions, tid = session(service)
    long_history(sessions, tid)
    provider = SemanticProvider(service, invalid=True)
    service.settings.summary_context_tokens = 24000
    monkeypatch.setattr("cira.agent.roles.create_provider", lambda settings: provider)
    asyncio.run(ContextBuilder(sessions, service.settings).abuild('context-test', service, 'fake-demo', [], provider=provider, turn_id=tid))
    current, _ = sessions.view('context-test')
    summary = json.loads(current['summary'])
    assert summary['kind'] == 'deterministic_structured_extracts_not_semantic'
    assert 'unknown source reference' in summary['fallback_reason']
    assert 'invented-run' not in json.dumps(summary)
    with sessions.connect() as db:
        paths = [Path(r[0]) for r in db.execute('SELECT path FROM agent_artifacts')]
    rejected = [json.loads(path.read_text()) for path in paths if 'raw_candidate' in path.read_text()]
    assert rejected[0]['status'] == 'rejected' and 'invented-run' in rejected[0]['raw_candidate']
    assert sessions.budget('context-test')['spent_tokens'] == 18


def test_incomplete_group_and_nonfitting_candidate_do_not_destroy_sources(service):
    sessions, tid = session(service)
    sessions.append('context-test', tid, 'unpaired', Message('assistant', tool_calls=[ToolCall('missing', 'inspect_case', {})]))
    with pytest.raises(ValueError, match='incomplete tool group'):
        ContextBuilder(sessions, service.settings).build('context-test', service, 'fake-demo', [])
    sessions.append('context-test', tid, 'unpaired', Message('tool', '{}', tool_call_id='missing'))
    sessions.append('context-test', tid, 'long-current', Message('user', 'Do not truncate this instruction: ' + 'z' * 7000))
    with pytest.raises(ContextLimit, match='original transcript retained'):
        ContextBuilder(sessions, service.settings).build('context-test', service, 'fake-demo', [])
    current, rows = sessions.view('context-test')
    assert current['compacted_through'] == 0 and len(rows) == 3
    with sessions.connect() as db:
        path = Path(db.execute('SELECT path FROM agent_artifacts').fetchone()[0])
    assert json.loads(path.read_text())['reason'] == 'candidate_does_not_fit'


def test_interrupted_summary_retains_partial_candidate_and_unknown_usage(service, monkeypatch):
    service.settings.api_enabled = True
    sessions, tid = session(service)
    long_history(sessions, tid)
    class Interrupted(SemanticProvider):
        async def complete(self, messages, tools, *, max_tokens, on_text=None):
            on_text('{"findings": [')
            raise asyncio.CancelledError()
    service.settings.summary_context_tokens = 24000
    monkeypatch.setattr("cira.agent.roles.create_provider", lambda settings: Interrupted(service))
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(ContextBuilder(sessions, service.settings).abuild('context-test', service, 'fake-demo', [],
                                                                      provider=Interrupted(service), turn_id=tid))
    current, rows = sessions.view('context-test')
    assert current['compacted_through'] == 0 and len(rows) == 5
    budget = sessions.budget('context-test')
    assert budget['usage_known'] is False and budget['unknown_usage_reservation'] > 0
    with sessions.connect() as db:
        path = Path(db.execute('SELECT path FROM agent_artifacts').fetchone()[0])
    audit = json.loads(path.read_text())
    assert audit['status'] == 'cancelled' and audit['raw_candidate'] == '{"findings": ['


def test_external_summary_packet_validation_restart_and_raw_source_retrieval(service):
    from cira.agent.registry import research_registry
    sessions, tid = session(service)
    long_history(sessions, tid)
    builder = ContextBuilder(sessions, service.settings)
    request = builder.request_external_summary('context-test', service, 'fake-demo', [])
    with sessions.connect() as db:
        path = Path(db.execute('SELECT path FROM agent_artifacts WHERE artifact_id=?', (request['request_id'],)).fetchone()[0])
    packet = json.loads(path.read_text())
    assert packet['source_records'][0]['message']['text'].startswith('Observed source 0:')
    assert packet['session_revision'] == 5 and request['api_usage'] is None
    source_id = f"context-test:{packet['source_records'][0]['seq']}"
    understanding = ResearchUnderstanding().model_dump(mode='json')
    understanding['counterexamples'] = [{'text': 'The retained source is an observation, not verified solver evidence.',
                                        'references': [{'kind': 'history', 'id': source_id}]}]
    bad = {**understanding, 'findings': [{'text': 'Unsupported run', 'references': [{'kind': 'run', 'id': 'missing'}]}]}
    with pytest.raises(ValueError, match='unknown source reference'):
        builder.install_external_summary('context-test', service, 'fake-demo', [], request_id=request['request_id'], understanding=bad)
    built = builder.install_external_summary('context-test', service, 'fake-demo', [], request_id=request['request_id'], understanding=understanding, source='human-reviewed-external-agent')
    assert any('validated_external_semantic_summary' in m.text for m in built)
    restarted = SessionStore(service.settings.workspace)
    current, _ = restarted.view('context-test')
    assert json.loads(current['summary'])['external_source'] == 'human-reviewed-external-agent'
    assert restarted.budget('context-test')['requests'] == 0
    registry = research_registry(service, 'fake-demo', restarted, 'context-test').snapshot()
    retrieved = asyncio.run(registry['read_context_history'].execute({'seq': packet['source_records'][0]['seq'], 'offset': 0, 'limit': 100}))
    assert 'Observed source 0:' in retrieved['text']
    rebuilt = ContextBuilder(restarted, service.settings).build('context-test', service, 'fake-demo', [])
    assert any('The retained source is an observation' in m.text for m in rebuilt)
    with pytest.raises(ValueError, match='stale'):
        builder.install_external_summary('context-test', service, 'fake-demo', [], request_id=request['request_id'], understanding=understanding)


def test_large_recalled_memories_fit_with_real_catalog_summary_and_reserves(service):
    from cira.agent.context import estimate_tokens
    from cira.agent.registry import research_registry
    from cira.knowledge.cards import Knowledge, conditions_for_study
    from cira.models import ExperienceCard
    service.settings.model_context_tokens = 28000
    spec = service.store.spec('fake-demo')
    for index, name in enumerate(('baseline', 'best', 'failure')):
        run = service.resolve(spec, RunProposal(run_id=name, seconds=10))
        run.parameters['native_fixed_configuration'] = {'stopping': list(range(500)), 'description': '原生配置' * 300}
        result = RunResult(run_id=name, status='failed' if name == 'failure' else 'completed', simulated=True,
                           evaluation_status='invalid' if name == 'failure' else 'valid',
                           metrics={'image.rmse': .1 if name == 'best' else .2}, stop_reason='native_limit')
        with service.store.connect() as db:
            db.execute('INSERT INTO jobs(job_id,run_id,study_id,spec,status,created,result) VALUES(?,?,?,?,?,?,?)',
                       ('job-' + name, name, 'fake-demo', run.model_dump_json(), result.status, index, result.model_dump_json()))
    state = service.store.state('fake-demo')
    state.baseline_run_id = 'baseline'
    state.understanding = {'findings': [{'text': 'The best comparable reconstruction remains provisional.', 'references': [{'kind': 'run', 'id': 'best'}]}],
                           'counterexamples': [{'text': 'The failed run must remain in the evidence set.', 'references': [{'kind': 'run', 'id': 'failure'}]}]}
    service.store.save_state(state)
    knowledge = Knowledge(service.store, service.settings)
    conditions = conditions_for_study(spec, service.settings)
    full_observation = json.dumps({'native_stopping': list(range(2000)), 'decision': '证据与分析' * 1000}, ensure_ascii=False)
    for index in range(3):
        knowledge.save(ExperienceCard(card_id=f'large-{index}', topic='Numerical failure and comparison', conditions=conditions,
                                      action='Read complete evidence before continuing. ' * 50, observation=full_observation,
                                      interpretation='Provisional interpretation. ' * 200, hypothesis='A smaller controlled change may help. ' * 100,
                                      evidence=[f'run:{index}'], references=[{'kind': 'run', 'id': ('baseline', 'best', 'failure')[index]}]))
    sessions, tid = session(service)
    for index in range(4):
        sessions.append('context-test', tid, f'long-{index}', Message('assistant', 'Source transcript ' + 'x' * 8000))
    sessions.append('context-test', tid, 'latest', Message('user', 'Compare the best run and retained failure.'))
    catalog = [tool.wire() for tool in research_registry(service, 'fake-demo', sessions, 'context-test').snapshot().values()]
    # Reserve an actual output and an additional tool-result allowance, using the
    # current 28k fixture: the expanded presentation rules and tool catalog no
    # longer fit the historical 24k fixture even after valid compaction.
    reserve = 2400
    builder = ContextBuilder(sessions, service.settings)
    packet = builder.request_external_summary('context-test', service, 'fake-demo', catalog, output_reserve=reserve)
    built = builder.install_external_summary('context-test', service, 'fake-demo', catalog,
                                             request_id=packet['request_id'], understanding=state.understanding, output_reserve=reserve)
    assert estimate_tokens([m.as_dict() for m in built]) + estimate_tokens(catalog) + reserve + service.settings.context_tool_reserve <= service.settings.model_context_tokens
    facts = json.loads(built[1].text.split('\n', 1)[1])
    assert len(facts['experience']) == 3
    assert len(json.dumps(facts['experience'], ensure_ascii=False).encode('utf-8')) < 2700
    assert all(card['matches_recall_conditions'] and card['reference']['kind'] == 'memory' for card in facts['experience'])
    assert facts['recall_conditions'] == conditions
    assert all(card['read_tool'] == 'read_memory' and 'observation' in card['truncated_fields'] for card in facts['experience'])
    assert knowledge.read('large-0', version=1)['observation'] == full_observation
    assert {row['run_id'] for row in facts['selected_experiments']} == {'baseline', 'best', 'failure'}
    assert all('native_fixed_configuration' not in row['parameters'] and row['spec_reference']['id'].endswith(':spec') for row in facts['selected_experiments'])


def test_oversized_completed_edit_can_leave_the_working_window(service, monkeypatch):
    sessions, tid = session(service)
    sid = 'context-test'
    instruction = 'Compare the two reconstructions after saving the script.'
    sessions.append(sid, tid, 'request', Message('user', instruction))
    patch = 'x = 1\n' * 4000
    sessions.append(sid, tid, 'edit', Message('assistant', tool_calls=[
        ToolCall('edit-1', 'edit_file', {'path': 'experiment.py', 'content': patch})
    ]))
    sessions.append(sid, tid, 'edit', Message('tool', 'Saved experiment.py', tool_call_id='edit-1'))
    builder = ContextBuilder(sessions, service.settings)
    built = builder.build(sid, service, 'fake-demo', [])
    assert sessions.view(sid)[1] == []
    assert [m.text for m in built if m.role == 'user'] == [instruction]
    with sessions.connect() as db:
        original = db.execute("SELECT message FROM agent_messages WHERE session_id=? AND group_id='edit' ORDER BY seq", (sid,)).fetchone()[0]
    assert json.loads(original)['tool_calls'][0]['arguments']['content'] == patch

    queries = []
    async def recall(service, study_id, query, *, session_id):
        queries.append(query)
        return {'cards': [], 'provider': 'local', 'status': 'searchable'}
    monkeypatch.setattr('cira.knowledge.providers.before_inference', recall)
    service.settings.context_memory_enabled = True
    asyncio.run(builder.abuild(sid, service, 'fake-demo', [], provider=None, turn_id=tid))
    assert queries == [instruction]


def test_command_receipt_recalls_original_task_after_intervening_user_turn(service, monkeypatch):
    sessions, original_turn = session(service)
    sid = 'context-test'
    question = 'Measure edge bias after the reconstruction and write the report.'
    sessions.append(sid, original_turn, original_turn + '-user', Message('user', question))
    sessions.append(sid, 'other-turn', 'other-turn-user', Message('user', 'Another task.'))
    notice = 'A durable command completed for this task.'
    sessions.append(sid, 'receipt-turn', 'receipt-turn-user', Message('user', notice))
    with sessions.connect() as db:
        db.executemany('INSERT INTO task_turns VALUES(?,?,?)', [
            (original_turn, 'research', '{"origin":"user"}'), ('other-turn', 'other', '{"origin":"user"}'),
            ('receipt-turn', 'research', '{"origin":"receipt"}'),
        ])
    from cira.projects import Projects
    Projects(service.settings).start_task(sid, question, task_id='research')
    queries = []
    async def recall(service, study_id, query, *, session_id):
        queries.append(query)
        return {'cards': [], 'provider': 'local', 'status': 'searchable'}
    monkeypatch.setattr('cira.knowledge.providers.before_inference', recall)
    builder = ContextBuilder(sessions, service.settings)
    builder.task_id = 'research'
    service.settings.context_memory_enabled = True
    service.settings.model_context_tokens = 64000
    messages = asyncio.run(builder.abuild(sid, service, None, [], provider=None, turn_id='receipt-turn'))
    assert queries == [question]
    assert any(m.text == notice for m in messages)


def test_local_fallback_keeps_validated_plan_for_same_source_instruction(service):
    sessions, tid = session(service)
    sessions.append('context-test', tid, 'request', Message('user', 'Measure edge bias and write the report.'))
    builder = ContextBuilder(sessions, service.settings)
    session_row, groups, _, instruction, facts, *_ = builder._prepare('context-test', service, None, [], 1024)
    checkpoint = {**facts['task_checkpoint'], 'goal': 'Quantify edge bias.',
                  'constraints': ['Use paired noise seeds.'], 'completed_work': ['Metrics table written.'],
                  'next_step': 'Deliver the figure and the report.'}
    previous = {'current_instruction': instruction, 'task_checkpoint': checkpoint}
    out = builder._local('context-test', session_row, groups, previous, instruction, facts, reason='summary unavailable')
    assert out['task_checkpoint']['next_step'] == checkpoint['next_step']
    assert out['task_checkpoint']['completed_work'] == checkpoint['completed_work']
    assert 'Use paired noise seeds.' in out['task_checkpoint']['constraints']


def test_completed_tail_can_join_a_checkpoint_that_outgrew_its_estimate(service):
    sessions, tid = session(service)
    sid = 'context-test'
    sessions.append(sid, tid, 'ask', Message('user', 'Deliver the reconstruction report.'))
    for idx in range(3):
        call = f'call-{idx}'
        sessions.append(sid, tid, call, Message('assistant', tool_calls=[ToolCall(call, 'edit_file', {'text': 'abc\n' * 1600})]))
        sessions.append(sid, tid, call, Message('tool', 'Saved a section.', tool_call_id=call))
    builder = ContextBuilder(sessions, service.settings)
    session_row, groups, summary, instruction, facts, assemble, size, original = builder._prepare(sid, service, None, [], 1024)
    candidate = builder._local(sid, session_row, groups[:2], summary, instruction, facts, reason='summary unavailable')
    # Room for the checkpoint, but too little for the two already completed edits.
    builder.window['input_limit'] = size(assemble([], candidate)) + 2000
    out = builder._commit(sid, None, session_row, groups[2:], candidate, original, assemble, size, facts=facts)
    assert size(out) <= builder.window['input_limit']
    assert any(m.role == 'user' and m.text == instruction['text'] for m in out)
    state, tail = sessions.view(sid)
    assert not tail
    assert json.loads(state['summary'])['source']['from_seq'] == groups[0][0]['seq']
    assert state['compacted_through'] == groups[-1][-1]['seq']
