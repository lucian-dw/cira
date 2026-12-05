"""Thin JSON discovery and subprocess wrappers; no solver code or global imports."""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import sys
import tempfile

import yaml

from .command import run_command
from .io import h5node, read_json
from .parameters import project_parameter_fields


@dataclass
class Description:
    value: dict

    def model_dump(self, **kwargs):
        return self.value


def legacy_ct_description(records, algorithm, variant=None):
    """Project an already discovered CT record without another native process."""
    record = next((item for item in records if item['name'] == algorithm), None)
    if record is None:
        raise ValueError(f'Unknown CT solver: {algorithm}')
    if variant and variant not in record['geometry_types']:
        raise ValueError('Unsupported CT physics variant')
    selected_variant = variant or record['geometry_types'][0]
    fields, required = project_parameter_fields(
        record.get('parameters', []), excluded={'num_iterations', 'seed', *record.get('parameter_aliases', {})})
    defaults = {field['name']: field['default'] for field in record.get('parameters', [])
                if field['name'] in fields and field.get('default') is not None}
    return {**record, 'algorithm_id': algorithm, 'variant': selected_variant,
            'supported_physics_models': record['geometry_types'],
            'required_observations': {'all_of': ['measurement/y_observed'], 'any_of': []},
            'iteration_unit': 'closed_form_reconstruction' if algorithm in {'fbp', 'fdk'} else 'solver_iteration',
            'compute_budget': {'separate_from_parameters': True, 'deadline_semantics': 'external hard wall-clock',
                              'iteration_control': None if algorithm in {'fbp', 'fdk'} else 'max_iterations'},
            'deterministic_status': 'fixed_input_seed_and_numerical_environment',
            'runtime_availability': 'not_checked_static_description',
            'config_schema': {'type': 'object', 'properties': fields, 'required': required},
            'default_parameters': defaults}


