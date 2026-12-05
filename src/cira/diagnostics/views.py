"""One authorized, bounded numerical view for images, features and physical profiles."""
from pathlib import Path
from typing import Literal
import json
import numpy as np
from pydantic import Field
from ..models import Model


class ViewSpec(Model):
    run_id: str
    evaluation_id: str | None = None
    field: Literal['image','reference','error','residual','difference'] = 'image'
    baseline_id: str | None = None
    max_size: int = Field(default=256,ge=16,le=512)
    slice: int | None = Field(default=None,ge=0)
    roi: list[float] | None = Field(default=None,min_length=4,max_length=4)
    start: list[float] | None = Field(default=None,min_length=2,max_length=2)
    end: list[float] | None = Field(default=None,min_length=2,max_length=2)
    samples: int = Field(default=256,ge=2,le=2048)


def arrays(service, study_id, run_id, evaluation_id=None):
    from .service import diagnostic_result
    run,result=diagnostic_result(service,study_id,run_id,evaluation_id)
    path=result.artifacts.get('panels_arrays')
    if not path:return None,None
    path=Path(path).resolve()
    if not path.is_relative_to(Path(run.output_dir).resolve()):raise PermissionError('Array is outside published run')
    metadata=json.loads(Path(result.artifacts['panels']).read_text(encoding='utf-8'))
    metadata['protocol']=run.evaluation.model_dump(mode='json')
    with np.load(path,allow_pickle=False) as values:
        data={name:values[name] for name in values.files}
    return data,metadata


def view(service, study_id, spec):
    spec=ViewSpec.model_validate(spec)
    data,meta=arrays(service,study_id,spec.run_id,spec.evaluation_id)
    if data is None:return {'status':'unavailable','reason':'no_published_arrays'}
    field=spec.field
    if field in {'reference','error'} and 'reference' not in data:return {'status':'unavailable','reason':'reference_unavailable'}
    image=data['image']
    if field=='error':image=image-data['reference']
    elif field=='difference':
        if not spec.baseline_id:raise ValueError('Difference requires a baseline')
        from ..compare import compare
        if not compare(service.store,[spec.baseline_id,spec.run_id])['compatible']:raise ValueError('Difference requires comparable protocols and inputs')
        baseline,_=arrays(service,study_id,spec.baseline_id)
        if baseline is None:return {'status':'unavailable','reason':'baseline_arrays_unavailable'}
        image=image-baseline['image']
    elif field!='image':
        if field not in data:return {'status':'unavailable','reason':field+'_unavailable'}
        image=data[field]
    mask=data.get('valid_mask') if field=='residual' else None
    if image.ndim==3:
        index=spec.slice if spec.slice is not None else image.shape[0]//2
        if index>=image.shape[0]:raise ValueError('Slice outside volume')
        image=image[index]
    spacing=meta['spatial'].get('spacing',meta['spatial'].get('spacing_m'))
    origin=meta['spatial'].get('origin',meta['spatial'].get('origin_m'))
    spatial=field!='residual'
    coordinate_units=meta['spatial'].get('coordinate_units','m') if spatial else 'channel'
    units=meta['spatial']['units'] if spatial else meta.get('residual',{}).get('units','unknown')
    y0,x0=origin if spatial else (0.,0.); dy,dx=spacing if spatial else (1.,1.)
    extent=[x0,x0+image.shape[1]*dx,y0,y0+image.shape[0]*dy]
    if spec.start is not None and spec.end is not None:
        xs=np.linspace(spec.start[0],spec.end[0],spec.samples);ys=np.linspace(spec.start[1],spec.end[1],spec.samples)
        cols=(xs-x0)/dx-.5;rows=(ys-y0)/dy-.5
        # Physical coordinates can round just beyond the first/last pixel center.
        tolerance = 1e-9  # In pixel coordinates, far below a resolvable displacement.
        if np.any(cols < -tolerance) or np.any(cols > image.shape[1]-1+tolerance) or np.any(rows < -tolerance) or np.any(rows > image.shape[0]-1+tolerance):
            raise ValueError('Profile is outside pixel-center bounds')
        cols = np.clip(cols, 0, image.shape[1]-1)
        rows = np.clip(rows, 0, image.shape[0]-1)
        r=np.minimum(np.floor(rows).astype(int),image.shape[0]-2);c=np.minimum(np.floor(cols).astype(int),image.shape[1]-2)
        r=np.maximum(r,0);c=np.maximum(c,0);a=rows-r;b=cols-c
        values=(1-a)*(1-b)*image[r,c]+a*(1-b)*image[np.minimum(r+1,image.shape[0]-1),c]+(1-a)*b*image[r,np.minimum(c+1,image.shape[1]-1)]+a*b*image[np.minimum(r+1,image.shape[0]-1),np.minimum(c+1,image.shape[1]-1)]
        return {'status':'available','run_id':spec.run_id,'field':field,'x':np.hypot(xs-xs[0],ys-ys[0]).tolist(),'values':values.tolist(),'units':units,'coordinate_units':coordinate_units,'interpolation':'bilinear','view':spec.model_dump()}
    if spec.roi:
        x1,x2,y1,y2=spec.roi
        col1,col2=max(0,int((x1-x0)/dx)),min(image.shape[1],int(np.ceil((x2-x0)/dx)))
        row1,row2=max(0,int((y1-y0)/dy)),min(image.shape[0],int(np.ceil((y2-y0)/dy)))
        if col1>=col2 or row1>=row2:raise ValueError('ROI is empty')
        image=image[row1:row2,col1:col2]
        if mask is not None:mask=mask[row1:row2,col1:col2]
        extent=[x0+col1*dx,x0+col2*dx,y0+row1*dy,y0+row2*dy]
    step=max(1,int(np.ceil(max(image.shape)/spec.max_size)))
    shown=image[::step,::step].astype(float)
    if mask is not None:shown=np.where(mask[::step,::step],shown,np.nan)
    valid=shown[np.isfinite(shown)]
    return {'status':'available','run_id':spec.run_id,'field':field,'view':spec.model_dump(),'shape':list(image.shape),
        'data':[[float(v) if np.isfinite(v) else None for v in row] for row in shown],'extent':extent,
        'units':units,'coordinate_units':coordinate_units,
        'range':[float(valid.min()),float(valid.max())] if valid.size else None,'visual_sampling':{'method':'stride','step':step},
        'feature_version':meta['schema_version'],'evaluation':meta['protocol'],
        'source_refs':[{'kind':'evaluation','id':spec.evaluation_id}] if spec.evaluation_id else [{'kind':'artifact','id':spec.run_id+':panels_arrays'}]}
