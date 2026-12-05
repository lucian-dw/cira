"""The official imaging-lab CT upgrade keeps native and deployment contracts separate."""
import json
import os
from pathlib import Path
from types import SimpleNamespace

import h5py
import numpy as np
import pytest
import yaml
from jsonschema import ValidationError, validate

from cira.backends.adapters import Benchlab
from cira.backends.imaging import description, request
from cira.backends.model_resources import resolve_resources, stage_config
from cira.backends.staging import stage_case
from cira.config import write_json
from cira.experiments.native import resolve_native
from native_fixtures import ct_fixture, native_settings, protocol, run_spec


def test_nested_schedule_contract_retains_shape_nullability_and_bounds():
    desc = description('ct', {'name': 'budgeted_dps', 'geometry_types': ['parallel_2d'],
        'parameter_specs': [{'name': 'schedule_actions', 'type': 'subset_schedule', 'nullable': True},
                            {'name': 'key_indices', 'type': 'int_array', 'nullable': True}]})
    schema = desc['config_schema']
    validate({'schedule_actions': [[0, 2], [1]], 'key_indices': None}, schema)
    for invalid in ([], [[]], [[-1]], [[True]], [0, 1], '[[0]]'):
        with pytest.raises(ValidationError):
            validate({'schedule_actions': invalid}, schema)
    assert 'Experimental' in desc['description']


def test_staging_and_execution_request_preserve_explicit_industrial_physics(tmp_path):
    case = ct_fixture(tmp_path)
    path = Path(case['source']).parent / 'case/case.json'
    metadata = json.loads(path.read_text())
    geometry = {'center': 2., 'voxel_size': 0.1, 'det_pixel': 0.2, 'det_offset_u': .3,
                'vectors': [[1, 2]], 'window': [-1, 1], 'detector_mask': [1, 0, 1, 1]}
    metadata['geometry'].update(geometry)
    metadata['execution'] = {'backend': 'nasn', 'model_parameters': {'image_scale': .25, 'image_offset': 2., 'private': 9}}
    metadata['measurement'] = {'kind': 'line_integral', 'observation_model': 'line_integral', 'private': 8}
    write_json(path, metadata)
    public = stage_case(case, tmp_path / 'public', tmp_path)
    staged = json.loads((public.parent / 'case/case.json').read_text())
    assert all(staged['geometry'][key] == value for key, value in geometry.items())
    assert 'private_inclusion_radius' not in staged['geometry']
    assert staged['execution'] == {'backend': 'nasn', 'model_parameters': {'image_scale': .25, 'image_offset': 2.}}
    backend = SimpleNamespace(modality='ct')
    assert request(backend, 'dip', public, {'parameters': {}}, 'cuda')['backend'] == 'nasn'
    with h5py.File(public.parent / 'case/arrays.h5') as data:
        assert not data['truth/x'][()].any()
        assert np.all(data['measurement/y_clean'][()] == 2)
    case['numerical_backend'] = 'astra'
    public = stage_case(case, tmp_path / 'override', tmp_path)
    assert request(backend, 'dip', public, {'parameters': {}}, 'cuda')['backend'] == 'astra'


@pytest.mark.parametrize('algorithm,budget', [('dip', 'num_iterations'), ('inr', 'num_iterations'),
    ('dmplug', 'epochs'), *[(name, 'num_inference_steps') for name in
    ('dps', 'mcg', 'pgdm', 'ddim_dds', 'reddiff', 'hybridreg', 'psld', 'resample',
     'diffstategrad', 'pmf_dds', 'pmf_lora_dds', 'budgeted_dps')]])
