"""Selected capability contracts travel with source-bound numerical evidence."""
import copy
import json
import sys

import pytest

from cira.bundle import export_bundle, prepare_replay
from cira.capability_catalog import ADAPTER_VERSION, discovery_receipt, snapshot_id
from cira.experiments.native import selected_binding
from cira.libraries import Libraries
from cira.models import ParameterRule, RunProposal
from cira.scientific_store import Records
from cira.state import Store
from test_bundle_native_identity import create_study, native_fixture, replay_service, saved_run


def catalog_fixture(service, backend):
    from cira.experiments.native import native_backend

    binding = service.settings.cases['test']['backend_binding']
    adapter = native_backend(service.settings, backend)
    rows = []
    for algorithm in ('fbp', 'sirt'):
        row = adapter.describe_algorithm(algorithm).model_dump()
        rows.append({**row, 'library_id': backend, 'algorithm_id': algorithm,
                     'default_parameters': adapter.defaults(algorithm)})
    snapshot = {
        'id': snapshot_id(binding), 'provider_id': backend,
        'source_revision': binding['source_revision'], 'adapter_version': ADAPTER_VERSION,
        'algorithms': rows,
    }
    binding.update(catalog_snapshot_id=snapshot['id'], catalog_snapshot=snapshot)
    return binding


@pytest.mark.parametrize('backend', ['ct', 'usct'])
@pytest.mark.parametrize('compact_receipt', [False, True])
@pytest.mark.parametrize('adapter_version', [ADAPTER_VERSION, 'v1'])
def test_selected_contract_replays_without_original_catalog_or_release_index(tmp_path, monkeypatch, backend, compact_receipt, adapter_version):
    service, _ = native_fixture(tmp_path, monkeypatch, backend)
    binding = catalog_fixture(service, backend)
    binding['catalog_snapshot']['adapter_version'] = adapter_version
    binding['catalog_snapshot']['id'] = binding['catalog_snapshot']['id'].rsplit(':', 1)[0] + ':' + adapter_version
    binding['catalog_snapshot_id'] = binding['catalog_snapshot']['id']
    rows = binding['catalog_snapshot']['algorithms']
    binding['algorithms'] = [discovery_receipt(row) for row in rows] if compact_receipt else copy.deepcopy(rows)
    study = create_study(service, policy={'reg_strength': ParameterRule(low=.001, high=.1)})
    service.submit(study.study_id, RunProposal(run_id='catalog-run', parameters={'reg_strength': .04}, seconds=20))
    original = saved_run(service, 'catalog-run')
    frozen = original.inputs['backend_binding']['catalog_snapshot']
    assert [row['algorithm_id'] for row in frozen['algorithms']] == ['sirt']
    assert len(binding['catalog_snapshot']['algorithms']) == 2

    bundle = tmp_path / 'bundle'
    export_bundle(service, [study.study_id], bundle)
    (tmp_path / 'original').rename(tmp_path / 'unavailable-original')

    def unexpected(*args, **kwargs):
        raise AssertionError('Replay cannot generate or consult a release catalog')

    monkeypatch.setattr('cira.capability_catalog.generate', unexpected)
    monkeypatch.setattr('cira.libraries.seed', unexpected)
    restored = replay_service(bundle, tmp_path / 'replay', backend)
    actual = saved_run(restored, original.run_id)
    assert actual.inputs['backend_binding']['catalog_snapshot'] == frozen
    assert actual.inputs['backend_binding']['algorithms'] == original.inputs['backend_binding']['algorithms']
    assert actual.native_config == original.native_config
    assert not Records(restored.settings).list('capability_snapshot')
    assert not Records(restored.settings).list('binding')


