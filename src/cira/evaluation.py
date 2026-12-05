"""Deployment-owned evaluation, independent of algorithm-reported scores.

V1 keeps its full-image, requested-metric semantics and 7 x 7 SSIM window.
V2 adds explicitly declared foreground and companion regional measurements.
Exact PSNR uses metric_special_values, never nonstandard JSON Infinity.
Relative L2 with zero reference norm is undefined, including zero/zero.
"""
from pathlib import Path
import json
import pickle

import numpy as np

from .backends.io import contained, h5node, load_reconstruction, numeric
from .backends.staging import ct_source
from .config import write_json

EVALUATOR = 'inverse.evaluation.v1'
REGIONAL_EVALUATOR = 'inverse.evaluation.v2'
IMAGING_EVALUATOR = 'inverse.evaluation.imaging.v1'
EIT_EVALUATOR = 'inverse.evaluation.eit.v1'
EVALUATORS = {EVALUATOR, REGIONAL_EVALUATOR, IMAGING_EVALUATOR, EIT_EVALUATOR}
DIRECTIONS = {'voltage.rmse': 'minimize', 'image.rmse': 'minimize', 'image.mae': 'minimize', 'image.mse': 'minimize',
              'image.relative_l2': 'minimize', 'image.psnr': 'maximize', 'image.ssim': 'maximize'}


def image_array(array, modality, dimension=2):
    array = numeric(array)
    if modality == 'ct':
        # CT CLI has explicit batch/channel axes. Never squeeze spatial axes.
        if dimension == 2 and array.ndim == 4 and array.shape[:2] == (1, 1):
            array = array[0, 0]
        elif dimension == 3 and array.ndim == 4 and array.shape[0] == 1:
            array = array[0]
    if array.ndim != dimension or np.iscomplexobj(array):
        raise ValueError(f'Expected one real {dimension}D image, got {array.shape}')
    return array.astype(np.float64)


def truth_and_grid(run, data_root):
    if run.backend in {'mri', 'deconvolution'}:
        from .evaluation_imaging import reference_and_grid
        truth, grid, spatial_axes = reference_and_grid(run, data_root)
        return truth, grid, len(spatial_axes)
    import h5py
    if run.backend == 'ct':
        path, metadata = ct_source(run.inputs, data_root)
        dimension = metadata['dimension']
        declared_unit = run.inputs['problem']['unknown']['units']
        native_unit = metadata.get('ground_truth', {}).get('unit')
        expected_unit = 'normalized_inverse_length' if declared_unit == 'normalized' else declared_unit
        if native_unit is not None and native_unit != expected_unit:
            raise ValueError('CT source truth units do not match the deployment protocol')
        domain = metadata['geometry']['domain_shape']
        shape = domain[1:] if dimension == 2 else domain
        field = 'truth/x'
    else:
        path = contained(run.inputs['source'], data_root)
        dimension = 2
        field = 'ground_truth/sound_speed_mps'
    with h5py.File(path, 'r') as handle:
        if run.backend in {'usct', 'fttt'}:
            shape = [int(value) for value in h5node(handle, 'grid').attrs['shape']]
        node = h5node(handle, field, optional=True)
        truth = image_array(node[()], run.backend, dimension) if node is not None else None
    return truth, tuple(shape), dimension


def score(reconstruction, truth, protocol):
    if protocol.metric not in DIRECTIONS:
        raise ValueError(f'Unknown requested metric: {protocol.metric}')
    if protocol.direction != DIRECTIONS[protocol.metric]:
        raise ValueError('Requested metric direction conflicts with owned protocol')
    difference = reconstruction - truth
    metric = protocol.metric
    special = {}
    if metric == 'image.rmse':
        value = float(np.sqrt(np.mean(difference ** 2)))
    elif metric == 'image.mse':
        value = float(np.mean(difference ** 2))
    elif metric == 'image.mae':
        value = float(np.mean(np.abs(difference)))
    elif metric == 'image.relative_l2':
        denominator = float(np.linalg.norm(truth))
        if denominator == 0:
            raise ValueError('Relative L2 is undefined for zero reference norm')
        value = float(np.linalg.norm(difference) / denominator)
    else:
        if protocol.data_range is None:
            raise ValueError(f'{metric} requires deployment-owned data_range')
        if metric == 'image.psnr':
            rmse = float(np.sqrt(np.mean(difference ** 2)))
            if rmse == 0:
                return {}, {metric: '+infinity'}
            value = float(20 * np.log10(protocol.data_range / rmse))
        else:
            if truth.ndim != 2 or min(truth.shape) < 7:
                raise ValueError('Owned SSIM requires a 2D image of at least 7 x 7')
            from ._numerics import structural_similarity
            value = float(structural_similarity(truth, reconstruction, data_range=protocol.data_range, win_size=7))
    if not np.isfinite(value):
        raise ValueError('Metric arithmetic produced a non-finite value')
    return {metric: value}, special


