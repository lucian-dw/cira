"""Owned Benchlab adapter, public staging and private evaluator orchestration."""
import copy
import math
from pathlib import Path
import sys
import tempfile
import threading
import time

import yaml

from ..backends.adapters import Benchlab
from ..backends.imaging import DOMAINS, provider_id
from ..backends.io import contained, h5node, read_json
from ..backends.parameters import canonical_parameters
from ..backends.staging import input_paths, source_identity, stage_case
from ..config import write_json
from ..evaluation import EVALUATOR, EVALUATORS, evaluate
from ..models import EvaluationProtocol, RunResult


def native_backend(settings, modality):
    from ..backends.registry import registry
    backend=registry.get(modality)
    if backend.factory is None:raise ValueError('Backend has no native descriptor: '+modality)
    return backend.factory(settings)


def frozen_settings(settings, inputs):
    binding=inputs.get('backend_binding')
    if not binding:return settings
    library=provider_id(binding['library_id'])
    return settings.model_copy(update={'backend_roots':{**settings.backend_roots,library:Path(binding['source_path'])},
        'backend_pythons':{**settings.backend_pythons,library:binding['python_executable']},
        'source_layout':'export'})


def selected_binding(binding, selections):
    """Carry only the source-bound contracts consumed by this plan or run."""
    result = copy.deepcopy(binding)
    snapshot = result.get('catalog_snapshot')
    if snapshot is None:
        return result  # Legacy native records keep their original contract.
    selected = []
    for library, algorithm, variant in selections:
        row = next((row for row in snapshot['algorithms']
                    if row['library_id'] == library and row['algorithm_id'] == algorithm
                    and (variant is None or row['variant'] == variant)), None)
        if row is None:
            raise ValueError('Frozen capability contract is missing: ' + library + '/' + algorithm)
        if row not in selected:
            selected.append(row)
    snapshot['algorithms'] = selected
    return result