USCT_CONFIG = r'''
import json, sys
from usctbench.algorithms.configuration import parameter_model, validate_algorithm_config
from usctbench.core.algorithm_specs import SPECS
from usctbench.core.schema import AlgorithmConfig
payload = json.loads(sys.argv[1])
name = payload['name']
v = SPECS[name].variant(payload.get('variant'))
parameters = payload['parameters']
for key, value in v.selectors.items():
    if key in parameters and parameters[key] != value:
        raise ValueError('parameter conflicts with selected physics variant: ' + key)
    parameters[key] = value
model = parameter_model(name, parameters)
schema = model.model_json_schema()['properties']
for key, permission in payload['permissions'].items():
    field = schema.get(key)
    if field is None or field.get('exposure') == 'internal':
        raise ValueError('unavailable/internal parameter: ' + key)
    if field.get('exposure') == 'advanced' and permission != 'advanced':
        raise ValueError('advanced approval required: ' + key)
unknown = parameters.keys() - schema.keys()
if unknown:
    raise ValueError('parameters must not contain run controls or auxiliary fields: ' + str(sorted(unknown)))
if not v.online_controls:
    raise ValueError('capability unavailable: this variant has no separated native run-control interface')
config = validate_algorithm_config(name, AlgorithmConfig(name=name, parameters=parameters,
    run_controls=payload['run_controls']))
# Native kernels may synthesize legacy iteration aliases; the owned interface keeps controls separate.
clean = {key: value for key, value in config.parameters.items() if key in schema}
config = config.model_copy(update={'parameters': clean})
print(json.dumps({'config': config.model_dump(mode='json'), 'variant': v.id,
                  'parameter_schema': model.model_json_schema()}, allow_nan=False))
'''
CT_CONFIG = r'''
import json, sys, tempfile, yaml
from pathlib import Path
from inv_framework.ct_runtime import load_algorithm_config
from inv_framework.solvers.specs import SOLVER_SPECS
name, parameters, _ = load_algorithm_config(sys.argv[2], expected_solver=sys.argv[1])
aliases = SOLVER_SPECS[name].metadata.get('parameter_aliases', {})
# The native registry expands nullable defaults that the CLI input parser cannot
# read back (e.g. subset_count). Keep explicit nullable bounds: null can override
# a solver's nonnegative default. Serialize canonical names only.
clean = {k:v for k,v in parameters.items() if k not in aliases and
         (v is not None or k in {'min_value', 'max_value'})}
config = {'schema_version': 1, 'name': name, 'parameters': clean}
with tempfile.TemporaryDirectory() as directory:
    path = Path(directory) / 'roundtrip.yaml'
    path.write_text(yaml.safe_dump(config), encoding='utf-8')
    _, repeated, _ = load_algorithm_config(path, expected_solver=name)
if repeated != parameters:
    raise ValueError('CT canonical serialization changes native parameter semantics')
print(json.dumps(config, allow_nan=False))
'''
USCT_CONFIG_CURRENT = r'''
import json, sys
from usctbench import prepare_config, get_algorithm_entry
payload = json.loads(sys.argv[1])
entry = get_algorithm_entry(payload['name'])
variant = entry.specification.variant(payload.get('variant'))
parameters = {**payload['parameters'], **variant.selectors}
for key, value in variant.selectors.items():
    if key in payload['parameters'] and payload['parameters'][key] != value:
        raise ValueError('parameter conflicts with selected physics variant: ' + key)
model = entry.parameter_model(parameters)
schema = model.model_json_schema()['properties']
for key, permission in payload['permissions'].items():
    field = schema.get(key)
    if field is None or field.get('exposure') == 'internal':
        raise ValueError('unavailable/internal parameter: ' + key)
    if field.get('exposure') == 'advanced' and permission != 'advanced':
        raise ValueError('advanced approval required: ' + key)
config = prepare_config(payload['name'], {'name':payload['name'], 'parameters':parameters,
    'run_controls':payload['run_controls']})
print(json.dumps({'config':config.model_dump(mode='json', exclude_none=True), 'variant':variant.id,
    'parameter_schema':model.model_json_schema()}, allow_nan=False))
'''
USCT_CASE = r'''
import json, sys, yaml, importlib.util
from usctbench.core.io import read_case_hdf5
from usctbench.core.schema import AlgorithmConfig
from usctbench.core.algorithm_specs import SPECS, case_capabilities
name, variant, case_path, config_path = sys.argv[1:]
v = SPECS[name].variant(variant)
with open(config_path, encoding='utf-8') as _cfg_stream:
    config = AlgorithmConfig.model_validate(yaml.safe_load(_cfg_stream))
missing = [item for item in v.runtime_requirements if importlib.util.find_spec(item) is None]
if name == 'fwi_wust':
    import tempfile
    from usctbench.algorithms.fwi.runtime import WUSTClient, Deadline
    with tempfile.TemporaryDirectory() as folder:
        runtime = WUSTClient(config.deployment, Deadline(15), folder).admit()
    missing = []

result = case_capabilities(name, read_case_hdf5(case_path), variant=variant,
    config=config, runtime_available=not missing)
result['missing_runtime_requirements'] = missing
print(json.dumps(result, allow_nan=False))
'''