def evaluate(run, reconstruction_path, data_root, *, record_dir=None):
    destination = Path(record_dir or run.output_dir).resolve()
    if not destination.is_relative_to(Path(run.output_dir).resolve()):
        raise ValueError('Evaluation record escapes the run directory')
    destination.mkdir(parents=True, exist_ok=True)
    report = {'evaluator': run.evaluation.evaluator, 'protocol': run.evaluation.model_dump(mode='json'),
              'evaluation_status': 'invalid', 'valid': False, 'metrics': {},
              'metric_special_values': {}, 'reason': None}
    artifacts = {}
    try:
        protocol = run.evaluation
        if protocol.evaluator not in EVALUATORS:
            raise ValueError('Historical evaluator cannot be silently relabeled; create an owned-protocol study')
        if (protocol.evaluator == EIT_EVALUATOR) != (run.backend == 'eit'):
            raise ValueError('EIT runs require the EIT voltage evaluator')
        if run.backend != 'eit' and protocol.metric == 'voltage.rmse':
            raise ValueError('Voltage RMSE requires EIT observations')
        if run.backend != 'eit' and (protocol.region not in {'full_image', 'foreground'}
                                     or protocol.evaluator == EVALUATOR and protocol.region != 'full_image'):
            raise ValueError('Owned v1 supports full_image; v2 supports full_image or foreground')
        if protocol.metric not in DIRECTIONS or protocol.direction != DIRECTIONS[protocol.metric]:
            raise ValueError('Unknown metric or incompatible metric direction')
        if run.backend in {'mri', 'deconvolution', 'eit'}:
            if run.backend == 'eit':
                from .evaluation_eit import evaluate_voltages as evaluate_arrays
            elif protocol.evaluator != IMAGING_EVALUATOR:
                raise ValueError('MRI/deconvolution require the explicit imaging evaluation protocol')
            else:
                from .evaluation_imaging import evaluate_arrays
            evaluate_arrays(run, reconstruction_path, data_root, report, artifacts, destination)
            path = destination / 'evaluation.json'
            write_json(path, report)
            artifacts['evaluation'] = str(path)
            return report, artifacts
        if protocol.evaluator == IMAGING_EVALUATOR:
            raise ValueError('Imaging evaluator does not reinterpret historical CT/USCT protocols')
        units = run.inputs['problem']['unknown']['units']
        if units != protocol.units or (run.backend in {'usct', 'fttt'} and units != 'm/s'):
            raise ValueError('Image/protocol units mismatch')
        truth, declared_grid, dimension = truth_and_grid(run, data_root)
        array = image_array(load_reconstruction(reconstruction_path, root=run.output_dir, modality=run.backend), run.backend, dimension)
        if array.shape != declared_grid or (protocol.grid is not None and tuple(protocol.grid) != declared_grid):
            raise ValueError('Reconstruction/protocol grid does not match the declared case grid')
        diagnostic = destination / 'diagnostic.npy'
        np.save(diagnostic, array, allow_pickle=False)
        artifacts['diagnostic_array'] = str(diagnostic)
        if truth is None:
            report.update(evaluation_status='unavailable', reason_code="no_ground_truth", reason='No private truth; image metrics unavailable for observation-only case')
            report['regional_metrics'] = {name: {'status': 'unavailable', 'reason': 'ground_truth_unavailable', 'metrics': {}}
                                          for name in ('foreground', 'full_image')}
        else:
            if truth.shape != array.shape:
                raise ValueError('Reconstruction and truth shapes differ')
            if protocol.evaluator == REGIONAL_EVALUATOR:
                from .evaluation_regions import regional_evaluation
                regions, mask = regional_evaluation(array, truth, protocol)
                report.update(regional_metrics=regions, primary_region=protocol.region,
                              ssim_definition='complete valid windows, up to 7 pixels')
                if mask is not None:
                    path = destination / 'foreground-mask.npy'
                    np.save(path, mask, allow_pickle=False)
                    artifacts['foreground_mask'] = str(path)
                primary = regions[protocol.region]
                metrics = {k: v for k, v in primary.get('metrics', {}).items() if k == protocol.metric}
                special = {k: v for k, v in primary.get('metric_special_values', {}).items() if k == protocol.metric}
                if protocol.metric not in {'image.rmse', 'image.psnr', 'image.ssim'} and primary['status'] == 'available':
                    selected = mask if protocol.region == 'foreground' else np.ones(array.shape, dtype=bool)
                    metrics, special = score(array[selected], truth[selected], protocol)
                if not metrics and not special:
                    report.update(evaluation_status='unavailable', reason=primary.get('reason') or primary.get('metric_status', {}).get(protocol.metric, 'metric_unavailable'))
            else:
                metrics, special = score(array, truth, protocol)
            if metrics or special:
                report.update(evaluation_status='valid', valid=True, metrics=metrics, metric_special_values=special)
            report.update(grid=list(declared_grid), units=units)
    except (ValueError, TypeError, KeyError, OSError, RuntimeError, ImportError, pickle.UnpicklingError, EOFError) as exc:
        report['reason'] = f'{type(exc).__name__}: {exc}'
    path = destination / 'evaluation.json'
    write_json(path, report)
    artifacts['evaluation'] = str(path)
    return report, artifacts