def resolve_native(settings, study, run, *, input_cache=None):
    case = copy.deepcopy(settings.cases[run.case_id])
    if run.inputs.get('backend_binding'):
        case['backend_binding'] = run.inputs['backend_binding']
    settings = frozen_settings(settings, case)
    if case['problem']['modality'] != run.backend:
        raise ValueError('Case modality does not match study')
    expected = EvaluationProtocol.model_validate(case['evaluation'])
    if study.evaluation != expected or expected.evaluator not in EVALUATORS:
        raise ValueError('New native runs require a deployment-owned evaluation protocol')
    if expected.evaluator == EVALUATOR and expected.region != 'full_image':
        raise ValueError('Owned evaluator v1 supports full_image only')
    base_source = settings.input_path(case['source'])
    if run.purpose == 'test':
        if not case.get('test_source'):
            raise ValueError('Independent test source has not been configured')
        test_source = settings.input_path(case['test_source'])
        base = {**case, 'source': str(base_source)}
        test = {**case, 'source': str(test_source)}
        if source_identity(base, settings.data_root).samefile(source_identity(test, settings.data_root)):
            raise ValueError('Test resolves to the same physical data as validation')
        # Distinct files alone are not evidence of independent samples/subjects.
        identities = [case.get(key, {}) for key in ('source_identity', 'test_source_identity')]
        if any(not item.get('sample_ids') for item in identities):
            raise ValueError('Independent test requires deployment-owned sample identities')
        for field in ('sample_ids', 'subject_ids'):
            if set(identities[0].get(field, [])) & set(identities[1].get(field, [])):
                raise ValueError(f'Test and validation overlap in {field}')
        case['source'] = str(test_source)
    else:
        case['source'] = str(base_source)
    case.pop('test_source', None)
    case.pop('parameters', None)
    case['partition'] = run.evaluation.partition
    from ..provenance import file_identity
    source_file = source_identity(case, settings.data_root)
    input_files = input_paths(case, settings.data_root) if run.backend in {'mri', 'deconvolution'} else [Path(case['source']), source_file]
    if run.backend == 'ct':
        input_files.append(source_file.parent / 'case.json')
    cache = {} if input_cache is None else input_cache
    identities = []
    for path in dict.fromkeys(input_files):
        if path not in cache:
            cache[path] = file_identity(path)
        identities.append(dict(cache[path]))
    case['input_identities'] = identities
    run.inputs = case
    algorithm = run.algorithm_id or run.algorithm
    run.algorithm_id = algorithm
    backend = native_backend(settings, run.backend)
    binding = case.get('backend_binding')
    if binding and binding.get('catalog_snapshot'):
        from ..libraries import Libraries
        description = Libraries(settings).describe(
            run.backend, algorithm, run.physics_variant, binding=binding)
        case['backend_binding'] = selected_binding(
            binding, [(run.backend, algorithm, description['variant'])])
    else:
        description = backend.describe_algorithm(algorithm, run.physics_variant).model_dump()
    variant = run.physics_variant or description['variant']
    controls = dict(case.get('run_controls', {'max_iterations': 3}))
    if description.get('iteration_unit') == 'closed_form_reconstruction':
        controls.pop('max_iterations', None)
    if controls.get('max_elapsed_s') is not None and controls['max_elapsed_s'] > run.seconds:
        raise ValueError('Native elapsed control exceeds approved wall-clock budget')
    if run.backend == 'usct' and controls.get('max_elapsed_s') is None:
        controls['max_elapsed_s'] = run.seconds
    parameters = canonical_parameters(run.parameters, description.get('parameter_aliases', {}))
    if run.backend == 'fttt':
        parameters['seed'] = run.seed
    requested_parameters = dict(parameters)
    imported = {}
    if run.backend == 'ct':
        from ..backends.staging import ct_source
        _, metadata = ct_source(case, settings.data_root)
        imported = {key: value for key, value in metadata.get('execution', {}).get('model_parameters', {}).items()
                    if key in {'image_scale', 'image_offset'} and key in description.get('parameter_names', [])}
        for key in imported:
            if case.get('parameter_origins', {}).get(key) == 'native_default':
                parameters.pop(key, None)
                requested_parameters.pop(key, None)
        parameters = {**imported, **parameters}
        from ..backends.model_resources import resolve_resources
        resources = resolve_resources(case, parameters, settings.data_root)
        if resources:
            case['model_resources'] = resources
            for resource in resources.values():
                identities.extend(resource['files'])
    if run.backend in DOMAINS:
        schema = description.get('config_schema', {})
        fields = schema.get('properties', {})
        omitted_defaults = {
            key for key, field in fields.items()
            if field.get('default') is None and key not in schema.get('required', [])
        } - {'min_value', 'max_value'}
        parameters = {key: value for key, value in parameters.items()
                      if value is not None or key not in omitted_defaults}
        names = set(description['parameter_names'])
        budget = description.get('compute_budget', {}).get('native_parameter')
        budget = budget or ('num_iterations' if 'num_iterations' in names else None)
        if budget:
            if budget in parameters:
                raise ValueError('Iteration budget belongs in deployment run_controls')
            count = controls.get('max_iterations')
            if type(count) is not int or count < 0:
                raise ValueError('max_iterations must be a nonnegative integer')
            parameters[budget] = count
        if 'seed' in names:
            parameters['seed'] = run.seed
        native = {'schema_version': 1, 'name': algorithm, 'parameters': parameters}
    else:
        native = {'name': algorithm, 'parameters': parameters, 'run_controls': controls}
    with tempfile.TemporaryDirectory(dir=settings.workspace) as directory:
        path = Path(directory) / 'algorithm.yaml'
        path.write_text(yaml.safe_dump(native), encoding='utf-8')
        config, variant = backend.resolve_config(algorithm, parameters, controls,
            {key: rule.permission for key, rule in study.policy.parameters.items() if key in parameters}, variant, path)
    run.native_config = config
    if run.backend == 'fttt':
        run.native_config['deployment'] = {'neural_device': case.get('device', 'cpu')}
    if run.backend == 'usct' and backend.current_api:
        run.native_config['deployment'] = {**run.native_config.get('deployment', {}),
                                          **case.get('deployment', {}),
                                          'backend':'gpu' if str(case.get('device','cpu')).startswith('cuda') else 'cpu'}
    run.physics_variant = variant
    run.parameters = {key: value for key, value in config['parameters'].items()
                      if key not in {'num_iterations', 'max_iter', budget if run.backend in DOMAINS else None}}
    run.inputs['run_controls'] = controls
    run.inputs['iteration_unit'] = description.get('iteration_unit')
    origins = {
        key: case.get('parameter_origins', {}).get(key, 'configured')
        for key in requested_parameters
    }
    for key in imported.keys() - requested_parameters.keys():
        origins[key] = 'imported_case'
    if run.backend in DOMAINS:
        if budget:
            origins[budget] = 'run_control'
        origins['seed'] = 'run_seed'
    run.inputs['parameter_resolution'] = {
        'requested': requested_parameters,
        'effective': dict(config['parameters']),
        'origin_by_field': {key: origins.get(key, 'native_default') for key in config['parameters']},
        'constraint_policy': 'native_defaults_or_explicit_parameters',
        'public_image_bounds_used_as_constraints': False,
    }
    version_file = settings.backend_roots[provider_id(run.backend)] / 'UPSTREAM_VERSION'
    if version_file.is_file():
        run.versions = {**run.versions, run.backend:version_file.read_text(encoding='utf-8').strip()}