@pytest.mark.parametrize('compact_receipt', [False, True])
def test_shared_case_bundle_merges_only_selected_method_contracts(tmp_path, monkeypatch, compact_receipt):
    service, _ = native_fixture(tmp_path, monkeypatch)
    binding = catalog_fixture(service, 'ct')
    rows = binding['catalog_snapshot']['algorithms']
    binding['algorithms'] = [discovery_receipt(row) for row in rows] if compact_receipt else copy.deepcopy(rows)
    case = service.settings.cases['test']
    case['algorithm_parameters'] = {'sirt': copy.deepcopy(case['parameters']), 'fbp': {'filter_name': 'hann'}}
    studies = [create_study(service, 'study-' + method, method) for method in ('fbp', 'sirt')]
    for study in studies:
        service.submit(study.study_id, RunProposal(run_id=study.study_id + '-run', seconds=20))
    from cira.compare import compare
    assert compare(service.store, [study.study_id + '-run' for study in studies])['compatible']
    bundle = tmp_path / 'bundle'
    export_bundle(service, [study.study_id for study in studies], bundle)
    payload = json.loads((bundle / 'bundle.json').read_text())
    rows = payload['cases']['test']['backend_binding']['catalog_snapshot']['algorithms']
    assert [row['algorithm_id'] for row in rows] == ['fbp', 'sirt']
    restored = replay_service(bundle, tmp_path / 'replay')
    for study in studies:
        actual = saved_run(restored, study.study_id + '-run')
        assert [row['algorithm_id'] for row in actual.inputs['backend_binding']['catalog_snapshot']['algorithms']] == [study.algorithm]
        assert actual.inputs['backend_binding']['algorithms'] == binding['algorithms']


def test_catalog_source_mismatch_cannot_queue_a_run(tmp_path, monkeypatch):
    service, _ = native_fixture(tmp_path, monkeypatch)
    binding = catalog_fixture(service, 'ct')
    binding['catalog_snapshot']['source_revision'] = 'another-source'
    study = create_study(service)
    with pytest.raises(ValueError, match='snapshot does not match'):
        service.submit(study.study_id, RunProposal(run_id='wrong-source', seconds=20))
    assert service.store.jobs() == []


def test_study_description_uses_its_frozen_source_and_contract(tmp_path, monkeypatch):
    import cira.experiments.native as native

    service, _ = native_fixture(tmp_path, monkeypatch)
    binding = catalog_fixture(service, 'ct')
    original_factory = native.native_backend

    def factory(settings, backend):
        assert str(settings.backend_roots[backend]) == binding['source_path']
        adapter = original_factory(settings, backend)
        adapter.describe_case = lambda *args: {'fixture': 'frozen case'}
        return adapter

    monkeypatch.setattr(native, 'native_backend', factory)
    study = create_study(service)
    description = service.describe_algorithm(study.study_id)
    assert description['catalog_snapshot_id'] == binding['catalog_snapshot_id']
    assert description['default_parameters']['strength'] == .01
    assert description['case_capability'] == {'fixture': 'frozen case'}


def test_selected_contract_copy_does_not_mutate_binding_or_fallback(tmp_path, monkeypatch):
    service, _ = native_fixture(tmp_path, monkeypatch)
    binding = catalog_fixture(service, 'ct')
    selected = selected_binding(binding, [('ct', 'sirt', 'parallel_2d')])
    selected['catalog_snapshot']['algorithms'][0]['default_parameters']['strength'] = .5
    assert binding['catalog_snapshot']['algorithms'][1]['default_parameters']['strength'] == .01
    with pytest.raises(ValueError, match='contract is missing'):
        selected_binding(binding, [('ct', 'unknown', None)])
    with pytest.raises(ValueError, match='Unknown catalog algorithm'):
        Libraries(service.settings).describe('ct', 'fbp', binding=selected)


def test_changed_embedded_contract_fails_replay_before_submission(tmp_path, monkeypatch):
    service, _ = native_fixture(tmp_path, monkeypatch)
    catalog_fixture(service, 'ct')
    study = create_study(service)
    service.submit(study.study_id, RunProposal(run_id='contract-run', seconds=20))
    bundle = tmp_path / 'bundle'
    export_bundle(service, [study.study_id], bundle)
    prepare = service.__class__._prepare_batch

    def drift(self, *args, **kwargs):
        result = prepare(self, *args, **kwargs)
        run = next(iter(result['runs'].values()))
        run.inputs['backend_binding']['catalog_snapshot']['algorithms'][0]['default_parameters']['strength'] = .99
        return result

    monkeypatch.setattr(service.__class__, '_prepare_batch', drift)
    with pytest.raises(ValueError, match='Replay configuration drift'):
        prepare_replay(bundle, tmp_path / 'replay', backend_pythons={'ct': sys.executable})
    assert Store(tmp_path / 'replay').jobs() == []


