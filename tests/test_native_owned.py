"""Scientific boundaries plus one real tiny USCT CPU adapter run (no isolation claim)."""
import json
from pathlib import Path

import h5py
import numpy as np
import pytest
import yaml

from cira.backends.adapters import Benchlab
from cira.backends.command import CommandFailed
from cira.backends.io import h5node, load_reconstruction
from cira.backends.staging import stage_case
from cira.config import Settings, write_json
from cira.evaluation import evaluate, score
from cira.experiments.native import resolve_native, validate_source_export
from cira.models import StudySpec
from native_fixtures import ct_fixture, protocol, run_spec

ROOT = Path(__file__).resolve().parents[1]


def test_ct_public_input_does_not_expose_truth_or_clean_measurements(tmp_path):
    case = ct_fixture(tmp_path)
    staged = stage_case(case, tmp_path / 'public', tmp_path)
    with h5py.File(staged.parent / 'case/arrays.h5') as handle:
        assert not handle['truth/x'][()].any()
        np.testing.assert_array_equal(handle['measurement/y_clean'][()], handle['measurement/y_observed'][()])
    metadata = json.loads((staged.parent / 'case/case.json').read_text())
    assert metadata['ground_truth']['data_range'] == 1.0
    assert 'private_inclusion_radius' not in metadata['geometry']
    assert 'provenance' not in metadata
    assert metadata['public_staging']['truth'] == 'zero_shape_placeholder'
    # Changing private truth and clean data cannot change public arrays or metadata.
    with h5py.File(Path(case['source']).parent / 'case/arrays.h5', 'a') as handle:
        handle['truth/x'][...] = 100
        handle['measurement/y_clean'][...] = 200
    again = stage_case(case, tmp_path / 'public2', tmp_path)
    assert json.loads((again.parent / 'case/case.json').read_text()) == metadata
    with h5py.File(again.parent / 'case/arrays.h5') as handle:
        assert not handle['truth/x'][()].any()
        assert np.all(handle['measurement/y_clean'][()] == 2)


def test_evaluation_requested_metric_units_grid_and_infinity(tmp_path):
    case = ct_fixture(tmp_path)
    run = run_spec(tmp_path, case)
    reconstruction = Path(run.output_dir) / 'reconstruction.npy'
    np.save(reconstruction, np.ones((1, 1, 4, 4)) * 8)
    result, _ = evaluate(run, reconstruction, tmp_path)
    assert result['evaluation_status'] == 'valid'
    original = (Path(run.output_dir) / 'evaluation.json').read_text()
    evaluate(run, reconstruction, tmp_path, record_dir=Path(run.output_dir)/'evaluations/new-record')
    assert (Path(run.output_dir) / 'evaluation.json').read_text() == original
    assert result['metrics'] == {'image.rmse': 1.0}  # Small image is valid for RMSE.
    run.evaluation = protocol(units='m/s')
    assert evaluate(run, reconstruction, tmp_path)[0]['evaluation_status'] == 'invalid'
    run.evaluation = protocol(grid=[3, 3])
    assert evaluate(run, reconstruction, tmp_path)[0]['evaluation_status'] == 'invalid'
    run.evaluation = protocol(metric='unknown')
    assert evaluate(run, reconstruction, tmp_path)[0]['evaluation_status'] == 'invalid'
    exact = protocol(metric='image.psnr', direction='maximize', data_range=1)
    assert score(np.zeros((4, 4)), np.zeros((4, 4)), exact) == ({}, {'image.psnr': '+infinity'})
    with pytest.raises(ValueError, match='zero reference'):
        score(np.zeros((4, 4)), np.zeros((4, 4)), protocol(metric='image.relative_l2'))