def validate_source_export(settings, modality, *, verify=True):
    if settings.source_layout != 'export':
        raise ValueError('Real execution requires a code-only Benchlab source export')
    root = settings.backend_roots[provider_id(modality)].resolve()
    code = 'src' if modality in {'usct', 'fttt', 'eit'} else 'inv_framework'
    allowed = {code, 'UPSTREAM_VERSION', 'LICENSE', 'LICENSE.md', 'LICENSE.txt', 'NOTICE', 'THIRD_PARTY_NOTICES.md'}
    if (root / 'source-manifest.json').is_file():
        from ..library_installer import verify_source_snapshot
        if verify:
            verify_source_snapshot(root)
        allowed |= {'source-manifest.json', 'scripts', 'configs', 'README.md', 'pyproject.toml', 'uv.lock',
                    'poetry.lock', 'setup.py', 'setup.cfg', 'LICENSES', 'docs'}
        if modality == 'fttt':
            allowed.add('diffusion')  # Dataset-specific prior manifests and bundled weights.
        allowed |= {p.name for p in root.glob('requirements*.txt') if p.is_file()}

    extra = {path.name for path in root.iterdir()} - allowed
    if extra or (root / code).is_symlink():
        raise ValueError(f'Backend mount is not a code-only source export; unexpected entries: {sorted(extra)}')
    if not (root / code).is_dir():
        raise ValueError('Benchlab code directory is missing')
    return (root / 'UPSTREAM_VERSION').read_text(encoding="utf-8").strip()


def preflight(settings, study, run):
    settings = frozen_settings(settings, run.inputs)
    if settings.execution != 'local-trusted' and (sys.platform != 'linux' or settings.execution != 'linux-bwrap'):
        raise RuntimeError('Select Linux isolation or explicitly enable trusted local execution in the environment settings')
    source_version = validate_source_export(settings, run.backend, verify=not bool(run.inputs.get('backend_binding')))
    backend = native_backend(settings, run.backend)
    with tempfile.TemporaryDirectory(dir=settings.workspace) as directory:
        path = Path(directory)
        config = path / 'algorithm.yaml'
        config.write_text(yaml.safe_dump(run.native_config), encoding='utf-8')
        public = stage_case(run.inputs, path / 'public', settings.data_root)
        from ..backends.model_resources import stage_config
        config = stage_config(run.inputs, config, public, path)
        report = backend.capability(run.algorithm_id or run.algorithm, run.physics_variant,
                                    public, config, run.inputs.get('device', 'cpu'))
        if run.backend=='usct' and backend.current_api and (run.algorithm_id or run.algorithm).startswith('straight_'):
            from ..diagnostics.service import physics_probe
            report['physics_validation']=physics_probe(backend,public)
            if not report['physics_validation']['admitted']:
                raise ValueError('Scientific preflight failed; inspect the method validation report')
    report['evaluator'] = run.evaluation.evaluator
    report['source_version'] = source_version
    report['execution_profile'] = settings.execution
    return report


