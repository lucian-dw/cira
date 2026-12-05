"""Generated contracts follow frozen sources without turning browsing into execution."""

import json
import sys

import pytest

from cira import capability_catalog
from cira.config import Settings
from cira.libraries import Libraries
from cira.library_installer import install


@pytest.fixture
def libraries(tmp_path):
    settings = Settings(workspace=tmp_path / 'state', data_root=tmp_path / 'data',
                        knowledge_root=tmp_path / 'knowledge')
    settings.workspace.mkdir()
    return Libraries(settings)


def source(root, gain=1):
    package = root / 'inv_framework'
    package.mkdir(parents=True, exist_ok=True)
    (package / '__init__.py').write_text('')
    (package / 'runner.py').write_text('')
    row = {'name': 'attached_solver', 'family': 'fixture', 'geometry_types': ['parallel_2d'],
           'parameters': {'gain': gain}, 'parameter_schema': {'gain': {'type': 'float'}},
           'task_types': ['reconstruction'], 'devices': ['cpu']}
    (package / 'capabilities.py').write_text(
        'def list_capabilities():\n    return ' + repr({'ct': {'algorithms': [row]}}) + '\n')
    return root


def test_install_generates_from_frozen_source_and_selected_interpreter(libraries, tmp_path):
    checkout = source(tmp_path / 'checkout')
    phases = []
    binding = install({
        'library_id': 'ct', 'mode': 'attach', 'source_path': str(checkout),
        'source_export_root': str(libraries.settings.workspace / 'sources/ct'),
        'environment_mode': 'reuse', 'environment_path': str(tmp_path / 'runtime'),
        'python_executable': sys.executable, 'profile': 'base', 'target_device': 'cpu',
        'repository_url': 'fixture', 'adapter_id': 'imaging-lab-v1',
    }, phases.append)
    snapshot = binding['catalog_snapshot']
    assert capability_catalog.matches(snapshot, binding)
    assert snapshot['algorithms'][0]['default_parameters'] == {'gain': 1}
    assert binding['algorithms'] == [{'name': 'attached_solver', 'modality': 'ct',
                                     'geometry_types': ['parallel_2d'], 'algorithm_id': 'attached_solver',
                                     'variants': ['parallel_2d']}]
    assert binding['source_path'] != str(checkout)
    assert phases[-1] == 'generate_catalog'


def test_freeze_refreshes_contract_after_source_change_and_reuses_unchanged(libraries, tmp_path):
    checkout = source(tmp_path / 'checkout')
    binding = {'library_id': 'ct', 'source_path': str(checkout), 'python_executable': sys.executable}
    first = libraries.freeze_binding(binding)
    assert libraries.freeze_binding(first)['catalog_snapshot_id'] == first['catalog_snapshot_id']
    assert len(libraries.records.list('capability_snapshot')) == 1
    source(checkout, gain=2)
    second = libraries.freeze_binding(first)
    assert first['source_revision'] != second['source_revision']
    assert len(libraries.records.list('capability_snapshot')) == 2
    assert libraries.describe('ct', 'attached_solver', binding=first)['default_parameters'] == {'gain': 1}
    assert libraries.describe('ct', 'attached_solver', binding=second)['default_parameters'] == {'gain': 2}


def test_discovery_uses_installed_snapshot_without_seed_membership_or_subprocess(libraries, tmp_path, monkeypatch):
    checkout = source(tmp_path / 'checkout')
    binding = libraries.freeze_binding({'library_id': 'ct', 'source_path': str(checkout),
                                        'python_executable': sys.executable})
    binding.pop('catalog_snapshot')
    libraries.records.put('binding', 'ct', binding)
    monkeypatch.setattr(capability_catalog, 'generate', lambda *a, **k: pytest.fail('Cached metadata must not spawn a process'))
    restarted = Libraries(libraries.settings)
    page = restarted.discover(library_id='ct')
    assert [row['algorithm_id'] for row in page['algorithms']] == ['attached_solver']
    assert page['algorithms'][0]['detail_available']
    assert page['algorithms'][0]['verification_level'] == 'discovered'
    assert page['algorithms'][0]['blockers'] == ['numerical_runtime_not_verified']
    assert restarted.configuration('ct', 'attached_solver')['default_parameters'] == {'gain': 1}
    assert 'config_schema' not in json.dumps(restarted.catalog())


def test_old_ct_source_reports_mri_upgrade_without_importing_or_mutating_it(libraries, tmp_path, monkeypatch):
    checkout = source(tmp_path / 'checkout')
    binding = libraries.freeze_binding({'library_id': 'ct', 'source_path': str(checkout),
                                        'python_executable': sys.executable})
    binding.pop('catalog_snapshot')
    libraries.records.put('binding', 'ct', binding)
    saved = libraries.binding('ct')
    monkeypatch.setattr(capability_catalog, 'generate', lambda *a, **k: pytest.fail('Browsing must use saved metadata'))
    rows = Libraries(libraries.settings).discover(library_id='mri')['algorithms']
    assert rows and all(row['availability'] == 'unsupported_by_active_source' for row in rows)
    assert all(row['detail_available'] is False and row['runnable'] is False for row in rows)
    detail = libraries.describe('mri', 'cg_sense', 'cartesian')
    assert detail['availability'] == 'unsupported_by_active_source'
    assert 'imaging-lab' in detail['next_step']
    assert 'config_schema' not in detail
    assert libraries.binding('ct') == saved