@pytest.mark.parametrize('backend', ['ct', 'usct'])
@pytest.mark.parametrize('metric', ['image.psnr', 'image.ssim'])
def test_workflow_metric_evaluates_in_the_image_units(tmp_path, backend, metric):
    from cira.domain_flows.models import WorkflowDraft
    from cira.domain_flows.service import DomainFlows
    from cira.experiments.service import ExperimentService
    from cira.projects import Projects

    settings = Settings(workspace=tmp_path/'work', data_root=tmp_path/'private',
                        knowledge_root=tmp_path/'knowledge', execution='local-trusted')
    settings.data_root.mkdir()
    projects = Projects(settings)
    project = projects.open(str(tmp_path), trusted=True)
    session = projects.create_session(project['id'])['id']
    task = projects.start_task(session, 'Evaluate image quality')
    flows = DomainFlows(ExperimentService(settings))
    plan = WorkflowDraft(session_id=session, library_id=backend, metric=metric,
                         evaluation_region='full_image').model_dump()
    plan.update(binding={'revision': 1}, asset=None, authorization_ref='fixture')
    domain = 'line_integral' if backend == 'ct' else 'features'
    plan['methods'][0].update(algorithm_id='fbp' if backend == 'ct' else 'straight_cgls',
                              native_description={'required_observation_domains': [domain]})
    row = flows.records.put('workflow', 'flow-units', {
        'plan': plan, 'status': 'ready', 'paused': False, 'project_id': project['id'],
        'session_id': session, 'task_id': task})
    if backend == 'ct':
        case = ct_fixture(tmp_path, size=8)
        units, reference = 'normalized', 9.0
    else:
        source = settings.data_root/'case.h5'
        with h5py.File(source, 'w') as handle:
            handle.create_group('grid').attrs['shape'] = [8, 8]
            handle['ground_truth/sound_speed_mps'] = np.full((8, 8), 1500.0)
        units, reference = 'm/s', 1500.0
        case = {'source': str(source), 'native_case_id': 'test', 'problem': {
            'modality': 'usct', 'unknown': {'quantity': 'sound_speed', 'units': units}}}
    case['problem']['observation'] = {'domain': domain}
    flows._compile_studies(row, [case])
    compiled = flows.service.store.spec(row['study_ids'][0])
    assert compiled.evaluation.units == units
    run = run_spec(tmp_path, case, backend=backend, evaluation=compiled.evaluation)
    reconstruction = Path(run.output_dir)/'reconstruction.npy'
    np.save(reconstruction, np.full((8, 8), reference - 1))
    report, _ = evaluate(run, reconstruction, tmp_path)
    assert report['evaluation_status'] == 'valid', report
    assert metric in report['metrics']


def test_hdf5_and_path_redirects_are_rejected(tmp_path):
    private = tmp_path / 'private.h5'
    with h5py.File(private, 'w') as handle:
        handle['truth'] = np.ones((4, 4))
    unsafe = tmp_path / 'unsafe.h5'
    with h5py.File(unsafe, 'w', libver='latest') as handle:
        handle['sound_speed_mps'] = h5py.ExternalLink(str(private), '/truth')
    with pytest.raises(ValueError, match='redirected'):
        load_reconstruction(unsafe, root=tmp_path, modality='usct')
    with h5py.File(unsafe, 'w', libver='latest') as handle:
        layout = h5py.VirtualLayout(shape=(4, 4), dtype=float)
        layout[:] = h5py.VirtualSource(str(private), 'truth', shape=(4, 4))
        handle.create_virtual_dataset('sound_speed_mps', layout)
    with pytest.raises(ValueError, match='virtual'):
        load_reconstruction(unsafe, root=tmp_path, modality='usct')
    out = tmp_path / 'output'
    out.mkdir()
    (out / 'reconstruction.h5').symlink_to(private)
    with pytest.raises(ValueError, match='escapes'):
        load_reconstruction(out / 'reconstruction.h5', root=out, modality='usct')


def test_missing_truth_is_unavailable_but_bad_artifact_is_invalid(tmp_path):
    case = ct_fixture(tmp_path)
    with h5py.File(Path(case['source']).parent / 'case/arrays.h5', 'a') as handle:
        del handle['truth']
    run = run_spec(tmp_path, case)
    reconstruction = Path(run.output_dir) / 'reconstruction.npy'
    np.save(reconstruction, np.ones((4, 4)))
    report, _ = evaluate(run, reconstruction, tmp_path)
    assert report['evaluation_status'] == 'unavailable' and not report['valid']
    np.save(reconstruction, np.array([np.nan]))
    assert evaluate(run, reconstruction, tmp_path)[0]['evaluation_status'] == 'invalid'


