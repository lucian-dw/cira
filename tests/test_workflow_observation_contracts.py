"""Regressions from the native CT/USCT acceptance sessions (INV-001/002/003/007)."""
import pytest
from cira.config import Settings
from cira.experiments.service import ExperimentService
from cira.projects import Projects
from cira.domain_flows.service import DomainFlows


@pytest.fixture
def flows(tmp_path):
    settings = Settings(workspace=tmp_path/'state', data_root=tmp_path/'data',
                        knowledge_root=tmp_path/'knowledge', project_roots=[tmp_path])
    service = ExperimentService(settings)
    projects = Projects(settings)
    project = projects.open(str(tmp_path), trusted=True)
    sid = projects.create_session(project['id'])['id']
    return DomainFlows(service), sid


def test_ct_draft_uses_ct_defaults_without_rewriting_explicit_observations(flows):
    service, sid = flows
    row = service.draft({'session_id':sid, 'library_id':'ct'})
    assert row['dataset']['kind'] == 'ct_case'
    assert row['observation']['strategy'] == 'existing'
    assert row['observation']['domain'] == 'line_integral'
    assert row['methods'][0]['algorithm_id'] == 'fbp'
    bad = service.draft({'session_id':sid, 'library_id':'ct',
                         'observation':{'strategy':'surrogate_tof','domain':'features'}})
    assert bad['observation']['domain'] == 'features'
    errors = service.validate(bad['id'])['field_errors']
    assert any(e['field']=='observation.domain' for e in errors)
    assert any(e['field']=='observation.strategy' for e in errors)
    assert not service.records.list('workflow')


def test_ct_legacy_case_label_maps_to_ct_case_without_changing_asset(flows):
    service, sid = flows
    row = service.draft({'session_id':sid,'library_id':'ct',
                         'dataset':{'kind':'case','asset_id':'registered-id'}})
    assert row['dataset']['kind']=='ct_case'
    assert row['dataset']['asset_id']=='registered-id'


def test_omitted_budget_covers_matrix_but_explicit_budget_is_never_increased(flows):
    service, sid = flows
    spec={'session_id':sid,'methods':[{'algorithm_id':'straight_cgls'}]*3,
          'seeds':[0,1], 'preparation_seconds':60, 'per_run_seconds':400}
    row=service.draft(spec)
    assert row['total_seconds']==2460
    small=service.draft({**spec,'total_seconds':100})
    assert small['total_seconds']==100
    assert any(e['field']=='total_seconds' for e in service.validate(small['id'])['field_errors'])


def test_ct_public_data_range_is_optional_and_never_a_required_solver_bound(flows,tmp_path):
    from cira.config import write_json
    service,sid=flows
    root=tmp_path/'data';(root/'case').mkdir(parents=True)
    write_json(root/'catalog.json',{'cases':[{'case_id':'ct','path':'case'}]})
    write_json(root/'case/case.json',{})
    asset=service.records.put('dataset','ct-asset',{'source_path':str(root/'catalog.json'),'kind':'ct_case','library_id':'ct','visibility':'synthetic_public'})
    spec={'session_id':sid,'library_id':'ct','dataset':{'kind':'ct_case','asset_id':asset['id']}}
    draft=service.draft(spec)
    assert not any(e['field']=='dataset.public_image_bounds' for e in service.validate(draft['id'])['field_errors'])
    spec['dataset']['public_image_bounds']=[1,0]
    draft=service.draft(spec)
    assert any(e['field']=='dataset.public_image_bounds' for e in service.validate(draft['id'])['field_errors'])


def test_ct_closed_form_controls_are_removed_from_compiled_plan(flows, monkeypatch):
    service, sid = flows
    monkeypatch.setattr(service.libraries, 'configuration', lambda *_: {
        'variant': 'parallel_2d', 'iteration_unit': 'closed_form_reconstruction',
        'config_schema': {'type': 'object', 'properties': {}},
    })
    draft = service.draft({'session_id': sid, 'library_id': 'ct',
                          'methods': [{'algorithm_id': 'fbp', 'run_controls': {'max_iterations': 20}}]})
    checked = service.validate(draft['id'])
    assert checked['plan']['methods'][0]['run_controls'] == {}
    assert draft['methods'][0]['run_controls']['max_iterations'] == 20