def test_outer_budget_and_imported_scaling_have_independent_origins(tmp_path, monkeypatch, algorithm, budget):
    case = ct_fixture(tmp_path)
    path = Path(case['source']).parent / 'case/case.json'
    metadata = json.loads(path.read_text())
    metadata['execution'] = {'model_parameters': {'image_scale': .01, 'image_offset': -.5}}
    write_json(path, metadata)
    case.update(evaluation=protocol().model_dump(), run_controls={'max_iterations': 2},
                parameter_origins={'image_scale': 'native_default', 'image_offset': 'user_override'})
    settings = native_settings(tmp_path, cases={'test': case}, backend_roots={'ct': tmp_path})
    settings.workspace.mkdir()
    run = run_spec(tmp_path, case)
    run.algorithm = algorithm
    run.parameters = {'image_scale': 1., 'image_offset': 3., 'cg_inner': 7}
    desc = {'variant': 'parallel_2d', 'parameter_names': [budget, 'seed', 'image_scale', 'image_offset', 'cg_inner'],
            'compute_budget': {'native_parameter': budget}}
    class Backend:
        def describe_algorithm(self, *_):
            return SimpleNamespace(model_dump=lambda: desc)
        def resolve_config(self, algorithm, params, *args):
            return {'parameters': params}, 'parallel_2d'
    monkeypatch.setattr('cira.experiments.native.native_backend', lambda *_: Backend())
    study = SimpleNamespace(evaluation=protocol(), policy=SimpleNamespace(parameters={}))
    resolve_native(settings, study, run)
    assert run.native_config['parameters'] == {'image_scale': .01, 'image_offset': 3., 'cg_inner': 7, budget: 2, 'seed': 0}
    assert budget not in run.parameters
    origins = run.inputs['parameter_resolution']['origin_by_field']
    assert origins['image_scale'] == 'imported_case'
    assert origins['image_offset'] == 'user_override'
    assert origins[budget] == 'run_control'


def test_local_models_are_staged_and_mutation_is_rejected(tmp_path):
    weights = tmp_path / 'local/unet'
    weights.mkdir(parents=True)
    (weights / 'config.json').write_text('{}')
    (weights / 'model.safetensors').write_bytes(b'test resource; not a model')
    case = {'model_resources': resolve_resources({}, {'weights': 'local'}, tmp_path)}
    config = tmp_path / 'algorithm.yaml'
    config.write_text(yaml.safe_dump({'parameters': {'weights': 'local'}}))
    public = tmp_path / 'public/catalog.json'
    public.parent.mkdir()
    copied = stage_config(case, config, public, tmp_path)
    selected = Path(yaml.safe_load(copied.read_text())['parameters']['weights'])
    assert selected == public.parent / 'models/weights'
    assert (selected / 'unet/model.safetensors').read_bytes().startswith(b'test resource')
    (weights / 'config.json').write_text('{"changed":true}')
    with pytest.raises(ValueError, match='changed since preparation'):
        stage_config(case, config, public, tmp_path)
    with pytest.raises(ValueError, match='inside data_root'):
        resolve_resources({}, {'weights': '/etc'}, tmp_path)


def test_pmf_adjacent_config_is_an_identified_input(tmp_path):
    model = tmp_path / 'model.safetensors'
    model.write_bytes(b'local test')
    model.with_suffix('.json').write_text('{}')
    resources = resolve_resources({}, {'weights': model.name}, tmp_path)
    assert len(resources['weights']['files']) == 2
    model.with_suffix('.json').unlink()
    from cira.backends.model_resources import stage_resources
    with pytest.raises(ValueError, match='changed since preparation'):
        stage_resources(resources, tmp_path / 'copied')


@pytest.fixture
def upstream():
    source, python = os.getenv('IMAGING_LAB_SOURCE'), os.getenv('IMAGING_LAB_PYTHON')
    if not source or not python:
        pytest.skip('Set IMAGING_LAB_SOURCE and IMAGING_LAB_PYTHON for real upstream acceptance')
    return Benchlab(source, 'ct', python_executable=python)


def test_real_upstream_discovery_all_15_methods(upstream):
    from cira.backends.imaging import records
    rows = {row['name']: row for row in records(upstream)}
    expected = {'dip', 'inr', 'dmplug', 'dps', 'mcg', 'pgdm', 'ddim_dds', 'reddiff', 'hybridreg',
                'psld', 'resample', 'diffstategrad', 'pmf_dds', 'pmf_lora_dds', 'budgeted_dps'}
    assert len(rows) == 33 and expected <= rows.keys()
    for name in expected:
        desc = description('ct', rows[name])
        budget = desc['compute_budget']['native_parameter']
        assert budget == ('epochs' if name == 'dmplug' else 'num_iterations' if name in {'dip', 'inr'} else 'num_inference_steps')
        assert budget not in desc['config_schema']['properties']


