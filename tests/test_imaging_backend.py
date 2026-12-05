"""Shared installation identity and public imaging-lab contract regressions."""
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from cira.backends.adapters import Benchlab
from cira.backends.imaging import description, provider_id
from cira.config import Settings
from cira.libraries import Libraries, seed
from cira.library_installer import export_source, verify_source_snapshot


def settings(tmp_path):
    value = Settings(workspace=tmp_path / 'state', data_root=tmp_path / 'data',
                     knowledge_root=tmp_path / 'knowledge')
    value.workspace.mkdir()
    return value


def test_imaging_domains_share_one_binding_and_install_recipe(tmp_path):
    value = settings(tmp_path)
    libs = Libraries(value)
    binding = libs.records.put('binding', 'ct', {
        'library_id': 'ct', 'source_path': str(tmp_path),
        'python_executable': '/example/python', 'status': 'ready',
        'algorithms': [{'name': 'admm', 'modality': 'mri', 'variants': ['cartesian']}],
    })
    for domain in ('ct', 'mri', 'deconvolution'):
        assert provider_id(domain) == 'ct'
        assert libs.binding(domain) == binding
    mri = next(r for r in libs.catalog(library_id='mri') if r['algorithm_id'] == 'admm')
    deconv = next(r for r in libs.catalog(library_id='deconvolution') if r['algorithm_id'] == 'admm')
    assert mri['native_algorithm_found'] and mri['native_variant_found']
    assert not deconv['native_algorithm_found']
    plan = libs.plan('mri', mode='attach', source_path=str(tmp_path), python_executable='/example/python')
    assert plan['library_id'] == 'ct'
    assert plan['repository_url'] == 'https://github.com/apricity093/imaging-lab.git'
    assert set(seed()['libraries']) == {'ct', 'usct', 'fttt', 'eit'}


def test_frozen_imaging_source_keeps_packaged_configs_and_not_data(tmp_path):
    source = tmp_path / 'checkout'
    for name in ('inv_framework/__init__.py', 'configs/__init__.py',
                 'configs/algorithms/fbp.yaml', 'configs/mri/algorithms/cg_sense.yaml',
                 'configs/deconvolution/algorithms/wiener_hunt.yaml',
                 'THIRD_PARTY_NOTICES.md', 'data/private.npy'):
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('fixture\n')
    export, _, manifest = export_source(source, tmp_path / 'exports', 'ct')
    paths = {row['path'] for row in manifest['files']}
    assert 'configs/__init__.py' in paths
    assert 'configs/mri/algorithms/cg_sense.yaml' in paths
    assert 'configs/deconvolution/algorithms/wiener_hunt.yaml' in paths
    assert 'THIRD_PARTY_NOTICES.md' in paths
    assert not (export / 'data').exists()
    (export / 'configs/algorithms/fbp.yaml').write_text('changed')
    with pytest.raises(ValueError, match='integrity'):
        verify_source_snapshot(export)


def test_native_description_preserves_uncertainty_and_separates_outer_budget():
    record = {
        'name': 'fixture', 'sampling': ['cartesian'], 'parameters': {'max_iter': 20, 'tolerance': 1e-5},
        'parameter_schema': {'max_iter': {'type': 'int', 'minimum': 1},
                             'tolerance': {'type': 'float', 'minimum': 0}},
        'controls': {'native': {'iteration_parameter': 'max_iter', 'iteration_scope': 'outer iterations'}},
        'task_types': ['reconstruction'], 'outputs': ['reconstruction'],
        'implemented': True, 'dependency_installed': True, 'runnable': None,
        'runtime_status': {'state': 'pending', 'unresolved_conditions': ['array validation']},
    }
    value = description('mri', record)
    assert value['runnable'] is None
    assert value['runtime_status']['state'] == 'pending'
    assert value['compute_budget']['native_parameter'] == 'max_iter'
    assert 'max_iter' not in value['config_schema']['properties']
    assert 'max_iter' not in value['default_parameters']
    assert value['controls'] == record['controls']


def test_mri_uses_shared_interpreter_and_public_runner(tmp_path):
    source = tmp_path / 'source'
    (source / 'inv_framework').mkdir(parents=True)
    for name in ('runner.py', 'capabilities.py'):
        (source / 'inv_framework' / name).touch()
    value = settings(tmp_path)
    value.backend_pythons['ct'] = '/shared/imaging/python'
    calls = []
    backend = Benchlab(source, 'mri', settings=value,
                       command_runner=lambda argv, **kw: calls.append((argv, kw)) or SimpleNamespace(returncode=0))
    run = SimpleNamespace(output_dir=tmp_path / 'run', algorithm_id='zero_filled', algorithm='zero_filled',
                          inputs={'device': 'cpu'}, seconds=30)
    output = backend.run(run, tmp_path / 'request.json', tmp_path / 'algorithm.yaml')
    argv, options = calls[0]
    assert argv[0] == '/shared/imaging/python'
    assert 'from inv_framework.runner import run_experiment' in argv[2]
    assert 'ct_runtime' not in argv[2]
    assert options['env']['PYTHONPATH'].split(os.pathsep)[0] == str(source)
    assert output['result_file'].name == 'result.json'
    assert output['reconstruction'].suffix == '.npy'


