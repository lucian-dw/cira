import json
from pathlib import Path

import pytest

from cira.config import Settings
from cira.experiments.service import ExperimentService
from cira.knowledge.cards import (
    Knowledge, conditions_for_study, retain_correction, retain_decision, retain_run,
)
from cira.knowledge.sources import SourceLibrary
from cira.models import ExperienceCard, RunProposal, RunResult, StudySpec
from cira.state import Store

ROOT = Path(__file__).resolve().parents[1]


def test_shipped_source_cards_support_project_chat_and_preserve_provenance(tmp_path):
    import asyncio
    from cira.projects import Projects
    from cira.knowledge.providers import before_inference
    from cira.agent.engine import AgentEngine
    from cira.agent.provider import FakeProvider
    from cira.agent.messages import Message, ModelReply, Usage
    from cira.agent.workspace_tools import workspace_registry
    from cira.research_contracts import EvidenceRef, ResearchUnderstanding
    settings = Settings(workspace=tmp_path/'state', data_root=tmp_path, knowledge_root=ROOT/'knowledge',
                        model_context_tokens=131072, model_output_tokens=1024)
    service, projects = ExperimentService(settings), Projects(settings)
    knowledge = Knowledge(service.store, settings)
    knowledge.import_directory(settings.knowledge_root)
    project = projects.open(str(tmp_path), trusted=True)
    sid = projects.create_session(project['id'])['id']
    prompt = '关于CT/USCT你能知道多少？你能调用哪些算法？'
    projects.start_task(sid, prompt)
    async def run():
        recalled = await before_inference(service, None, prompt, session_id=sid)
        assert recalled['cards']
        for item in recalled['cards']:
            assert all(e['status'] == 'resolved' for e in item['evidence_status'])
            ref = item['references'][0]
            assert ref['source_url'] and ref['local_path']
            normalized = EvidenceRef.model_validate(ref)
            assert normalized.id == ref['id'] and normalized.version == ref['version']
            assert 'source_url' not in normalized.model_dump()
            assert SourceLibrary(service.store, settings).read(ref['id'], limit=200)['content']
            ResearchUnderstanding(findings=[{'text':'Source-backed observation', 'references':[ref]}])
        provider = FakeProvider(replies=[ModelReply(Message('assistant','Ready to discuss CT/USCT'), Usage(1,1))])
        result = await AgentEngine(settings, projects.sessions, workspace_registry(service,sid), provider).run(
            service, None, prompt, session_id=sid)
        assert result.finish_reason == 'completed' and len(provider.requests) == 1
        restored = ExperimentService(settings)
        assert (await before_inference(restored, None, prompt, session_id=sid))['cards']
        with pytest.raises(ValueError):
            EvidenceRef.model_validate({**recalled['cards'][0]['references'][0], 'unexpected':True})
    asyncio.run(run())


def test_internal_validation_error_is_not_reported_as_upstream_request_error():
    import httpx
    from pydantic import ValidationError
    from cira.research_contracts import EvidenceRef
    from cira.errors import error_info
    with pytest.raises(ValidationError) as error:
        EvidenceRef.model_validate({'kind':'source', 'id':''})
    diagnostic = error_info(error.value)
    assert diagnostic['type'] == 'TOOL_ERROR' and diagnostic['message'] == 'Harness 数据校验失败'
    response = httpx.Response(400, json={'error':{'message':'Invalid model'}}, request=httpx.Request('POST','https://example.invalid/responses'))
    with pytest.raises(httpx.HTTPStatusError) as upstream:
        response.raise_for_status()
    assert error_info(upstream.value)['type'] == 'REQUEST_ERROR'


def card(identifier='one', **changes):
    return ExperienceCard(**{**dict(card_id=identifier, topic='Residual plateau',
        conditions={'modality':'usct', 'algorithm':'straight_cgls', 'units':'m/s', 'protocol_id':'v1'},
        action='Read native stop reason', observation='One budget stop',
        interpretation='Does not prove convergence', hypothesis='Repeat at fixed objective',
        evidence=['run:observation']), **changes})