def workflow_fixture(tmp_path, monkeypatch):
    from cira.domain_flows.service import DomainFlows
    from cira.projects import Projects

    service, _ = native_fixture(tmp_path, monkeypatch, 'usct')
    binding = catalog_fixture(service, 'usct')
    binding['status'] = 'ready'
    Records(service.settings).put('binding', 'usct', binding)
    projects = Projects(service.settings)
    project = projects.open(str(tmp_path), trusted=True)
    session = projects.create_session(project['id'])
    flows = DomainFlows(service)
    draft = flows.draft({'session_id': session['id'], 'library_id': 'usct',
                         'methods': [{'algorithm_id': 'sirt'}]})
    return flows, draft


def test_confirmed_workflow_retains_only_selected_source_contract(tmp_path, monkeypatch):
    flows, draft = workflow_fixture(tmp_path, monkeypatch)
    workflow = flows.confirm(draft['id'], draft['revision'])
    snapshot = workflow['plan']['binding']['catalog_snapshot']
    assert [row['algorithm_id'] for row in snapshot['algorithms']] == ['sirt']
    assert snapshot['source_revision'] == workflow['plan']['binding']['source_revision']
    original = copy.deepcopy(workflow['plan'])
    active = flows.libraries.binding('usct')
    active['catalog_snapshot']['algorithms'][1]['default_parameters']['strength'] = .9
    flows.records.put('binding', 'usct', active)
    assert flows.confirm(draft['id'], draft['revision'])['plan'] == original


@pytest.mark.parametrize('concurrent_change', [False, True])
def test_first_legacy_confirmation_upgrades_contract_without_self_staleness(tmp_path, monkeypatch, concurrent_change):
    from cira.scientific_store import StaleRevision

    flows, draft = workflow_fixture(tmp_path, monkeypatch)
    binding = flows.libraries.binding('usct')
    snapshot = binding.pop('catalog_snapshot')
    binding.pop('catalog_snapshot_id')
    saved = flows.records.put('binding', 'usct', binding)

    def generate(binding):
        if concurrent_change:
            flows.records.put('binding', 'usct', {**saved, 'status': 'needs_verification'})
        return copy.deepcopy(snapshot)

    monkeypatch.setattr('cira.capability_catalog.generate', generate)
    if concurrent_change:
        with pytest.raises(StaleRevision):
            flows.confirm(draft['id'], draft['revision'])
        assert not flows.records.list('workflow')
    else:
        workflow = flows.confirm(draft['id'], draft['revision'])
        assert workflow['status'] == 'ready'
        assert workflow['plan']['binding']['catalog_snapshot']['id'] == snapshot['id']
        assert flows.libraries.binding('usct')['revision'] == saved['revision']
    assert not flows.service.store.jobs()


def test_contract_change_during_confirmation_requires_review(tmp_path, monkeypatch):
    from cira.scientific_store import StaleRevision

    flows, draft = workflow_fixture(tmp_path, monkeypatch)
    freeze = flows.libraries.freeze_binding

    def changed(binding):
        frozen = freeze(binding)
        frozen['catalog_snapshot']['algorithms'][1]['default_parameters']['strength'] = .9
        return frozen

    monkeypatch.setattr(flows.libraries, 'freeze_binding', changed)
    with pytest.raises(StaleRevision, match='Capability contract changed'):
        flows.confirm(draft['id'], draft['revision'])
    assert not flows.records.list('workflow')
    assert not flows.service.store.jobs()


def test_index_only_method_cannot_be_confirmed_as_an_empty_schema(tmp_path, monkeypatch):
    from cira.domain_flows.service import InvalidPlan

    flows, draft = workflow_fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(flows.libraries, 'configuration', lambda *args, **kwargs: {
        'detail_available': False, 'variant': 'straight_ray',
    })
    validation = flows.validate(draft['id'])
    assert not validation['valid']
    assert any('Install or verify' in error['message'] for error in validation['field_errors'])
    with pytest.raises(InvalidPlan):
        flows.confirm(draft['id'], draft['revision'])