def test_real_usct_cpu_adapter_and_variant_contract(tmp_path):
    root = ROOT / 'external/usct-benchlab'
    if not (root / 'src/usctbench').is_dir():
        pytest.skip('Optional USCT source checkout unavailable')
    backend = Benchlab(root, 'usct')
    description = backend.describe_algorithm('born', 'full_green_fixed').model_dump()
    assert description['variant'] == 'full_green_fixed'
    assert description['parameter_model'] == 'FixedBornParameters'
    assert description['required_observations']['any_of'] == [['source_spectrum'], ['water_reference']]
    backend.command_runner([__import__('sys').executable, '-m', 'usctbench.cli', 'data', 'prepare', '--dataset', 'synthetic',
        '--out', str(tmp_path / 'data'), '--shape', '8', '8', '--n-transducers', '8'],
        cwd=root, env=backend.environment(), timeout_s=30)
    source = tmp_path / 'data/cases/synthetic_circular_sos.h5'
    case = {'native_case_id': 'synthetic_circular_sos', 'source': str(source),
            'problem': {'modality': 'usct', 'unknown': {'quantity': 'sound_speed', 'units': 'm/s'}},
            'evaluation': protocol(units='m/s', grid=[8, 8]).model_dump(mode='json'),
            'run_controls': {'max_iterations': 2}, 'parameters': {}, 'partition': 'smoke'}
    with h5py.File(source, 'a') as handle:
        handle.attrs['metadata_json'] = json.dumps({'inclusion_radius': 999, 'private_center': [1, 2], 'reference_sound_speed_mps': 1500.0})
        handle['measurement/private_clean'] = np.ones((8, 8)) * 9
    settings = Settings(workspace=tmp_path / 'work', data_root=tmp_path / 'data', knowledge_root=tmp_path / 'knowledge',
                        backend_roots={'usct': root}, cases={'test': case})
    settings.workspace.mkdir()
    study = StudySpec(study_id='test', objective='test', backend='usct', algorithm='straight_cgls',
        physics_variant='cgls', case_id='test', evaluation=protocol(units='m/s', grid=[8, 8]),
        policy={'max_runs': 1, 'total_seconds': 30, 'per_run_seconds': 30, 'approved_by': 'test',
                'parameters': {'regularization_lambda': {'permission': 'advanced'}}})
    run = run_spec(tmp_path, case, backend='usct', evaluation=study.evaluation)
    run.algorithm = 'straight_cgls'
    run.physics_variant = 'cgls'
    run.parameters = {'roi_update_only': False, 'regularization_lambda': 0.02}
    resolve_native(settings, study, run)
    assert 'iterations' not in run.parameters
    assert run.native_config['run_controls']['max_iterations'] == 2
    assert run.native_config['run_controls']['max_elapsed_s'] == run.seconds
    config = Path(run.output_dir) / 'algorithm.yaml'
    config.write_text(yaml.safe_dump(run.native_config))
    public = stage_case(run.inputs, Path(run.output_dir) / 'numeric/staging', settings.data_root)
    with h5py.File(public) as handle:
        assert not list(handle['ground_truth'])
        assert json.loads(handle.attrs['metadata_json']) == {'reference_sound_speed_mps':1500.0}
        assert 'private_clean' not in handle['measurement']
    report = backend.capability(run.algorithm, run.physics_variant, public, config, 'cpu')
    assert report['executable'] and report['case_context']['runtime_available']
    artifact = backend.run(run, public, config)['reconstruction']
    with h5py.File(artifact) as handle:
        assert handle.attrs['status'] == 'budget_exhausted'
        metrics = json.loads(handle.attrs['metrics_json'])
        assert metrics['stop_reason'] == 'max_iterations' and metrics['iterations'] == 2
    evaluation, _ = evaluate(run, artifact, settings.data_root)
    assert evaluation['evaluation_status'] == 'valid', evaluation
    assert evaluation['metrics']['image.rmse'] >= 0
    # Variant-conflicting selectors and budget-as-parameter both fail native admission.
    with pytest.raises(CommandFailed):
        backend.resolve_config('born', {'mode': 'nonlinear'}, {'max_iterations': 1}, {}, 'full_green_fixed', config)
    with pytest.raises(CommandFailed):
        backend.resolve_config('straight_cgls', {'iterations': 1000}, {'max_iterations': 1}, {}, 'cgls', config)