def test_native_diagnostics_keep_ct_residuals_and_mri_history(tmp_path):
    from cira.config import write_json
    from cira.experiments.native import collect_diagnostics
    from cira.models import RunResult
    output = tmp_path / 'numeric/backend'
    output.mkdir(parents=True)
    run = SimpleNamespace(backend='ct', output_dir=tmp_path,
                          inputs={'run_controls': {'max_iterations': 5}})
    write_json(output / 'result.json', {
        'status': 'success', 'iterations': 3, 'converged': True, 'stopping_reason': 'converged',
        'diagnostics': {'final_residual': 0.2, 'final_objective': 1.5,
                        'iterations_requested': 5, 'convergence': {'reason_code': 'tolerance'}},
    })
    result = RunResult(run_id='fixture', status='completed')
    collect_diagnostics(run, output / 'reconstruction.npy', result)
    assert result.validation['observation_diagnostics']['statistics']['final_residual'] == 0.2
    assert result.validation['numerical_stopping']['requested_iterations'] == 5
    assert result.validation['numerical_stopping']['convergence']['reason_code'] == 'tolerance'
    run.backend = 'mri'
    write_json(output / 'result.json', {'iterations': 2, 'stopping_reason': 'converged',
        'diagnostics': {'normal_residual': 0.01, 'data_residual': 0.2, 'residual_history': [1., 0.1, 0.01]}})
    collect_diagnostics(run, output / 'reconstruction.npy', result)
    curve = json.loads(Path(result.artifacts['curve']).read_text())
    assert curve['residual'] == [1., 0.1, 0.01]
    assert curve['semantics'] == 'normal_equation_residual'
    assert result.validation['observation_diagnostics']['statistics']['data_residual'] == 0.2
    write_json(output / 'result.json', {'iterations': 1, 'stopping_reason': 'max_iterations',
        'diagnostics': {'residual_history': [{'primal_residual': 0.3, 'dual_residual': 0.4}]}})
    collect_diagnostics(run, output / 'reconstruction.npy', result)
    trace = json.loads(Path(result.artifacts['trajectory']).read_text())['records']
    assert trace == [{'iteration': 1, 'primal_residual': 0.3, 'dual_residual': 0.4}]


def test_imaging_bundle_copies_selected_references_byte_for_byte(tmp_path):
    from cira.bundle import _copy_case
    from cira.provenance import file_identity
    source = tmp_path / 'source'
    source.mkdir()
    import numpy as np
    np.savez(source / 'arrays.npz', observation=np.ones((8, 8)), psf=np.ones((1, 1)), reference=np.ones((8, 8)))
    request = {'modality': 'deconvolution',
        'inputs': {key: {'path': 'arrays.npz', 'key': key} for key in ('observation', 'psf')},
        'model': {'axes': ['y', 'x'], 'boundary': 'periodic', 'psf_origin': [0, 0]},
        'evaluation': {'reference': {'path': 'arrays.npz', 'key': 'reference'}, 'data_range': 1.0}}
    path = source / 'request.json'
    path.write_text(json.dumps(request))
    target = tmp_path / 'copied'
    settings = SimpleNamespace(input_path=lambda p: Path(p))
    assert _copy_case(settings, {'source': str(path)}, 'deconvolution', target) == 'request.json'
    for name in ('request.json', 'arrays.npz'):
        assert file_identity(source / name)['content_id'] == file_identity(target / name)['content_id']
    request['inputs']['observation']['path'] = str(source / 'arrays.npz')
    path.write_text(json.dumps(request))
    with pytest.raises(ValueError, match='relative array references'):
        _copy_case(settings, {'source': str(path)}, 'deconvolution', tmp_path / 'absolute')


def test_varnet_discovery_is_honest_about_checkpoint_staging(tmp_path):
    libraries = Libraries(settings(tmp_path))
    row = next(r for r in libraries.catalog(library_id='mri') if r['algorithm_id'] == 'varnet')
    assert row['implemented'] is True
    assert row['runnable'] is False
    assert row['detail_available'] is False
    assert row['deployment_blockers']