def test_workflow_aliases_precede_defaults_and_required_fields_fail_clearly(flows, monkeypatch):
    service, sid = flows
    monkeypatch.setattr(service.libraries, 'configuration', lambda *_: {
        'variant': 'parallel_2d', 'parameter_aliases': {'reg_strength': 'strength'},
        'default_parameters': {'strength': .01},
        'config_schema': {
            'type': 'object', 'required': ['epsilon_source'],
            'properties': {'strength': {'type': 'number', 'exclusiveMinimum': 0},
                           'epsilon_source': {'type': 'string'}},
        },
    })
    draft = service.draft({'session_id': sid, 'library_id': 'ct', 'methods': [{
        'algorithm_id': 'tikhonov', 'parameters': {'reg_strength': .002},
    }]})
    checked = service.validate(draft['id'])
    method = checked['plan']['methods'][0]
    assert method['parameters'] == {'strength': .002}
    assert method['origin_by_field']['strength'] == 'user_override'
    assert any(error['field'] == 'methods.0.parameters' and 'epsilon_source' in error['message']
               for error in checked['field_errors'])


def test_scientific_tool_accepts_native_alias_and_returns_configuration_gaps(flows, monkeypatch):
    from cira.agent.workspace_tools import workspace_registry
    from cira.libraries import Libraries

    service, sid = flows
    monkeypatch.setattr(Libraries, 'configuration', lambda *_: {
        'variant': 'parallel_2d', 'parameter_aliases': {'reg_strength': 'strength'},
        'default_parameters': {'strength': .01},
        'config_schema': {'type': 'object', 'properties': {'strength': {'type': 'number'}}},
    })
    service.projects.start_task(sid, 'Inspect CT configuration')
    tool = workspace_registry(service.service, sid).snapshot()['propose_scientific_workflow']
    result = tool.handler(spec={'library_id': 'ct', 'methods': [{
        'algorithm_id': 'tikhonov', 'parameters': {'reg_strength': .002},
    }]})
    saved = service.records.get('draft', result['draft_id'])
    assert saved['methods'][0]['parameters'] == {'strength': .002}
    assert result['status'] == 'waiting_for_configuration'
    assert not result['configuration_check']['valid']
    assert any(error['field'] == 'dataset.asset_id'
               for error in result['configuration_check']['field_errors'])
    assert not service.records.list('workflow')
    assert not service.service.store.jobs()


@pytest.mark.parametrize('declaration', ['source', 'case'])
def test_ct_staging_rejects_explicit_count_data_before_relabeling(tmp_path, declaration):
    import json
    from pathlib import Path
    from native_fixtures import ct_fixture
    from cira.backends.staging import stage_case

    case = ct_fixture(tmp_path)
    if declaration == 'source':
        metadata_path = Path(case['source']).parent / 'case/case.json'
        metadata = json.loads(metadata_path.read_text())
        metadata['measurement'] = {'kind': 'poisson_counts'}
        metadata_path.write_text(json.dumps(metadata))
    else:
        case['problem']['observation'] = {'domain': 'poisson_counts'}
    destination = tmp_path / 'public'
    with pytest.raises(ValueError, match='line_integral observations'):
        stage_case(case, destination, tmp_path)
    assert not destination.exists()


def test_usct_switch_to_born_rejects_existing_tof_without_reinterpreting_it(flows, monkeypatch):
    service, sid = flows
    monkeypatch.setattr(service.libraries, 'configuration', lambda *_: {
        'variant': 'full_green_fixed', 'required_observation_domains': ['frequency'],
        'config_schema': {'type': 'object', 'properties': {}},
    })
    import h5py

    path = service.settings.data_root / 'tof.h5'
    path.parent.mkdir(exist_ok=True)
    with h5py.File(path, 'w') as handle:
        handle.create_group('measurement').attrs['domain'] = 'features'
    asset = service.records.put('dataset', 'tof-asset', {
        'source_path': str(path), 'library_id': 'usct', 'kind': 'case',
        'visibility': 'synthetic_public',
    })
    draft = service.draft({
        'session_id': sid, 'library_id': 'usct',
        'dataset': {'kind': 'case', 'asset_id': asset['id']},
        'observation': {'strategy': 'existing', 'domain': 'frequency'},
        'methods': [{'algorithm_id': 'born'}],
    })
    checked = service.validate(draft['id'])
    assert checked['plan']['observation']['domain'] == 'frequency'
    assert any(error['field'] == 'methods.0.observation'
               and 'features' in error['message'] and 'frequency' in error['message']
               for error in checked['field_errors'])
    assert not service.records.list('workflow')
