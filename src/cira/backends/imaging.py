"""Public imaging-lab discovery and single-experiment bridge."""
import json
from pathlib import Path

from jsonschema import validate

from .io import read_json
from .parameters import project_parameter_fields

DOMAINS = ('ct', 'mri', 'deconvolution')


def provider_id(domain):
    """The persisted CT installation now supplies all imaging-lab domains."""
    return 'ct' if domain in DOMAINS else domain


DISCOVER = '''
import importlib, json, sys
api = importlib.import_module('inv_framework.' + sys.argv[1] + '.api')
print(json.dumps(api.list_capabilities(**({'context': json.loads(sys.argv[2])} if len(sys.argv)>2 else {}))))
'''


def records(backend, context=None):
    args = [backend.modality]
    if context is not None:
        args.append(json.dumps(context, allow_nan=False))
    if context is None and hasattr(backend, '_imaging_catalog'):
        return backend._imaging_catalog
    value = backend.query(args, probe=DISCOVER)['algorithms']
    if context is None:
        backend._imaging_catalog = value
    return value


def variants(domain, record):
    return record.get('geometry_types', []) if domain == 'ct' else (
        record.get('sampling', ['cartesian']) if domain == 'mri' else record.get('boundaries', ['periodic']))


def description(domain, record, variant=None):
    """Project native parameter metadata without discarding readiness evidence."""
    options = variants(domain, record)
    variant = variant or options[0]
    if variant not in options:
        raise ValueError(f'Unsupported {domain} physics variant: {variant}')
    defaults = record.get('default_parameters', record.get('parameters', {}))
    specs = record.get('parameter_specs') or record.get('parameter_schema', {})
    if isinstance(specs, dict):
        specs = [dict(name=key, **rule) for key, rule in specs.items()]
    controls = record.get('controls', {}).get('native', {})
    budget = controls.get('iteration_parameter')
    aliases = record.get('parameter_aliases', record.get('metadata', {}).get('parameter_aliases', {}))
    fields, required = project_parameter_fields(
        specs, defaults=defaults, excluded={budget, 'seed', *aliases}, explicit_bounds=True)
    deployment = ({'deployment_blockers': [
        'VarNet checkpoint freezing and sandbox staging are not supported by this deployment'],
        'native_runnable': record.get('runnable'), 'runnable': False}
        if domain == 'mri' and record['name'] == 'varnet' else {})
    if domain == 'ct' and record['name'] == 'fdk':
        deployment = {'deployment_blockers': [
            'FDK capability unavailable: ASTRA CUDA isolation is not validated in this deployment'],
            'native_runnable': record.get('runnable'), 'runnable': False}
    if domain == 'ct' and record['name'] == 'budgeted_dps':
        record = {**record, 'description': record.get('description', '') +
                  ' Experimental: requires an explicit schedule; torch parallel_2d without detector_mask only. No validated recommended schedule.'}
    return {**record, **deployment, 'algorithm_id': record['name'], 'library_id': domain, 'provider_id': 'ct',
            'family': record.get('family', record['name']), 'variant': variant,
            'variants': options, 'supported_physics_models': options,
            'parameter_names': [field['name'] for field in specs], 'parameter_aliases': aliases,
            'config_schema': {'type': 'object', 'additionalProperties': False,
                              'properties': fields, 'required': required},
            'default_parameters': {key: value for key, value in defaults.items() if key in fields},
            'iteration_unit': 'solver_iteration' if budget else 'closed_form_reconstruction',
            'compute_budget': {'separate_from_parameters': True, 'native_parameter': budget,
                               'iteration_control': 'max_iterations' if budget else None,
                               'deadline_semantics': 'external hard wall-clock'},
            'required_observation_domains': ['line_integral' if domain == 'ct' else 'kspace' if domain == 'mri' else 'image'],
            'supported_devices': record.get('devices', ['cpu']),
            'deterministic_status': 'fixed_input_seed_and_numerical_environment'}