def test_stale_snapshot_is_not_exposed_and_failed_refresh_keeps_previous(libraries, tmp_path, monkeypatch):
    checkout = source(tmp_path / 'checkout')
    binding = libraries.freeze_binding({'library_id': 'ct', 'source_path': str(checkout),
                                        'python_executable': sys.executable})
    previous = libraries.records.get('capability_snapshot', binding['catalog_snapshot_id'])
    stale = {**binding, 'source_revision': 'new-source', 'source_manifest': None}
    stale.pop('catalog_snapshot')
    libraries.records.put('binding', 'ct', stale)
    assert {row['catalog_status'] for row in libraries.catalog(library_id='ct')} == {'stale'}
    assert not any(row['detail_available'] for row in libraries.catalog(library_id='ct'))
    def unavailable(*args, **kwargs):
        raise RuntimeError('selected runtime unavailable')
    monkeypatch.setattr(capability_catalog, 'generate', unavailable)
    with pytest.raises(RuntimeError, match='runtime unavailable'):
        libraries.describe('ct', 'attached_solver')
    assert libraries.records.get('capability_snapshot', binding['catalog_snapshot_id']) == previous
    with pytest.raises(ValueError, match='does not match'):
        libraries.describe('ct', 'attached_solver', binding={**binding, 'source_revision': 'wrong'})


def test_required_user_parameters_need_no_default_but_invalid_defaults_are_rejected(libraries, tmp_path):
    from jsonschema.exceptions import ValidationError

    checkout = source(tmp_path / 'checkout')
    row = {'name': 'needs_regularization', 'geometry_types': ['parallel_2d'], 'parameters': {},
           'parameter_schema': {'lambda': {'type': 'float', 'required': True, 'minimum': 0}},
           'devices': ['cpu']}
    capabilities = checkout / 'inv_framework/capabilities.py'
    capabilities.write_text('def list_capabilities():\n    return ' + repr({'ct': {'algorithms': [row]}}) + '\n')
    binding = {'library_id': 'ct', 'source_path': str(checkout), 'python_executable': sys.executable}
    frozen = libraries.freeze_binding(binding)
    description = libraries.describe('ct', 'needs_regularization', binding=frozen)
    assert description['config_schema']['required'] == ['lambda']
    assert description['default_parameters'] == {}
    with pytest.raises(ValidationError, match='required property'):
        capability_catalog.Draft202012Validator(description['config_schema']).validate({})

    row['parameters'] = {'lambda': -1}
    capabilities.write_text('def list_capabilities():\n    return ' + repr({'ct': {'algorithms': [row]}}) + '\n')
    with pytest.raises(ValidationError, match='less than the minimum'):
        libraries.freeze_binding(binding)
    assert len(libraries.records.list('capability_snapshot')) == 1


def test_lazy_generation_cannot_replace_a_newer_active_binding(libraries, tmp_path, monkeypatch):
    from cira.library_installer import export_source
    from cira.scientific_store import StaleRevision

    checkout = source(tmp_path / 'checkout')
    exported, revision, manifest = export_source(checkout, tmp_path / 'exports', 'ct')
    old = libraries.records.put('binding', 'ct', {
        'library_id': 'ct', 'source_path': str(exported), 'source_checkout': str(checkout),
        'source_revision': revision, 'python_executable': sys.executable,
        'source_manifest': {'sha256': manifest['sha256']},
    })
    snapshot = capability_catalog.generate(old)
    new = {**old, 'source_path': '/new/approved/source', 'source_revision': 'new-approved-source',
           'source_checkout': '/new/approved/checkout'}

    def concurrent_attach(binding):
        assert binding['source_revision'] == old['source_revision']
        libraries.records.put('binding', 'ct', new)
        return snapshot

    monkeypatch.setattr(capability_catalog, 'generate', concurrent_attach)
    with pytest.raises(StaleRevision):
        libraries.describe('ct', 'attached_solver')
    active = libraries.binding('ct')
    assert active['source_path'] == new['source_path']
    assert active['source_revision'] == new['source_revision']
    assert active['revision'] == old['revision'] + 1
    assert libraries.records.get('capability_snapshot', snapshot['id'])['source_revision'] == old['source_revision']