def test_immutable_revision_dedup_restart_and_import(tmp_path):
    store = Store(tmp_path / 'workspace')
    knowledge = Knowledge(store)
    first = knowledge.retain(card(), source_event='evaluation:one')
    assert first['version'] == 1
    assert knowledge.retain(card('different'), source_event='evaluation:one') == first
    revised = knowledge.revise('one', {'status':'invalidated'}, 'Evaluation units were wrong', expected_version=1)
    assert revised['version'] == 2
    assert knowledge.read('one', 1)['status'] == 'candidate'
    assert knowledge.recall() == []
    with pytest.raises(ValueError, match='version conflict'):
        knowledge.revise('one', {'status':'reviewed'}, 'Outdated review', expected_version=1)
    with pytest.raises(ValueError, match='use revise'):
        knowledge.retain(card())
    seeds = tmp_path / 'seeds'
    seeds.mkdir()
    (seeds / 'one.json').write_text(card().model_dump_json())
    restarted = Knowledge(Store(store.workspace))
    restarted.import_directory(seeds)
    assert restarted.read('one')['status'] == 'invalidated'
    assert len(restarted.versions('one')) == 2
    assert restarted.retain(card(), source_event='evaluation:one') == first


def test_explicit_conflict_and_supersession_preserve_evidence(tmp_path):
    knowledge = Knowledge(Store(tmp_path))
    knowledge.retain(card())
    knowledge.retain(card('counterexample', conflicts=['one'], observation='Independent counterexample'))
    assert knowledge.recall() == []
    with pytest.raises(ValueError, match='Resolve explicit conflicts'):
        knowledge.revise('counterexample', {'status':'reviewed'}, 'Premature promotion')
    knowledge.revise('counterexample', {'status':'invalidated'}, 'Different units; no valid contradiction')
    assert [entry['card_id'] for entry in knowledge.recall()] == ['one']
    knowledge.retain(card('replacement', supersedes='one', revision_reason='More precise scope'))
    assert knowledge.read('one')['status'] == 'superseded'
    assert knowledge.read('one', 1)['status'] == 'candidate'
    assert [entry['card_id'] for entry in knowledge.recall()] == ['replacement']


def test_concise_lesson_is_not_buried_by_repetitive_native_output(tmp_path):
    knowledge = Knowledge(Store(tmp_path))
    knowledge.retain(card('long-log', topic='Raw solver output', observation='regularization ' * 1000))
    knowledge.retain(card('lesson', topic='Identity regularization comparison', observation='A controlled comparison improved RMSE.'))
    recalled = knowledge.recall('Recall identity regularization comparison before a new task', card().conditions, limit=1)
    assert recalled[0]['card_id'] == 'lesson'


def test_seed_scope_and_bounded_registered_source_export(tmp_path):
    settings = Settings(workspace=tmp_path / 'workspace', data_root=tmp_path / 'data',
                        knowledge_root=ROOT / 'knowledge')
    knowledge = Knowledge(Store(settings.workspace), settings)
    legacy = json.loads((settings.knowledge_root / 'usct-parameter-permission.json').read_text())
    legacy['conditions'] = {key:legacy['conditions'][key] for key in ('modality', 'observation_domain', 'physics_model', 'version', 'symptom')}
    legacy.pop('references')
    legacy['interpretation'] = legacy['interpretation'].split(' 此处', 1)[0]
    knowledge.retain(legacy)
    knowledge.import_directory(settings.knowledge_root)
    assert knowledge.read('usct-parameter-permission')['version'] == 2
    assert 'algorithm' not in knowledge.read('usct-parameter-permission', 1)['conditions']
    conditions = {'modality':'usct', 'algorithm':'straight_cgls', 'units':'m/s',
                  'protocol_id':'new-validation-protocol', 'physics_model':'straight_ray_tomography',
                  'physics_variant':'default', 'observation_domain':'travel_time', 'observation_units':'s',
                  'case_id':'new-case', 'partition':'validation'}
    found = knowledge.recall('English stopping diagnostic', conditions)
    assert {entry['card_id'] for entry in found} == {'usct-parameter-permission', 'usct-stopping'}
    incompatible = {**conditions, 'algorithm':'wave_inversion', 'physics_model':'acoustic_wave', 'observation_domain':'waveform'}
    assert [entry['card_id'] for entry in knowledge.recall(conditions=incompatible)] == ['usct-parameter-permission']
    missing_physics = {key:value for key,value in conditions.items() if key != 'physics_model'}
    assert [entry['card_id'] for entry in knowledge.recall(conditions=missing_physics)] == ['usct-parameter-permission']
    assert [c['card_id'] for c in knowledge.recall(conditions={'modality':'ct'})] == ['ct-backend-overview']
    source = knowledge.read('usct-stopping')['evidence'][0]
    library = SourceLibrary(knowledge.store, settings)
    first = library.read(source, limit=73)
    second = library.read(source, offset=first['next_offset'], limit=51)
    assert first['resolution'] == 'pinned_local_export'
    assert first['version'] == '71d763812811e144ad09575c582493466bc2012c'
    assert len(first['content']) == 73 and len(second['content']) == 51
    assert library.read(source, limit=124)['content'] == first['content'] + second['content']
    assert len(library.list()) == 4
    with pytest.raises(KeyError, match='not published'):
        library.read('/etc/passwd')
    knowledge.retain(card('outside', references=[{'kind':'source', 'id':'outside', 'path':'/etc/passwd'}]))
    with pytest.raises(ValueError, match='outside allowlisted'):
        library.read('outside')
    external = tmp_path / 'private.txt'
    external.write_text('private')
    local = tmp_path / 'knowledge'
    local.mkdir()
    (local / 'escaped.txt').symlink_to(external)
    settings.knowledge_root = local
    knowledge.retain(card('escaped', references=[{'kind':'source', 'id':'escaped', 'path':'escaped.txt'}]))
    with pytest.raises(ValueError, match='outside allowlisted'):
        SourceLibrary(knowledge.store, settings).read('escaped')


