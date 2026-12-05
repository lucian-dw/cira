"""Connect trusted physics checks and panels to published run artifacts."""
import json
from pathlib import Path
import numpy as np
from ..config import write_json
from ..models import RunSpec, RunResult


def physics_probe(backend, public_source, reconstruction=None):
    probe=(Path(__file__).parents[1]/'resources/benchlab_physics_probe.py').read_text(encoding='utf-8')
    argv=[backend.interpreter(),'-c',probe,str(public_source)]
    if reconstruction is not None:argv.append(str(reconstruction))
    result=backend.command_runner(argv,cwd=backend.root,env=backend.environment(),timeout_s=30)
    return json.loads(result.stdout)


def diagnostic_geometry(run, settings, shape=None):
    """Image quantity, observation and coordinate units are distinct contracts.

    A metric such as PSNR does not change a sound-speed image into decibels.
    Without a declared physical image grid use pixel coordinates, never 1 metre.
    """
    problem=run.inputs.get('problem',{})
    observation=problem.get('observation',{})
    value={'units':problem.get('unknown',{}).get('units','unknown'),
           'spacing':(1.,1.),'origin':(0.,0.),'coordinate_units':'pixel',
           'residual_units':observation.get('units','unknown'),
           'residual_axes':('observation','channel')}
    if run.backend=='ct':
        value['residual_axes']=('angle','detector')
        if observation.get('domain') in {'line_integral','log_projection'}:
            value['residual_units']='dimensionless'
    elif run.backend == 'eit' and shape is not None:
        from ..backends.io import contained
        from ..backends.eit_case import public_data
        nodes = public_data(contained(run.inputs['source'], settings.data_root))['nodes']
        # Native raster samples include both endpoints of the physical mesh.
        spacing = np.ptp(nodes, axis=0)[::-1] / (np.asarray(shape) - 1)
        value.update(spacing=spacing, origin=nodes.min(axis=0)[::-1] - spacing / 2,
                     coordinate_units='m', residual_axes=('channel', 'current_pattern'))
    elif run.backend in {'usct', 'fttt'}:
        import h5py
        from ..backends.io import contained,h5node
        value['residual_axes']=('tx','rx')
        source=Path(run.inputs['source'])
        if not source.is_absolute():source=Path(settings.data_root)/source
        with h5py.File(contained(source,settings.data_root),'r') as handle:
            grid=h5node(handle,'grid')
            spacing=grid.attrs.get('spacing_m')
            origin=grid.attrs.get('origin_m')
            if spacing is not None and len(spacing)==2:
                value.update(spacing=tuple(float(v) for v in spacing),
                             origin=tuple(float(v) for v in origin) if origin is not None else (0.,0.),
                             coordinate_units='m')
    return value