def reevaluate(service, run_id, protocol):
    """Append a new evaluation record; never rewrite the original result/ranking."""
    import uuid
    from .models import RunSpec, RunResult
    job = service.store.job(run_id)
    run = RunSpec.model_validate_json(job['spec'])
    result = RunResult.model_validate_json(job['result']) if job['result'] else None
    if run.backend == 'fake' or result is None:
        raise ValueError('Re-evaluation requires an existing native reconstruction')
    reconstruction = result.artifacts.get('reconstruction') or result.artifacts.get('diagnostic_array')
    if not reconstruction:
        raise ValueError('No published reconstruction')
    record_id = 'evaluation-' + uuid.uuid4().hex[:16]
    directory = Path(run.output_dir) / 'evaluations' / record_id
    original_protocol = run.evaluation.model_dump(mode='json')
    run.evaluation = protocol
    report, artifacts = evaluate(run, reconstruction, service.settings.data_root, record_dir=directory)
    # Reuse the reconstruction, never the parent's evaluation-dependent views.
    from .diagnostics.service import generate
    revised = result.model_copy(deep=True)
    revised.artifacts = {key: value for key, value in result.artifacts.items()
                         if key in {'reconstruction', 'trajectory', 'curve'} or key.startswith('native_')} | artifacts
    revised.validation = {**report, 'observation_diagnostics': result.validation.get('observation_diagnostics', {})}
    if 'diagnostic_array' in artifacts and run.evaluation.partition != 'private_test':
        try:
            artifacts.update(generate(service.settings, run, revised, record_dir=directory))
        except (ValueError, OSError, RuntimeError) as exc:
            # As for initial evaluation, an unavailable panel does not erase scores.
            report['panels_error'] = str(exc)
            write_json(artifacts['evaluation'], report)
        if 'physics_validation' in revised.artifacts:
            artifacts['physics_validation'] = revised.artifacts['physics_validation']
    record = {'record_id': record_id, 'run_id': run_id, 'original_protocol': original_protocol,
              'evaluation': report, 'artifacts': artifacts, 'affects_search_ranking': False,
              'limitation': 'Re-scoring cannot correct historical solver input leakage or establish a new independent test.'}
    from .events import commit_event
    with service.store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        revision = db.execute('SELECT COALESCE(MAX(revision),0)+1 FROM evaluation_revisions WHERE run_id=?', (run_id,)).fetchone()[0]
        record.update(revision=revision, manifest_id=run.manifest_id)
        write_json(directory / 'record.json', record)
        db.execute('INSERT INTO evaluation_revisions VALUES(?,?,?,?)', (record_id, run_id, revision, json.dumps(record)))
        commit_event(db, record_id, 'evaluation.revised',
                     {'record':record, 'data_class':'private_test' if run.evaluation.partition=='private_test' else run.inputs.get('data_class','synthetic_public'),
                      'references':[{'kind':'evaluation','id':record_id,'version':revision}]},
                     study_id=run.study_id, run_id=run_id, project_memory=True)
    return {'record': str(directory / 'record.json'), **record}