def test_real_upstream_source_import_preserves_private_truth_and_scaling(upstream, tmp_path):
    np.savez(tmp_path / 'toy.npz', image=np.ones((8, 8), np.float32),
             sinogram=np.ones((4, 8), np.float32), theta=np.arange(4), operator='torch',
             image_scale=.01, image_offset=-.5, center=4., det_mask=np.ones((4, 8)))
    result = upstream.import_ct_source(tmp_path / 'toy.npz', tmp_path / 'imported', 'toy')
    assert result['numerical_backend'] == 'torch'
    metadata = json.loads((tmp_path / 'imported/toy/case.json').read_text())
    assert metadata['execution']['model_parameters'] == {'image_scale': .01, 'image_offset': -.5}
    with h5py.File(tmp_path / 'imported/toy/arrays.h5') as data:
        assert np.all(data['truth/x'][()] == 1)


@pytest.mark.parametrize('algorithm', ['dip', 'inr', 'dps'])
def test_real_cpu_run_uses_owned_preflight_staging_and_evaluation(upstream, tmp_path, algorithm):
    from cira.experiments.native import execute, preflight
    from cira.library_installer import export_source
    source, _, _ = export_source(upstream.root, tmp_path / 'sources', 'ct')
    case = ct_fixture(tmp_path, size=64)
    manifest = Path(case['source']).parent / 'case/case.json'
    metadata = json.loads(manifest.read_text())
    metadata['geometry'].update(range_shape=[1, 4, 64], detector_count=64,
                                angles_rad=[0., .7, 1.4, 2.1])
    metadata['ground_truth']['unit'] = 'normalized_inverse_length'
    write_json(manifest, metadata)
    arrays = manifest.parent / 'arrays.h5'
    with h5py.File(arrays, 'a') as data:
        for key in ('measurement/y_observed', 'measurement/y_clean'):
            del data[key]
            data[key] = np.ones((1, 1, 4, 64), np.float32)
    case.update(evaluation=protocol().model_dump(), run_controls={'max_iterations': 1})
    settings = native_settings(tmp_path, cases={'test': case}, backend_roots={'ct': source},
                               backend_pythons={'ct': upstream.interpreter()},
                               execution='local-trusted', source_layout='export')
    settings.workspace.mkdir()
    run = run_spec(tmp_path, case)
    run.algorithm = algorithm
    run.seconds = 60
    run.parameters = {'input_channels': 2} if algorithm == 'dip' else {'hidden_features': 8, 'hidden_layers': 1}
    if algorithm == 'dps':
        weights = tmp_path / 'generated-test-model'
        upstream.query([str(weights)], probe="""
import json, sys, torch, safetensors.torch
from diffusers import UNet2DModel, DDPMScheduler
torch.manual_seed(0)
model = UNet2DModel(sample_size=64, in_channels=1, out_channels=1, layers_per_block=1,
                   block_out_channels=(8,), down_block_types=('DownBlock2D',),
                   up_block_types=('UpBlock2D',), norm_num_groups=4)
model.save_pretrained(sys.argv[1] + '/unet')
DDPMScheduler(prediction_type='epsilon', clip_sample=False).save_pretrained(sys.argv[1] + '/scheduler')
print(json.dumps({'fixture': 'randomly initialized; interface acceptance only'}))
""")
        run.parameters = {'weights': weights.name}
    study = SimpleNamespace(evaluation=protocol(), policy=SimpleNamespace(parameters={}))
    resolve_native(settings, study, run)
    config = Path(run.output_dir) / 'algorithm.yaml'
    config.write_text(yaml.safe_dump(run.native_config))
    report = preflight(settings, study, run)
    assert report['readiness'] == 'validated_pending_execution'
    result = execute(settings, run)
    assert result.status == 'completed', result.error
    assert result.stop_reason == 'fixed_budget_completed'
    assert result.evaluation_status == 'valid'
    stopping = result.validation['numerical_stopping']
    assert stopping['actual_iterations'] == 1
    assert stopping['converged'] is False
    assert result.validation['native_image_metrics'] == 'excluded_from_scientific_evidence'
    assert 'trajectory' not in result.artifacts
    with h5py.File(Path(run.output_dir) / 'numeric/staging/case/arrays.h5') as data:
        assert not data['truth/x'][()].any()