PHASE_LABELS = {
    'queued': '排队等待',
    'prepare_public_input': '准备输入',
    'numerical_solver': '反演计算',
    'private_evaluation': '独立评价',
    'diagnostics_and_panels': '诊断出图',
    'finished': '已完成',
}
HEARTBEAT_INTERVAL_S = 2.0


def progress(run, seq, phase, *, started_at=None):
    path = Path(run.output_dir) / 'progress.json'
    now = time.time()
    if started_at is None:
        try:
            existing = read_json(path)
            candidate = existing.get('started_at') if isinstance(existing, dict) else None
            if isinstance(candidate, (int, float)) and not isinstance(candidate, bool) and math.isfinite(candidate):
                started_at = float(candidate)
        except (OSError, ValueError):
            pass
    if started_at is None:
        started_at = now
    current = min(max(int(seq), 0), 4)
    write_json(path, {
        'seq': seq,
        'phase': phase,
        'phase_label': PHASE_LABELS.get(phase, str(phase)),
        'current': current,
        'total': 4,
        'unit': 'phase',
        'silence_expected': True,
        'started_at': started_at,
        'updated_at': now,
    })


def execute(settings, run):
    wall_started = time.time()
    started_at = phase_at = time.monotonic()
    timings = {}
    timing_path = Path(run.output_dir) / 'timings.json'

    def phase_finished(name):
        nonlocal phase_at
        now = time.monotonic()
        timings[name] = now - phase_at
        phase_at = now
        try:
            write_json(timing_path, {
                'schema_version': 'inverse.phase-timings.v1',
                'phases_seconds': timings,
                'total_seconds': now - started_at,
                'scope': 'executor stages; native_process includes interpreter startup and reconstruction export',
            })
        except OSError:
            # The runner reports missing/partial telemetry independently of the result.
            pass

    settings = frozen_settings(settings, run.inputs)
    from .sandbox import executor
    # The queue dispatcher verified the frozen bytes immediately before this
    # handoff. Keep mount checks here without rescanning the source tree.
    validate_source_export(settings, run.backend, verify=False)
    backend = native_backend(settings, run.backend)
    if run.candidate_code_revision and ':' in run.candidate_code_revision:
        from .service import ExperimentService
        from .candidates import Candidates
        root,_ = Candidates(ExperimentService(settings)).resolve(run.candidate_code_revision,run.study_id,verify=False)
        backend = Benchlab(root,run.backend,settings=settings)
    config = contained(Path(run.output_dir) / 'algorithm.yaml', run.output_dir)
    progress(run, 1, 'prepare_public_input', started_at=wall_started)
    public_dir = Path(run.output_dir) / 'numeric/staging'
    public = stage_case(run.inputs, public_dir, settings.data_root)
    from ..backends.model_resources import stage_config
    config = stage_config(run.inputs, config, public, Path(run.output_dir) / 'numeric')
    backend.command_runner = executor(settings, run=run, public_dir=public_dir, config=config,
        backend_root=backend.root, device=run.inputs.get('device', 'cpu'))
    progress(run, 2, 'numerical_solver', started_at=wall_started)
    phase_finished('prepare_public_input')
    stop_heartbeat = threading.Event()

    def _heartbeat():
        while not stop_heartbeat.wait(HEARTBEAT_INTERVAL_S):
            try:
                progress(run, 2, 'numerical_solver', started_at=wall_started)
            except OSError:
                pass

    heartbeat = threading.Thread(
        target=_heartbeat, name=f'progress-heartbeat-{run.run_id}', daemon=True
    )
    heartbeat.start()
    try:
        output = backend.run(run, public, config)
    finally:
        stop_heartbeat.set()
        heartbeat.join()
        phase_finished('native_process_and_export')
    reconstruction = Path(output['reconstruction']).resolve()
    if not reconstruction.is_relative_to((Path(run.output_dir) / 'numeric').resolve()):
        raise ValueError('Native reconstruction escapes numeric output directory')
    if run.backend in {'usct', 'fttt'}:
        import h5py
        with h5py.File(reconstruction, 'r') as handle:
            status = str(handle.attrs['status'])
            reason = handle.attrs.get('failure_reason')
    else:
        native = read_json(contained(output.get('result_file', output['directory'] / 'manifest.json'), run.output_dir))
        status, reason = native.get('status'), native.get('error')
    completed = status in {'success', 'completed', 'budget_exhausted'}
    if run.backend == 'eit':
        completed = status in {'converged', 'max_iterations', 'resource_exhausted'} and reconstruction.is_file()
        if not completed:
            reason = native.get('stopping_reason') or status
    stop_reason = 'backend_success_no_native_stop_reason' if status in {'success', 'completed'} else status
    result = RunResult(run_id=run.run_id, status='completed' if completed else 'failed',
        stop_reason=stop_reason,
        validation={'valid': False, 'evaluator': run.evaluation.evaluator, 'isolation': 'trusted-user-process' if settings.execution=='local-trusted' else 'linux-bwrap-allowlist-no-network',
                    'native_execution_status':status,
                    'native_image_metrics': 'excluded_from_scientific_evidence'}, error=str(reason) if reason else None)
    if output.get('result_file'):
        result.stop_reason = native.get('stopping_reason') or result.stop_reason
        result.validation['native_output_artifacts'] = native.get('output_artifacts', {})
        result.artifacts['native_result'] = str(output['result_file'])
        result.validation['effective_native_parameters'] = native.get('effective_params', {})
    # Publish the normalized reconstruction after restricted loading, never native placeholder reports.
    if result.status == 'completed':
        progress(run, 3, 'private_evaluation', started_at=wall_started)
        reconstruction = contained(reconstruction, Path(run.output_dir) / 'numeric')
        for name, artifact in result.validation.get('native_output_artifacts', {}).items():
            if name != 'reconstruction' and artifact.get('path'):
                result.artifacts['native_' + name] = str(contained(output['directory'] / artifact['path'], output['directory']))
        report, artifacts = evaluate(run, reconstruction, settings.data_root)
        result.evaluation_status = report['evaluation_status']
        result.validation.update({key: value for key, value in report.items() if key != 'metrics'})
        result.metrics = report['metrics']
        result.artifacts.update(artifacts)
        if 'diagnostic_array' in artifacts:
            result.artifacts.setdefault('reconstruction', artifacts['diagnostic_array'])
        phase_finished('private_evaluation')
        progress(run, 4, 'diagnostics_and_panels', started_at=wall_started)
        collect_diagnostics(run, reconstruction, result)
        from ..diagnostics.service import generate
        try:
            result.artifacts.update(generate(settings,run,result))
        except (ValueError, OSError, RuntimeError) as exc:
            result.validation['panels_error']=str(exc)
        phase_finished('diagnostics_and_panels')
    write_json(Path(run.output_dir) / 'native-result.json', {'execution_status': status,
        'executed_backend_root':str(backend.root),'candidate_code_revision':run.candidate_code_revision,
        'reconstruction': str(reconstruction), 'native_image_metrics_used': False})
    if result.status == 'completed':
        progress(run, 5, 'finished', started_at=wall_started)
    return result