def test_checkout_truth_cannot_be_mounted_as_backend_source(tmp_path):
    root = tmp_path / 'export'
    (root / 'inv_framework').mkdir(parents=True)
    (root / 'UPSTREAM_VERSION').write_text('recorded-source-version\n')
    settings = Settings(workspace=tmp_path / 'work', data_root=tmp_path / 'data',
        knowledge_root=tmp_path / 'knowledge', backend_roots={'ct': root}, source_layout='export')
    assert validate_source_export(settings, 'ct') == 'recorded-source-version'
    (root / 'test').mkdir()
    with pytest.raises(ValueError, match='code-only'):
        validate_source_export(settings, 'ct')
    settings.source_layout = 'checkout'
    with pytest.raises(ValueError, match='code-only'):
        validate_source_export(settings, 'ct')


def test_usct_reference_convention_is_preserved(tmp_path):
    import h5py
    import json
    import numpy as np
    from cira.backends.staging import stage_usct
    source = tmp_path / 'source.h5'
    with h5py.File(source, 'w') as f:
        f.attrs.update(case_id='ref-case', metadata_json=json.dumps({'reference_sound_speed_mps':1480.0, 'private_radius_m':0.01,
            'simulation_medium_grid': {'shape': [16, 24], 'spacing_m': [0.001, 0.001], 'origin_m': [-0.008, -0.012]}}))
        f['simulation_medium/sound_speed_mps'] = np.full((16, 24), 1570.0)
        f.create_group('grid').attrs['shape'] = [8,8]
        f.create_group('geometry').attrs['type'] = 'ring_array'
        f.create_group('measurement').attrs['domain'] = 'travel_time'
        f.create_dataset('measurement/delta_tof_s', data=np.zeros((3,3)))
    case={'source':str(source),'native_case_id':'ref-case'}
    target=stage_usct(case,tmp_path/'staged',tmp_path)
    with h5py.File(target) as f:
        assert json.loads(f.attrs['metadata_json']) == {'reference_sound_speed_mps':1480.0}
        assert 'simulation_medium' not in f
        assert not list(f['ground_truth'])
    case['public_metadata']={'reference_sound_speed_mps':1500.0}
    with pytest.raises(ValueError,match='disagrees'):
        stage_usct(case,tmp_path/'mismatch',tmp_path)


def test_usct_masked_missing_tof_is_preserved_but_active_nan_is_rejected(tmp_path):
    from cira.backends.staging import stage_usct

    source = tmp_path/'source.h5'
    valid = ~np.eye(3, dtype=bool)
    delays = np.where(valid, 2e-6, np.nan)
    with h5py.File(source, 'w') as handle:
        handle.attrs.update(case_id='masked', metadata_json=json.dumps({'reference_sound_speed_mps': 1500.0}))
        handle.create_group('grid').attrs['shape'] = [8, 8]
        handle.create_group('geometry').attrs['type'] = 'ring'
        handle.create_group('measurement').attrs['domain'] = 'features'
        handle['measurement/delta_tof_s'] = delays
        handle['measurement/valid_mask'] = valid
    case = {'source': str(source), 'native_case_id': 'masked'}
    staged = stage_usct(case, tmp_path/'staged', tmp_path)
    with h5py.File(staged) as handle:
        np.testing.assert_array_equal(handle['measurement/valid_mask'][()], valid)
        np.testing.assert_array_equal(handle['measurement/delta_tof_s'][()], delays)
    with h5py.File(source, 'a') as handle:
        handle['measurement/delta_tof_s'][0, 1] = np.nan
    with pytest.raises(ValueError, match='finite'):
        stage_usct(case, tmp_path/'active-nan', tmp_path)