def describe(backend, algorithm, variant=None, context=None):
    record = next((r for r in records(backend, context) if r['name'] == algorithm), None)
    if record is None:
        raise ValueError(f'Unknown {backend.modality} algorithm: {algorithm}')
    return description(backend.modality, record, variant)


def resolve(backend, algorithm, parameters, variant):
    desc = describe(backend, algorithm, variant)
    budget = desc['compute_budget']['native_parameter']
    editable = {key: value for key, value in parameters.items() if key not in {budget, 'seed'}}
    validate(editable, desc['config_schema'])
    effective = {**desc['default_parameters'], **parameters}
    return {'schema_version': 1, 'name': algorithm, 'parameters': effective}, desc['variant']


def validate_model(description, model):
    """Enforce explicit native dimensional contracts before submitting work."""
    axes = model['axes']
    dimensions = description.get('spatial_dimensions')
    if dimensions and sum(axis in {'z', 'y', 'x'} for axis in axes) not in dimensions:
        raise ValueError('Selected algorithm supports spatial dimensions: ' + ', '.join(map(str, dimensions)))
    for field in description.get('input_specs', []):
        if field['name'] not in {'observation', 'kspace'}:
            continue
        required = field.get('axes', '').replace(' ', '').split(',')
        # Symbolic contracts such as "y,x or z,y,x with optional channel" stay
        # with the native validator; exact axis lists can be checked directly.
        if set(required) <= {'batch', 'coil', 'z', 'y', 'x', 'channel'} and axes != required:
            raise ValueError(f"Selected algorithm requires {field['name']} axes {','.join(required)}; received {','.join(axes)}")


def request(backend, algorithm, public_source, config, device):
    parameters = dict(config['parameters'])
    if backend.modality == 'ct':
        value = {'modality': 'ct', 'case_id': read_json(public_source)['cases'][0]['case_id'],
                 'data_root': str(public_source.parent),
                 'backend': read_json(public_source.parent / 'case/case.json').get('execution', {}).get('backend', 'torch')}
    else:
        value = read_json(public_source)
    return {**value, 'modality': backend.modality, 'algorithm': algorithm,
            'params': parameters, 'device': device, 'task_type': value.get('task_type', 'reconstruction')}


VALIDATE_CT = '''
import json, sys
from inv_framework.ct.api import CTTaskRequest, validate_ct_request
value = json.loads(sys.argv[1])
value.pop('modality'); value.pop('task_type')
print(json.dumps({'effective_parameters': validate_ct_request(CTTaskRequest(**value))}))
'''


def capability(backend, algorithm, variant, public_source, config_path, device):
    import yaml
    config = yaml.safe_load(config_path.read_text(encoding='utf-8'))
    value = request(backend, algorithm, public_source, config, device)
    model = value.get('model', {})
    if backend.modality == 'ct':
        metadata = read_json(public_source.parent / 'case/case.json')
        model = {key: metadata.get(key, {}) for key in ('geometry', 'measurement')}
    context = {'params': value['params'], 'backend': value.get('backend', 'torch'),
               'device': device, 'model': model,
               'available_inputs': ['observation'] if backend.modality == 'ct' else list(value.get('inputs', {}))}
    desc = describe(backend, algorithm, variant, context)
    if algorithm == 'fdk' and getattr(backend.settings, 'execution', None) == 'local-trusted':
        desc.pop('deployment_blockers', None)
        desc['runnable'] = desc.get('native_runnable', False)
    if desc.get('deployment_blockers'):
        raise ValueError('; '.join(desc['deployment_blockers']))
    if value['task_type'] == 'calibration':
        raise ValueError('Calibration outputs require a dedicated calibration workflow')
    if value['task_type'] not in desc.get('task_types', ['reconstruction']):
        raise ValueError('Task type does not match the selected algorithm')
    if not desc.get('implemented', True):
        raise ValueError('Selected imaging-lab algorithm is not implemented')
    if backend.modality == 'ct':
        metadata = read_json(public_source.parent / 'case/case.json')
        if metadata['geometry']['type'] != variant:
            raise ValueError('CT geometry does not match selected variant')
        context = backend.query([json.dumps(value, allow_nan=False)], probe=VALIDATE_CT)
    else:
        validate_model(desc, value['model'])
        field = 'sampling' if backend.modality == 'mri' else 'boundary'
        if value['model'].get(field) != variant:
            raise ValueError(f'{field} does not match selected physics variant')
        reasons = desc.get('runtime_status', {}).get('reasons', [])
        if reasons:
            raise ValueError('; '.join(reasons))
    return {'executable': True, 'readiness': 'validated_pending_execution', 'algorithm': desc, 'case_context': context, 'device': device,
            'validation_scope': 'public CT validator' if backend.modality == 'ct' else
                                'prerequisite screening; full numerical validation occurs in the public runner'}