def test_event_candidates_keep_execution_evaluation_and_private_test_separate(tmp_path):
    settings = Settings(workspace=tmp_path / 'workspace', data_root=tmp_path / 'data', knowledge_root=ROOT / 'knowledge')
    service = ExperimentService(settings)
    spec = StudySpec.model_validate_json((ROOT / 'examples/fake-study.json').read_text())
    service.store.create_study(spec)
    service.submit(spec.study_id, RunProposal(run_id='observed', seconds=1))
    assert retain_run(service, 'observed') is None
    service.store.finish_job('observed', RunResult(run_id='observed', status='completed', evaluation_status='valid', simulated=True, metrics={'image.rmse':0.1}))
    retained = retain_run(service, 'observed')
    assert retained['status'] == 'candidate' and json.loads(retained['observation'])['simulated'] is True
    assert retain_run(service, 'observed') == retained
    knowledge = Knowledge(service.store, settings)
    assert len(knowledge.recall(conditions=conditions_for_study(spec, settings))) == 1
    decision = {'action':'stop', 'rationale':'Observe a plateau; do not claim convergence',
                'evidence':[{'kind':'run', 'id':'observed'}]}
    first = retain_decision(service, spec.study_id, 'analysis-one', decision)
    assert retain_decision(service, spec.study_id, 'analysis-one', decision) == first
    correction = retain_correction(service, spec.study_id, 'That is only a simulated run', [{'kind':'history', 'id':'session:12'}])
    assert retain_correction(service, spec.study_id, 'That is only a simulated run', [{'kind':'history', 'id':'session:12'}]) == correction
    assert correction['references'] == [{'kind':'history', 'id':'session:12'}]
    # The held-out receipt may be inspected in its original job, never fed back as tuning memory.
    state = service.store.state(spec.study_id)
    state.frozen_run_id = 'observed'
    service.store.save_state(state)
    service.submit(spec.study_id, RunProposal(run_id='private', seconds=1), purpose='test')
    service.store.finish_job('private', RunResult(run_id='private', status='completed', evaluation_status='valid', simulated=True, metrics={'image.rmse':0.01}))
    assert retain_run(service, 'private') is None
    assert retain_decision(service, spec.study_id, 'private-analysis', {**decision, 'evidence':[{'kind':'run', 'id':'private'}]}) == []
    assert retain_decision(service, spec.study_id, 'private-artifact', {**decision, 'evidence':[{'kind':'artifact', 'id':'private:metrics.json'}]}) == []
    private_correction = retain_correction(service, spec.study_id, 'Held-out result needs separate interpretation',
                                          [{'kind':'history', 'id':'session:13'}, {'kind':'run', 'id':'private'}])
    assert private_correction['conditions']['partition'] == 'private_test'
    assert private_correction['card_id'] not in {entry['card_id'] for entry in knowledge.recall(limit=10)}