USCT_RUN = r'''
import json, math, os, runpy, sys, time, yaml
from pathlib import Path

out_dir, algorithm, config_path, case_path = sys.argv[1:5]
cli_args = sys.argv[5:]
out_path = Path(out_dir)
out_path.mkdir(parents=True, exist_ok=True)
trace_path = out_path / 'numerical-progress.jsonl'

def _num(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None

def _pos_int(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        iv = int(value)
    except (TypeError, ValueError):
        return None
    return iv if iv >= 0 else None

def _format_freq_note(freqs):
    if not isinstance(freqs, (list, tuple)) or not freqs:
        return None
    vals = [v for v in (_num(item) for item in freqs) if v is not None and v > 0]
    if not vals:
        return None
    lo, hi = min(vals), max(vals)
    unique_count = len(set(vals))
    if hi >= 1000.0:
        span = f'{lo / 1000.0:g}\u2013{hi / 1000.0:g} kHz' if lo != hi else f'{lo / 1000.0:g} kHz'
    else:
        span = f'{lo:g}\u2013{hi:g} Hz' if lo != hi else f'{lo:g} Hz'
    if unique_count < len(vals):
        return f'{unique_count} \u4e2a\u9891\u6bb5\uff08{len(vals)} \u6b21\u66f4\u65b0\uff09\u00b7 {span}'
    return f'{len(vals)} \u4e2a\u9891\u6bb5 \u00b7 {span}'

cfg = {}
try:
    cfg = yaml.safe_load(Path(config_path).read_text(encoding='utf-8')) or {}
except Exception:
    cfg = {}
params = cfg.get('parameters') if isinstance(cfg.get('parameters'), dict) else {}
controls = cfg.get('run_controls') if isinstance(cfg.get('run_controls'), dict) else {}
max_iterations = _pos_int(controls.get('max_iterations'))

_units = {
    'straight_cgls': 'cgls_step',
    'straight_sirt': 'full_sweep',
    'straight_sart': 'full_sweep',
    'bent_ray_gn': 'Gauss-Newton outer step',
    'fwi_wust': 'frequency_schedule_update',
}
if algorithm == 'born':
    variant_hint = str(params.get('variant') or '')
    mode_hint = str(params.get('mode') or '')
    iteration_unit = (
        'Ray-Born CGLS step'
        if (variant_hint.endswith('_fixed') or mode_hint == 'fixed_background')
        else 'Ray-Born outer step'
    )
else:
    iteration_unit = _units.get(algorithm, 'iteration')

stage_note = None
if algorithm == 'fwi_wust':
    freqs = params.get('frequency_schedule_hz')
    if not freqs:
        try:
            import h5py
            with h5py.File(case_path, 'r') as h5:
                if 'measurement/frequencies_hz' in h5:
                    freqs = h5['measurement/frequencies_hz'][()].tolist()
        except Exception:
            freqs = None
    stage_note = _format_freq_note(freqs)

header = {
    'supported': algorithm != 'fwi_wust',
    'algorithm_id': algorithm,
    'iteration_unit': iteration_unit,
    'max_iterations': max_iterations,
    'is_closed_form': False,
    'started_at': time.time(),
    'stage_note': stage_note,
}

def _write_header(payload, *, allow_direct=True):
    line = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(',', ':')) + '\n'
    tmp = trace_path.with_suffix('.jsonl.tmp')
    try:
        with tmp.open('w', encoding='utf-8') as handle:
            handle.write(line)
            handle.flush()
        os.replace(tmp, trace_path)
        return True
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        if not allow_direct:
            return False
        try:
            with trace_path.open('w', encoding='utf-8') as handle:
                handle.write(line)
                handle.flush()
            return True
        except OSError:
            return False

_write_header(header, allow_direct=True)
_written = [0]

try:
    import usctbench.core.stopping as _stopping
    _StopMonitor = _stopping.StopMonitor
    _orig_init = _StopMonitor.__init__
    _orig_observe = _StopMonitor.observe

    def _wrapped_init(self, *a, **kw):
        _orig_init(self, *a, **kw)
        try:
            unit = getattr(self, 'iteration_unit', None)
            policy = getattr(self, 'policy', None)
            pol_max = _pos_int(getattr(policy, 'max_iterations', None)) if policy is not None else None
            changed = False
            if unit and str(unit) != header.get('iteration_unit'):
                header['iteration_unit'] = str(unit)
                changed = True
            if pol_max is not None and pol_max != header.get('max_iterations'):
                header['max_iterations'] = pol_max
                changed = True
            if not header.get('supported'):
                header['supported'] = True
                changed = True
            if changed and _written[0] == 0:
                _write_header(header, allow_direct=False)
        except Exception:
            pass

    def _wrapped_observe(self, *a, **kw):
        prev_len = len(getattr(self, 'history', ()))
        result = _orig_observe(self, *a, **kw)
        try:
            history = getattr(self, 'history', None)
            if history is not None and len(history) > prev_len:
                row = history[-1]
                entry = {
                    'iteration': int(row['iteration']),
                    'elapsed_s': _num(row.get('elapsed_s')),
                    'residual_norm': _num(row.get('residual_norm')),
                    'relative_residual': _num(row.get('relative_residual')),
                    'objective': _num(row.get('objective')),
                    'relative_update': _num(row.get('relative_update')),
                    'stage_id': row.get('stage_id'),
                    'validation_relative_residual': _num(row.get('validation_relative_residual')),
                    'timestamp': time.time(),
                }
                line = json.dumps(entry, ensure_ascii=False, allow_nan=False, separators=(',', ':')) + '\n'
                with trace_path.open('a', encoding='utf-8') as handle:
                    handle.write(line)
                    handle.flush()
                _written[0] += 1
        except (OSError, ValueError, TypeError, KeyError):
            pass
        return result

    _StopMonitor.__init__ = _wrapped_init
    _StopMonitor.observe = _wrapped_observe
except Exception:
    pass

sys.argv = ['usctbench.cli', *cli_args]
runpy.run_module('usctbench.cli', run_name='__main__')
'''


