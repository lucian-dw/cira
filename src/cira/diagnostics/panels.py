"""Five scientific views with array provenance and explicit unavailable panels."""
from pathlib import Path
import json
import numpy as np
from ..config import write_json
from .trajectory import select_trace


def panels(image, *, reference=None, residual=None, valid_mask=None, trajectory=(), spacing=(1.,1.),
           origin=(0.,0.), units='m/s', coordinate_units='m', residual_units='s',
           residual_axes=('tx','rx'), input_ids=(), output, data_class='synthetic_public',
           foreground_mask=None, primary_region='full_image', regional_metrics=None,
           residual_reason='No published observation residual', observation_diagnostics=None):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    image=np.asarray(image,dtype=float)
    if image.ndim!=2 or not np.isfinite(image).all():
        raise ValueError('Panels require a finite 2D reconstruction')
    if len(spacing)!=2 or len(origin)!=2 or not np.isfinite([*spacing,*origin]).all() or min(spacing)<=0:
        raise ValueError('Panels require a finite positive 2D grid')
    output=Path(output); output.mkdir(parents=True,exist_ok=True)
    if reference is not None:
        reference=np.asarray(reference,dtype=float)
        if reference.shape!=image.shape:
            raise ValueError('Reference and reconstruction grids differ')
    if foreground_mask is not None:
        foreground_mask=np.asarray(foreground_mask,dtype=bool)
        if foreground_mask.shape!=image.shape:
            raise ValueError('Foreground and reconstruction grids differ')
    row=image.shape[0]//2
    coordinate=origin[1]+(np.arange(image.shape[1])+.5)*spacing[1]
    window=np.outer(np.hanning(image.shape[0]),np.hanning(image.shape[1]))
    spectrum=np.abs(np.fft.fftshift(np.fft.fft2((image-image.mean())*window)))**2
    fy,fx=np.fft.fftshift(np.fft.fftfreq(image.shape[0],spacing[0])),np.fft.fftshift(np.fft.fftfreq(image.shape[1],spacing[1]))
    radius=np.hypot(fy[:,None],fx[None,:]); bins=np.linspace(0,radius.max(),min(image.shape)//2+1)
    indices=np.minimum(np.digitize(radius.ravel(),bins)-1,len(bins)-2)
    power=np.bincount(indices,weights=spectrum.ravel(),minlength=len(bins)-1)
    count=np.bincount(indices,minlength=len(bins)-1)
    radial=power/np.maximum(count,1)
    residual_array=np.asarray(residual) if residual is not None else None
    if residual_array is not None:
        valid_mask=np.isfinite(residual_array)&(np.asarray(valid_mask,dtype=bool) if valid_mask is not None else True)
        observed_residual=residual_array[valid_mask]
    else:
        observed_residual=None
    frequency_units='cycles/'+coordinate_units
    features={'schema_version':'irh.panels.v2','input_ids':list(input_ids),'data_class':data_class,
        'spatial':{'axes':['y','x'],'units':units,'coordinate_units':coordinate_units,
                   'spacing':list(spacing),'origin':list(origin),'shape':list(image.shape),
                   'range':[float(image.min()),float(image.max())],'reference_available':reference is not None},
        'profile':{'row':row,'y':origin[0]+(row+.5)*spacing[0],'x':coordinate.tolist(),
                   'coordinate_units':coordinate_units,'units':units,'values':image[row].tolist(),
                   'contrast':float(np.ptp(image[row])),'max_neighbor_jump':float(np.max(np.abs(np.diff(image[row])))) if image.shape[1]>1 else None},
        'spectrum':{'units':frequency_units,'window':'2D Hann','normalization':'sum of squared FFT amplitudes per radial-bin pixel',
                    'frequency':((bins[:-1]+bins[1:])/2).tolist(),'radial_energy':radial.tolist()},
        'residual':{'status':'available' if residual is not None else 'unavailable', 'units':residual_units,
                    'reason':None if residual is not None else residual_reason,
                    'axes':list(residual_axes),'valid_channels':int(observed_residual.size) if residual is not None else 0,
                    'rms':float(np.sqrt(np.mean(observed_residual**2))) if residual is not None and observed_residual.size else None},
        'dynamics':select_trace(list(trajectory)), 'interpretation':'observations only; no causal diagnosis implied'}
    features['evaluation']={'primary_region':primary_region,'regions':regional_metrics or {}}
    features['observation_diagnostics']=observation_diagnostics or {'status':'unavailable','reason':'No published measurement statistics'}
    features['capabilities']={
        'reference_error':{'status':'available' if reference is not None else 'unavailable',
                           'reason':None if reference is not None else 'ground_truth_unavailable'},
        'observation_residual':{'status':features['residual']['status'],'reason':features['residual']['reason']},
        'spatial_spectrum':{'status':'available','scope':'reconstruction only; not waveform or residual spectrum'},
        'waveform_fit':{'status':'unavailable','reason':'No matched observed/predicted waveform arrays published'},
    }
    if coordinate_units=='m':
        # Compatibility aliases are only emitted when the grid really is metric.
        features['spatial'].update(spacing_m=list(spacing),origin_m=list(origin))
        features['profile'].update(y_m=features['profile']['y'],x_m=features['profile']['x'])
    frequencies=np.array(features['spectrum']['frequency'])
    edges=np.linspace(0,float(radius.max()),5)
    bands=[(0,100),(100,250),(250,500),(500,1000)] if coordinate_units=='m' else list(zip(edges[:-1],edges[1:]))
    features['spectrum']['bands']=[{'low':low,'high':high,'energy':float(radial[(frequencies>=low)&(frequencies<high)].sum())} for low,high in bands]
    features['spectrum']['band_units']=frequency_units
    features['profile']['derivative_definition']='first difference / grid spacing; no smoothing'
    features['profile']['max_abs_derivative']=float(np.max(np.abs(np.diff(image[row])))/spacing[1]) if image.shape[1]>1 else None
    features['profile']['derivative_units']=units+'/'+coordinate_units
    correlations=[]
    if residual_array is not None and residual_array.ndim==2:
        mask=np.asarray(valid_mask,dtype=bool) if valid_mask is not None else np.isfinite(residual_array)
        for axis,name in enumerate(residual_axes):
            left=np.take(residual_array,range(residual_array.shape[axis]-1),axis=axis)
            right=np.take(residual_array,range(1,residual_array.shape[axis]),axis=axis)
            paired=np.take(mask,range(mask.shape[axis]-1),axis=axis)&np.take(mask,range(1,mask.shape[axis]),axis=axis)
            a,b=left[paired],right[paired]
            value=float(np.corrcoef(a,b)[0,1]) if a.size>2 and a.std()>0 and b.std()>0 else None
            correlations.append({'axis':name,'lag':1,'pairs':int(a.size),'correlation':value,'status':'measured' if value is not None else 'insufficient_variation'})
    features['residual'].update(correlation=correlations,noise_model='not_declared',whitening='none')
    features['dynamics']['curve_semantics']='native_iteration_history'
    features['dynamics']['status']='available' if trajectory else 'unavailable'
    fig,axes=plt.subplots(2,3,figsize=(13,7),constrained_layout=True)
    common=[float(min(image.min(),reference.min() if reference is not None else image.min())),float(max(image.max(),reference.max() if reference is not None else image.max()))]
    extent=(origin[1],origin[1]+image.shape[1]*spacing[1],origin[0],origin[0]+image.shape[0]*spacing[0])
    shown=axes[0,0].imshow(image,origin='lower',extent=extent,vmin=common[0],vmax=common[1],cmap='viridis')
    axes[0,0].set_title('Reconstruction ('+units+')'); fig.colorbar(shown,ax=axes[0,0])
    if foreground_mask is not None and foreground_mask.any() and not foreground_mask.all():
        axes[0,0].contour(foreground_mask,levels=[.5],colors='white',linewidths=.7,origin='lower',extent=extent)
    if reference is not None:
        error=image-reference; bound=max(float(np.abs(error).max()),1e-12)
        fig.colorbar(axes[0,1].imshow(error,origin='lower',extent=extent,cmap='coolwarm',vmin=-bound,vmax=bound),ax=axes[0,1])
        features['spatial']['rmse']=float(np.sqrt(np.mean(error**2)))
    else:
        axes[0,1].text(.5,.5,'Reference unavailable',ha='center')
    axes[0,1].set_title('Error ('+units+')')
    axes[0,2].plot(coordinate,image[row],label='reconstruction')
    if reference is not None:axes[0,2].plot(coordinate,reference[row],label='reference')
    axes[0,2].legend(); axes[0,2].set_title('Fixed line profile'); axes[0,2].set_xlabel('x ('+coordinate_units+')')
    axes[1,0].plot(features['spectrum']['frequency'],radial); axes[1,0].set_title('Radial spectrum'); axes[1,0].set_xlabel(frequency_units)
    if residual is not None:
        shown_residual=np.ma.masked_where(~np.asarray(valid_mask,dtype=bool),residual_array) if valid_mask is not None else residual_array
        fig.colorbar(axes[1,1].imshow(np.atleast_2d(shown_residual),aspect='auto',cmap='coolwarm'),ax=axes[1,1])
    else:axes[1,1].text(.5,.5,'Observation residual unavailable',ha='center')
    axes[1,1].set_title('Observation residual ('+residual_units+')')
    trace=features['dynamics']['records']
    trace_field=next((key for key in ('residual_norm','data_misfit','objective')
                      if any(isinstance(r.get(key),(int,float)) and np.isfinite(r[key]) for r in trace)),None)
    measured=[r for r in trace if trace_field and isinstance(r.get(trace_field),(int,float)) and np.isfinite(r[trace_field])]
    if measured:
        axes[1,2].plot([r['iter'] for r in measured],[r[trace_field] for r in measured],marker='.')
        axes[1,2].set_ylabel(trace_field)
    else:
        axes[1,2].text(.5,.5,'No measured convergence series',ha='center')
    features['dynamics'].update(plotted_quantity=trace_field,plotted_points=len(measured))
    axes[1,2].set_title('Optimization dynamics'); axes[1,2].set_xlabel('native iteration')
    fig.savefig(output/'panels.png',dpi=140); plt.close(fig)
    write_json(output/'panels.json',features)
    np.savez_compressed(output/'panels-arrays.npz',image=image,profile=image[row],spectrum=spectrum,
                        **({'reference':reference} if reference is not None else {}),
                        **({'foreground_mask':foreground_mask} if foreground_mask is not None else {}),
                        **({'valid_mask':np.asarray(valid_mask)} if valid_mask is not None else {}),
                        **({'residual':residual_array} if residual is not None else {}))
    return {'panels':str(output/'panels.json'),'panels_image':str(output/'panels.png'),'panels_arrays':str(output/'panels-arrays.npz')}