@pytest.mark.parametrize('provided', [False, True])
def test_legacy_ct_catalog_reuses_one_discovery_result(tmp_path, monkeypatch, provided):
    from cira.backends.adapters import Benchlab

    (tmp_path / 'inv_framework').mkdir()
    (tmp_path / 'inv_framework/ct_runtime.py').touch()
    backend = Benchlab(tmp_path, 'ct')
    records = [{'name': name, 'geometry_types': ['parallel_2d', 'fan_2d'],
                'parameters': [{'name': 'gain', 'type': 'float', 'default': 1}]}
               for name in ('first', 'second')]
    calls = []

    def query(args, **kwargs):
        calls.append(args)
        return records

    backend.query = query
    monkeypatch.setattr(capability_catalog, 'Benchlab', lambda *args, **kwargs: backend)
    snapshot = capability_catalog.generate(
        {'library_id': 'ct', 'source_path': str(tmp_path), 'source_revision': 'fixture',
         'python_executable': sys.executable}, native_algorithms=records if provided else None)
    assert calls == ([] if provided else [['list-solvers', '--json']])
    assert [(row['algorithm_id'], row['variant']) for row in snapshot['algorithms']] == [
        (record['name'], variant) for record in records for variant in record['geometry_types']]
    assert all(row['default_parameters'] == {'gain': 1} for row in snapshot['algorithms'])


@pytest.mark.parametrize('shape', [
    {'modality': 'mri', 'sampling': ['cartesian']},
    {'modality': 'deconvolution', 'boundaries': ['periodic']},
    {'modality': 'ct', 'geometry_types': ['parallel_2d']},
    {'variants': [{'id': 'straight_ray', 'selectors': {'model': 'straight'}}]},
    {'variant': 'straight_ray', 'supported_physics_models': ['straight_ray']},
])
def test_compact_receipts_preserve_runtime_discovery_evidence(shape):
    import copy

    raw = {'name': 'fixture', **shape, 'implemented': True, 'dependency_installed': False,
           'runnable': None, 'runtime_status': {'state': 'pending', 'reasons': ['missing runtime']},
           'dependencies': ['native-runtime'], 'parameter_schema': {'gain': {'type': 'float'}},
           'parameters': {'gain': 1}, 'default_parameters': {'gain': 1}}
    previous = {**raw, 'algorithm_id': raw['name'],
                'variants': raw.get('variants', raw.get('geometry_types', raw.get('sampling', raw.get('boundaries', []))))}
    unchanged = copy.deepcopy(raw)
    receipt = capability_catalog.discovery_receipt(raw)
    library = raw.get('modality', 'usct')
    variants = receipt['variants'] or receipt.get('supported_physics_models', [])
    first = variants[0]
    variant = first['id'] if isinstance(first, dict) else first
    item = {'library_id': library, 'algorithm_id': 'fixture', 'variant': variant}
    binding = {'library_id': capability_catalog.provider_id(library), 'checked_at': 123}
    assert Libraries.discovery_status(item, {**binding, 'algorithms': [receipt]}) == \
        Libraries.discovery_status(item, {**binding, 'algorithms': [previous]})
    assert raw == unchanged
    assert not {'parameter_schema', 'parameters', 'default_parameters'} & receipt.keys()


@pytest.mark.parametrize('binding,snapshot,status', [
    (None, None, 'index_only'),
    ({'source_revision': 'source'}, None, 'missing'),
    ({'source_revision': 'source', 'catalog_snapshot_id': 'old'}, None, 'stale'),
    ({'source_revision': 'source'}, {'id': 'snapshot'}, 'ready'),
])
def test_catalog_metadata_keeps_availability_states_distinct(binding, snapshot, status):
    value = capability_catalog.catalog_metadata(binding, snapshot, 'release')
    assert value == {
        'catalog_status': status, 'detail_available': bool(snapshot),
        'catalog_revision': 'snapshot' if snapshot else 'release',
        'catalog_snapshot_id': 'snapshot' if snapshot else None,
        'source_revision': (binding or {}).get('source_revision'),
        'source': 'generated_snapshot' if snapshot else 'release_index',
    }


def test_usct_configuration_uses_one_binding_during_concurrent_attach(libraries, monkeypatch):
    old = libraries.records.put("binding", "usct", {
        "library_id": "usct", "source_revision": "old", "source_path": "/old",
        "python_executable": sys.executable,
    })
    snapshot = {"id": "old-catalog", "algorithms": [{
        "library_id": "usct", "algorithm_id": "solver", "variant": "test",
        "default_parameters": {"gain": 1}, "config_schema": {},
    }]}

    discovery_status = libraries.discovery_status

    def attach_during_description(item, binding):
        assert binding["source_revision"] == old["source_revision"]
        libraries.records.put("binding", "usct", {
            **old, "source_revision": "new", "source_path": "/new",
        })
        return discovery_status(item, binding)

    class Backend:
        def __init__(self, path, library, *, python_executable):
            assert path == old["source_path"]

        def parameter_schema(self, algorithm, parameters):
            assert algorithm == "solver" and parameters == {"gain": 1, "size": 4}
            return {"type": "object"}

    monkeypatch.setattr(libraries, "snapshot", lambda binding: snapshot)
    monkeypatch.setattr(libraries, "discovery_status", attach_during_description)
    monkeypatch.setattr("cira.libraries.Benchlab", Backend)
    result = libraries.configuration("usct", "solver", parameters={"size": 4})

    assert result["source_revision"] == "old"
    assert result["config_schema"] == {"type": "object"}
    assert libraries.binding("usct")["source_revision"] == "new"