def generate(settings,run,result, *, record_dir=None):
    from ..evaluation import truth_and_grid
    from ..experiments.native import native_backend, frozen_settings
    from .panels import panels
    from .projection import display_projection
    if run.evaluation.partition=='private_test':
        return {}  # Heldout panels remain in the restricted evaluator domain.
    destination=Path(record_dir or run.output_dir)
    reconstruction=result.artifacts.get('diagnostic_array')
    if not reconstruction:return {}
    image=np.load(reconstruction,allow_pickle=False)
    truth = None if run.backend == 'eit' else truth_and_grid(run, settings.data_root)[0]
    axes = run.inputs.get('output_axes', ['y', 'x'])
    representation = 'magnitude' if run.backend == 'mri' else 'real'
    image, display = display_projection(image, axes, representation)
    display['evaluation_mode'] = run.evaluation.mode
    if truth is not None:
        truth, _ = display_projection(truth, axes, representation)
    residual=None; valid_mask=None; geometry=diagnostic_geometry(run,settings,image.shape)
    observation_diagnostics=result.validation.get('observation_diagnostics', {})
    residual_reason='No compatible forward-residual adapter is available for this method'
    if run.backend == 'eit':
        with np.load(result.artifacts['voltage_residuals'], allow_pickle=False) as data:
            residual, valid_mask = data['residual'], data['mask']
    if run.backend=='usct' and (run.algorithm_id or run.algorithm).startswith('straight_'):
        backend=native_backend(frozen_settings(settings, run.inputs),'usct')
        if backend.current_api:
            probe=physics_probe(backend,Path(run.output_dir)/'numeric/staging/case.h5',reconstruction)
            residual=probe.get('residual')
            geometry.update(spacing=probe['spacing'],origin=probe['origin'],coordinate_units='m',residual_units='s')
            valid_mask=probe.get('valid_mask')
            observation_diagnostics={'status':'available','source':'published reconstruction through installed straight-ray operator',
                                     'independently_verified':True,'domain':'features','units':'s',
                                     'statistics':{'all_valid':probe.get('residual_statistics',{})}}
            # Masked channels are explicitly represented; zero is not a measured residual there.
            write_json(destination/'physics-validation.json',probe)
            result.artifacts['physics_validation']=str(destination/'physics-validation.json')
    trace=[]
    curve=result.artifacts.get('curve')
    if curve:
        values=json.loads(Path(curve).read_text(encoding='utf-8')).get('residual',[])
        trace=[{'iter':i+1,'residual_norm':v} for i,v in enumerate(values)]
    if result.artifacts.get('trajectory'):
        trace=[{**row, 'iter':row['iteration']} for row in
               json.loads(Path(result.artifacts['trajectory']).read_text(encoding='utf-8'))['records']]
    mask_path=result.artifacts.get('foreground_mask')
    foreground=np.load(mask_path,allow_pickle=False) if mask_path else None
    if foreground is not None:
        foreground, _ = display_projection(foreground, axes)
    artifacts = panels(image,reference=truth,residual=residual,valid_mask=valid_mask,trajectory=trace,**geometry,
                  foreground_mask=foreground,primary_region=run.evaluation.region,
                  regional_metrics=result.validation.get('regional_metrics'),residual_reason=residual_reason,
                  observation_diagnostics=observation_diagnostics,
                  input_ids=[run.run_id,run.manifest_id,run.evaluation.protocol_id],output=destination/'diagnostics',
                  data_class=run.inputs.get('data_class','synthetic_public'))
    if display and artifacts.get('panels'):
        path = Path(artifacts['panels'])
        value = json.loads(path.read_text(encoding='utf-8'))
        value['display'] = display
        if run.backend != 'eit':
            value['spatial']['rmse_scope'] = 'displayed_slice_' + display['representation']
        write_json(path, value)
    return artifacts


def diagnostic_result(service,study_id,run_id,evaluation_id=None):
    """Select one authorized run or evaluation record for every diagnostic view."""
    from ..evidence import EvidenceResolver
    resolver=EvidenceResolver(service,study_id)
    resolver.require([{'kind':'run','id':run_id}])
    job=service.store.job(run_id)
    run=RunSpec.model_validate_json(job['spec'])
    result=RunResult.model_validate_json(job['result'])
    if run.evaluation.partition=='private_test':
        raise PermissionError('Private-test panels are not published')
    if evaluation_id:
        record=resolver.require([{'kind':'evaluation','id':evaluation_id}])[0]['value']
        if record['run_id']!=run_id:
            raise ValueError('Evaluation does not belong to this run')
        from ..models import EvaluationProtocol
        run.evaluation=EvaluationProtocol.model_validate(record['evaluation']['protocol'])
        result.artifacts=record['artifacts']
    return run,result


def read_panels(service,study_id,run_id,evaluation_id=None):
    _,result=diagnostic_result(service,study_id,run_id,evaluation_id)
    path=result.artifacts.get('panels')
    if not path:return {'status':'unavailable','reason':'No published five-panel diagnostics for this run'}
    return json.loads(Path(path).read_text(encoding='utf-8'))