class Benchlab:
    def __init__(self, root, modality, command_runner=run_command, settings=None, python_executable=None):
        self.python_executable = python_executable
        self.root = Path(root).resolve()
        self.modality = modality
        self.settings = settings
        self.command_runner = command_runner
        self.imaging_api = modality not in {'usct', 'fttt', 'eit'} and (self.root / 'inv_framework/runner.py').is_file()
        self.module = {'ct': 'inv_framework.cli', 'fttt': 'ftttbench', 'eit': 'eitbench'}.get(modality, 'usctbench.cli')
        self.current_api = modality == 'usct' and (self.root / 'src/usctbench/algorithms/parameters.py').is_file() and not (self.root / 'src/usctbench/algorithms/configuration.py').exists()
        required = self.root / ('inv_framework/capabilities.py' if self.imaging_api else
                                'inv_framework/ct_runtime.py' if modality == 'ct' else
                                f'src/{modality}bench/cli.py')
        if not required.is_file():
            raise FileNotFoundError(f'Benchlab source unavailable: {required}')

    def interpreter(self):
        if self.python_executable:
            return self.python_executable
        from .imaging import provider_id
        provider = provider_id(self.modality)
        if self.settings and provider in self.settings.backend_pythons:
            return self.settings.backend_pythons[provider]
        if self.settings and self.settings.backend_python:
            return self.settings.backend_python
        if getattr(sys, 'frozen', False):
            raise ValueError('Benchlab requires an external Python environment: configure backend_python, or connect the desktop app to your Linux Harness server.')
        return sys.executable

    def environment(self, threads=1):
        from ..experiments.worker import child_environment
        environment = child_environment() | {
            'PYTHONPATH': os.pathsep.join(filter(None, [str(self.root / 'src' if self.modality in {'usct', 'fttt', 'eit'} else self.root),
                                                      child_environment().get('PYTHONPATH', '')])),
            'PYTHONDONTWRITEBYTECODE': '1', 'HF_HUB_OFFLINE': '1', 'TRANSFORMERS_OFFLINE': '1',
            'OMP_NUM_THREADS': str(threads), 'MKL_NUM_THREADS': str(threads),
        }
        if self.settings:
            # Reuse font metadata across short-lived previews without inheriting
            # the desktop's credentials or caching scientific input arrays.
            cache = self.settings.workspace / 'cache' / 'matplotlib'
            cache.mkdir(parents=True, exist_ok=True)
            environment['MPLCONFIGDIR'] = str(cache)
            temporary = self.settings.workspace / 'tmp'
            temporary.mkdir(parents=True, exist_ok=True)
            environment['TMPDIR'] = str(temporary)
            extensions = self.settings.workspace / 'cache' / 'torch_extensions'
            extensions.mkdir(parents=True, exist_ok=True)
            environment['TORCH_EXTENSIONS_DIR'] = str(extensions)
        return environment

    def query(self, args, *, probe=None):
        command = [self.interpreter(), '-c', probe, *args] if probe else [self.interpreter(), '-m', self.module, *args]
        return json.loads(self.command_runner(command, cwd=self.root, env=self.environment(), timeout_s=30,
                                                   max_capture_bytes=8 * 1024 * 1024).stdout)

    def import_ct_source(self, source, destination, case_id, truth_unit='normalized_inverse_length'):
        """Prepare a private catalog without executing any reconstruction."""
        if self.modality != 'ct' or not self.imaging_api:
            raise ValueError('CT import requires the public imaging-lab API')
        script = Path(__file__).parents[1] / 'resources/ct_import.py'
        return json.loads(self.command_runner(
            [self.interpreter(), str(script), str(source), str(destination), case_id, truth_unit],
            cwd=self.root, env=self.environment(), timeout_s=60).stdout)

    def describe_algorithm(self, algorithm, variant=None, case=None):
        if self.modality == 'eit':
            from .eit import description
            result = description(self.query(['describe', algorithm]), variant)
            if case is not None:
                result['case_capability'] = self.describe_case(algorithm, result['variant'], case)
            return Description(result)
        if self.modality == 'fttt':
            from .fttt import description
            if variant and variant != algorithm:
                raise ValueError('FTTT variant must match the selected algorithm')
            result = description(self.query(['describe-algorithm', algorithm]))
            if case is not None:
                result['case_capability'] = self.describe_case(algorithm, result['variant'], case)
            return Description(result)
        if self.imaging_api:
            from .imaging import describe
            result = describe(self, algorithm, variant)
            if case is not None:
                result['case_capability'] = self.describe_case(algorithm, result['variant'], case)
            return Description(result)
        if self.modality == 'usct':
            args = ['describe-algorithm', algorithm] + ([] if self.current_api else ['--json'])
            if variant:
                args += ['--variant', variant]
            result = self.query(args)
            # Preserve all_of/any_of, iteration unit, budget and availability evidence verbatim.
            if case is not None:
                result['case_capability'] = self.describe_case(algorithm, result['variant'], case)
            return Description(result)
        records = self.query(['list-solvers', '--json'])
        result = legacy_ct_description(records, algorithm, variant)
        if case is not None:
            result['case_capability'] = self.describe_case(algorithm, result['variant'], case)
        return Description(result)

    def parameter_schema(self, algorithm, parameters):
        """Full native schema; the caller projects only explicitly approved fields."""
        imports = ('from usctbench import get_algorithm_entry\n'
                   'model = get_algorithm_entry(name).parameter_model(parameters)' if self.current_api else
                   'from usctbench.algorithms.configuration import parameter_model\n'
                   'model = parameter_model(name, parameters)')
        probe = 'import json, sys\nname, parameters = json.loads(sys.argv[1])\n' + imports + '\nprint(json.dumps(model.model_json_schema()))'
        return self.query([json.dumps([algorithm, parameters])], probe=probe)

    def describe_case(self, algorithm, variant, case):
        if self.settings is None:
            raise ValueError('Case-bound discovery needs deployment input roots')
        from .staging import stage_case
        selected = {**case, 'source': str(self.settings.input_path(case['source']))}
        with tempfile.TemporaryDirectory(dir=self.settings.workspace) as directory:
            directory = Path(directory)
            public = stage_case(selected, directory / 'public', self.settings.data_root)
            config = directory / 'algorithm.yaml'
            native = {'name': algorithm, 'parameters': case.get('parameters', {})}
            if self.modality in {'usct', 'fttt', 'eit'}:
                native, _ = self.resolve_config(algorithm, dict(native['parameters']),
                    case.get('run_controls', {'max_iterations': 3}), {}, variant, config)
            config.write_text(yaml.safe_dump(native), encoding='utf-8')
            if self.modality == 'ct' and self.imaging_api:
                from .model_resources import resolve_resources, stage_config
                selected['model_resources'] = resolve_resources(selected, native['parameters'], self.settings.data_root)
                config = stage_config(selected, config, public, directory)
            return self.capability(algorithm, variant, public, config, case.get('device', 'cpu'))

    def resolve_config(self, algorithm, parameters, controls, permissions, variant, config_path):
        if self.modality == 'eit':
            from .eit import resolve
            return resolve(self, algorithm, parameters, controls, variant)
        if self.modality == 'fttt':
            from .fttt import resolve
            return resolve(self, algorithm, parameters, controls, variant)
        if self.imaging_api:
            from .imaging import resolve
            return resolve(self, algorithm, parameters, variant)
        if self.modality == 'usct':
            payload = {'name': algorithm, 'variant': variant, 'parameters': parameters,
                       'run_controls': controls, 'permissions': permissions}
            result = self.query([json.dumps(payload, allow_nan=False)], probe=USCT_CONFIG_CURRENT if self.current_api else USCT_CONFIG)
            return result['config'], result['variant']
        return self.query([algorithm, str(config_path)], probe=CT_CONFIG), variant

    def capability(self, algorithm, variant, public_source, config_path, device):
        if self.modality == 'eit':
            from .eit import capability
            return capability(self, public_source, config_path, device)
        if self.modality == 'fttt':
            from .fttt import DRIVER
            return self.query([algorithm, str(public_source), str(config_path), device], probe=DRIVER)
        if self.imaging_api:
            from .imaging import capability
            return capability(self, algorithm, variant, public_source, config_path, device)
        description = self.describe_algorithm(algorithm, variant).model_dump()
        if self.modality == 'ct':
            metadata = read_json(public_source.parent / 'case/case.json')
            if metadata['geometry']['type'] not in description['geometry_types'] or metadata['dimension'] not in description['dimensions']:
                raise ValueError('CT geometry/dimension incompatible with selected solver')
            if algorithm == 'fdk':
                raise ValueError('FDK capability unavailable: ASTRA CUDA isolation is not validated in this deployment')
            return {'executable': True, 'algorithm': description, 'device': device,
                    'placeholder_use': 'shape checks and ignored native reporting only; solve receives observed measurements',
                    'runtime_availability': 'CT CLI import succeeded; solver execution pending'}
        import h5py
        with h5py.File(public_source, 'r') as handle:
            measurement = h5node(handle, 'measurement')
            required = description['required_observations']
            metadata=json.loads(handle.attrs.get('metadata_json','{}'))
            present = lambda name: bool(metadata.get('pressure_contract')) if name=='declared_pressure_convention' else h5node(measurement, name, optional=True) is not None
            if not all(present(name) for name in required['all_of']):
                raise ValueError('Missing required USCT observations')
            if required['any_of'] and not any(all(present(name) for name in group) for group in required['any_of']):
                raise ValueError('Missing a complete USCT observation alternative')
            if measurement.attrs['domain'] not in description['required_observation_domains']:
                raise ValueError('USCT observation domain incompatible with physics variant')
            if h5node(handle, 'geometry').attrs['type'] not in description['supported_geometries']:
                raise ValueError('USCT geometry incompatible with selected algorithm')
        probe = USCT_CASE.replace('config=config, runtime_available=not missing', 'runtime_available=not missing') if self.current_api else USCT_CASE
        context = self.query([algorithm, variant, str(public_source), str(config_path)], probe=probe)
        if context['missing_runtime_requirements']:
            raise ValueError(f"Missing runtime requirements: {context['missing_runtime_requirements']}")
        return {'executable': True, 'algorithm': description, 'case_context': context, 'device': device}

    def run(self, run, public_source, config):
        if self.modality == 'fttt':
            from .fttt import run as run_fttt
            return run_fttt(self, run, public_source, config)
        if self.imaging_api:
            from .imaging import run as run_imaging
            return run_imaging(self, run, public_source, config)
        algorithm = run.algorithm_id or run.algorithm
        output = Path(run.output_dir) / 'numeric/backend'
        args = ['run', algorithm, '--case', run.inputs['native_case_id'] if self.modality == 'ct' else str(public_source),
                '--config', str(config), '--out', str(output)]
        if self.modality == 'ct':
            args += ['--device', run.inputs.get('device', 'cpu'), '--data-root', str(public_source.parent)]
        if self.modality == 'usct':
            command = [self.interpreter(), '-c', USCT_RUN, str(output), algorithm, str(config), str(public_source), *args]
        else:
            command = [self.interpreter(), '-m', self.module, *args]
        completed = self.command_runner(command, cwd=self.root,
            env=self.environment(run.inputs.get('cpu_threads', 1)), timeout_s=run.seconds)
        if self.modality == 'usct' and not self.current_api:
            output = output / run.inputs['native_case_id']
        if self.modality == 'ct':
            # Load the tensor in the CT environment; the desktop evaluator needs
            # only a plain array, not a second bundled PyTorch installation.
            probe="import sys,numpy as np,torch;v=torch.load(sys.argv[1],map_location='cpu',weights_only=True)['reconstruction'];np.save(sys.argv[2],v.detach().cpu().numpy(),allow_pickle=False)"
            self.command_runner([self.interpreter(),'-c',probe,str(output/'reconstruction.pt'),str(output/'reconstruction.npy')],
                cwd=self.root,env=self.environment(),timeout_s=run.seconds)
            return {'reconstruction':output/'reconstruction.npy','directory':output,'returncode':completed.returncode}
        result = {'reconstruction': output / 'result.h5', 'directory': output, 'returncode': completed.returncode}
        if self.modality == 'eit':
            result['result_file'] = output / 'run.json'
        return result