def collect_diagnostics(run, reconstruction, result):
    if run.backend == 'eit':
        native = read_json(contained(reconstruction.parent / 'run.json', run.output_dir))
        optimization = native['optimization']
        result.validation['numerical_stopping'] = {
            'source': 'eitbench L-BFGS-B', 'reason': native['stopping_reason'],
            'completed_iterations': optimization['iterations'], 'work': native['work'],
        }
        trajectory = Path(run.output_dir) / 'trajectory.json'
        write_json(trajectory, {'records': optimization['history'], 'source': 'eitbench accepted iterates',
                                'iteration_unit': 'L-BFGS-B iteration'})
        result.artifacts['trajectory'] = str(trajectory)
        return
    native_path = reconstruction.parent / 'result.json'
    if run.backend in DOMAINS and native_path.is_file():
        native = read_json(contained(native_path, run.output_dir))
        diagnostics = native.get('diagnostics', {})
        result.stop_reason = native.get('stopping_reason', result.stop_reason)
        result.validation['numerical_stopping'] = {
            'source': 'imaging-lab public runner', 'independently_verified': False,
            'actual_iterations': native.get('iterations'), 'converged': native.get('converged'),
            'stopping_reason': native.get('stopping_reason'),
            'status': diagnostics.get('convergence_status', native.get('status')),
            'reason_class': diagnostics.get('reason_class'),
            'reason_code': diagnostics.get('reason_code'),
            'requested_iterations': diagnostics.get('iterations_requested', run.inputs.get('run_controls', {}).get('max_iterations')),
            **{key: diagnostics[key] for key in ('network_evaluations', 'sampling_steps',
                 'adaptation_updates', 'device', 'precision', 'trajectory_available') if key in diagnostics},
            'convergence': diagnostics.get('convergence', {}),
            'effective_stopping_policy': diagnostics.get('effective_stopping_policy'),
        }
        statistics = {key: diagnostics[key] for key in (
            'final_residual', 'final_objective', 'data_residual', 'weighted_data_residual',
            'normal_residual', 'objective', 'data_fit', 'regularizer_value', 'regularizer_contribution',
        ) if isinstance(diagnostics.get(key), (int, float))}
        result.validation['observation_diagnostics'] = {
            'status': 'available' if statistics else 'unavailable',
            'source': 'imaging-lab native diagnostics; each statistic retains its solver-defined meaning',
            'independently_verified': False,
            'domain': diagnostics.get('observation_domain', diagnostics.get('residual_domain',
                run.inputs.get('problem', {}).get('observation', {}).get('domain'))),
            'units': 'solver_defined', 'statistics': statistics,
            'reason': None if statistics else 'Native solver did not publish residual or objective statistics',
        }
        trajectory = (diagnostics.get('convergence') or {}).get('trajectory')
        history = diagnostics.get('residual_history')
        history_source = 'native convergence trajectory'
        if not trajectory and history:
            history_source = 'native residual_history; original named fields retained'
            if all(isinstance(row, dict) for row in history):
                trajectory = [{'iteration': i + 1, **row} for i, row in enumerate(history)]
            elif 'normal_residual' in diagnostics:
                from ..backends.io import numeric
                values = numeric(history, 'normal-equation residual history')
                if values.ndim == 1:
                    start = 0 if len(values) == native.get('iterations', -1) + 1 else 1
                    trajectory = [{'iteration': i + start, 'residual_norm': float(value)}
                                  for i, value in enumerate(values)]
                    path = Path(run.output_dir) / 'curve.json'
                    write_json(path, {'simulated': False, 'residual': values.tolist(),
                        'source': 'imaging-lab native residual_history', 'semantics': 'normal_equation_residual'})
                    result.artifacts['curve'] = str(path)
            elif diagnostics.get('solver') == 'dey_smoothed_multiplicative':
                trajectory = [{'iteration': i + 1, 'relative_change': value} for i, value in enumerate(history)]
        if not trajectory and diagnostics.get('poisson_nll_history'):
            history_source = 'native poisson_nll_history'
            trajectory = [{'iteration': i + 1, 'objective': value}
                          for i, value in enumerate(diagnostics['poisson_nll_history'])]
        if trajectory:
            path = Path(run.output_dir) / 'trajectory.json'
            write_json(path, {'records': [{**row, 'iteration': row.get('iteration', row.get('iter', i))}
                                          for i, row in enumerate(trajectory)],
                              'source': 'imaging-lab ' + history_source})
            result.artifacts['trajectory'] = str(path)
        result.validation['native_diagnostics'] = diagnostics
        result.artifacts['native_diagnostics'] = str(native_path)
        return
    if run.backend == 'ct':
        try:
            metrics = read_json(contained(reconstruction.parent / 'diagnostics.json', run.output_dir))
            if not isinstance(metrics, dict):
                raise ValueError('Expected a CT diagnostics object')
            convergence = metrics.get('convergence') or {}
            if not isinstance(convergence, dict):
                raise ValueError('Expected a CT convergence object')
            reason = metrics.get('stopping_reason') or convergence.get('stopping_reason') or metrics.get('reason_code')
            if reason:
                result.stop_reason = reason
            result.validation['numerical_stopping'] = {
                'source':'native CT diagnostics.json', 'independently_verified':False,
                'status':metrics.get('convergence_status'), 'reason_class':metrics.get('reason_class'),
                'reason_code':metrics.get('reason_code'), 'actual_iterations':metrics.get('iterations_completed'),
                'requested_iterations':metrics.get('iterations_requested'),
                'convergence':convergence,
            }
            statistics = {key:metrics[key] for key in ('final_residual','final_objective') if metrics.get(key) is not None}
            result.validation['observation_diagnostics'] = {
                'status':'available' if statistics else 'unavailable',
                'source':'native CT diagnostics; objective/residual definitions follow the selected solver',
                'independently_verified':False, 'domain':metrics.get('observation_domain'),
                'units':'solver_defined', 'statistics':statistics,
                'reason':None if statistics else 'Native solver did not publish a final residual',
            }
            result.artifacts['native_diagnostics'] = str(reconstruction.parent / 'diagnostics.json')
        except (ValueError, TypeError, KeyError, OSError) as exc:
            result.validation['diagnostics_note'] = f'Native CT diagnostics unavailable: {exc}'
        return
    if run.backend not in {'usct', 'fttt'}:
        return
    metrics_path = reconstruction.parent / 'metrics.json'
    try:
        metrics = read_json(contained(metrics_path, run.output_dir))
        result.stop_reason = metrics.get('stop_reason', result.stop_reason)
        result.validation['numerical_stopping'] = metrics.get('stopping', {})
        observation = run.inputs.get('problem', {}).get('observation', {})
        statistics = metrics.get('evaluation') or {}
        result.validation['observation_diagnostics'] = {
            'status': 'available' if statistics else 'unavailable',
            'source': 'native measurement residual statistics',
            'independently_verified': False,
            'domain': observation.get('domain'), 'units': observation.get('units', 'unknown'),
            'statistics': statistics, 'split': metrics.get('evaluation_split', {}),
            'reason': None if statistics else 'Backend did not publish final-model measurement statistics',
        }
        if metrics.get('iteration_history'):
            path = Path(run.output_dir) / 'trajectory.json'
            write_json(path, {'records':metrics['iteration_history'], 'source':'native iteration_history',
                              'iteration_unit':metrics.get('stopping',{}).get('iteration_unit')})
            result.artifacts['trajectory'] = str(path)
        curve = metrics.get('residual_curve')
        if curve:
            from ..backends.io import numeric
            values = numeric(curve, 'residual curve')
            if values.ndim != 1:
                raise ValueError('Expected one residual series')
            path = Path(run.output_dir) / 'curve.json'
            write_json(path, {'simulated': False, 'residual': values.tolist()})
            result.artifacts['curve'] = str(path)
    except (ValueError, TypeError, KeyError, OSError) as exc:
        result.validation['diagnostics_note'] = f'Native diagnostics unavailable: {exc}'