RUN = r'''
import json, math, os, sys, time, yaml
from pathlib import Path
from inv_framework.runner import run_experiment

source, config_path, output, domain, algorithm, device, iteration_unit = sys.argv[1:]
config = yaml.safe_load(Path(config_path).read_text(encoding='utf-8')) or {}
params = config.get('parameters') if isinstance(config.get('parameters'), dict) else {}

def _pos_int(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        iv = int(value)
    except (TypeError, ValueError):
        return None
    return iv if iv >= 0 else None

def _clean(value):
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {str(k): _clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    try:
        fv = float(value)
        return fv if math.isfinite(fv) else None
    except (TypeError, ValueError):
        return None

_closed_form = {'fbp', 'fdk', 'zero_filled', 'wiener_hunt'}
is_closed_form = iteration_unit == 'closed_form_reconstruction' if iteration_unit else algorithm in _closed_form
max_iterations = None
if not is_closed_form:
    for _key in ('num_iterations', 'max_iter', 'max_iterations', 'steps', 'num_steps',
                 'num_inference_steps', 'epochs', 'iterations'):
        _val = _pos_int(params.get(_key))
        if _val is not None:
            max_iterations = _val
            break
    if max_iterations is None and isinstance(config.get('run_controls'), dict):
        max_iterations = _pos_int(config['run_controls'].get('max_iterations'))

out_path = Path(output)
out_path.mkdir(parents=True, exist_ok=True)
trace_path = out_path / 'numerical-progress.jsonl'
started_at = time.time()
header = {
    'supported': False,
    'algorithm_id': algorithm,
    'iteration_unit': iteration_unit or ('closed_form_reconstruction' if is_closed_form else 'solver_iteration'),
    'max_iterations': max_iterations,
    'is_closed_form': is_closed_form,
    'started_at': started_at,
}

def _write_trace(hdr, rows=()):
    lines = [json.dumps(hdr, ensure_ascii=False, allow_nan=False, separators=(',', ':')) + '\n']
    for item in rows:
        lines.append(json.dumps(item, ensure_ascii=False, allow_nan=False, separators=(',', ':')) + '\n')
    payload = ''.join(lines)
    tmp = trace_path.with_suffix('.jsonl.tmp')
    try:
        with tmp.open('w', encoding='utf-8') as handle:
            handle.write(payload)
            handle.flush()
        os.replace(tmp, trace_path)
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        try:
            with trace_path.open('w', encoding='utf-8') as handle:
                handle.write(payload)
                handle.flush()
        except OSError:
            pass

_write_trace(header)

if domain == 'ct':
    catalog = json.loads(Path(source).read_text(encoding='utf-8'))
    request = dict(modality=domain, case_id=catalog['cases'][0]['case_id'], data_root=str(Path(source).parent),
                   backend=json.loads((Path(source).parent / 'case/case.json').read_text(encoding='utf-8')).get('execution', {}).get('backend', 'torch'))
else:
    request = json.loads(Path(source).read_text(encoding='utf-8'))
    for reference in request['inputs'].values():
        reference['path'] = str((Path(source).parent / reference['path']).resolve())
request.update(modality=domain, algorithm=algorithm, params=params, device=device)
request.setdefault('task_type', 'reconstruction')
result = run_experiment(request, output)

try:
    already_streamed = False
    if trace_path.is_file():
        with trace_path.open('rb') as handle:
            handle.readline()
            already_streamed = bool(handle.readline())
    result_file = out_path / 'result.json'
    if not already_streamed and result_file.is_file():
        native = json.loads(result_file.read_text(encoding='utf-8'))
        diagnostics = native.get('diagnostics') if isinstance(native.get('diagnostics'), dict) else {}
        convergence = diagnostics.get('convergence') if isinstance(diagnostics.get('convergence'), dict) else {}
        trajectory = convergence.get('trajectory')
        records = []
        if isinstance(trajectory, list) and trajectory:
            for i, row in enumerate(trajectory):
                if isinstance(row, dict):
                    cleaned = _clean(row)
                    it = _pos_int(cleaned.get('iteration', cleaned.get('iter')))
                    cleaned['iteration'] = i if it is None else it
                    records.append(cleaned)
        if not records and isinstance(diagnostics.get('residual_history'), list) and diagnostics['residual_history']:
            history = diagnostics['residual_history']
            if all(isinstance(row, dict) for row in history):
                for i, row in enumerate(history):
                    cleaned = _clean(row)
                    it = _pos_int(cleaned.get('iteration', cleaned.get('iter')))
                    cleaned['iteration'] = i + 1 if it is None else it
                    records.append(cleaned)
            else:
                numeric_vals = []
                valid_nums = True
                for item in history:
                    if isinstance(item, bool):
                        valid_nums = False
                        break
                    try:
                        fv = float(item)
                    except (TypeError, ValueError):
                        valid_nums = False
                        break
                    if not math.isfinite(fv):
                        valid_nums = False
                        break
                    numeric_vals.append(fv)
                if valid_nums and numeric_vals:
                    if diagnostics.get('solver') == 'dey_smoothed_multiplicative':
                        records = [{'iteration': i + 1, 'relative_change': v} for i, v in enumerate(numeric_vals)]
                    elif 'normal_residual' in diagnostics:
                        iters = _pos_int(native.get('iterations'))
                        start = 0 if iters is not None and len(numeric_vals) == iters + 1 else 1
                        records = [{'iteration': i + start, 'residual_norm': v} for i, v in enumerate(numeric_vals)]
        if not records and isinstance(diagnostics.get('poisson_nll_history'), list) and diagnostics['poisson_nll_history']:
            p_vals = []
            for i, item in enumerate(diagnostics['poisson_nll_history']):
                if isinstance(item, bool):
                    continue
                try:
                    fv = float(item)
                except (TypeError, ValueError):
                    continue
                if math.isfinite(fv):
                    p_vals.append({'iteration': i + 1, 'objective': fv})
            records = p_vals
        if records:
            final_header = {
                **header,
                'supported': True,
                'source': 'completed trajectory',
                'is_closed_form': False,
                'max_iterations': max_iterations if max_iterations is not None else _pos_int(diagnostics.get('iterations_requested')),
            }
            _write_trace(final_header, records)
except Exception:
    pass

print(json.dumps({'status': result.status, 'stopping_reason': result.stopping_reason}))
'''


def run(backend, run, public_source, config):
    output = Path(run.output_dir) / 'numeric/backend'
    completed = backend.command_runner(
        [backend.interpreter(), '-c', RUN, str(public_source), str(config), str(output),
         backend.modality, run.algorithm_id or run.algorithm, run.inputs.get('device', 'cpu'),
         run.inputs.get('iteration_unit') or ''],
        cwd=backend.root, env=backend.environment(run.inputs.get('cpu_threads', 1)), timeout_s=run.seconds)
    return {'reconstruction': output / 'reconstruction.npy', 'directory': output,
            'returncode': completed.returncode, 'result_file': output / 'result.json'}
