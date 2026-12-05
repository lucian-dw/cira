"""Method-aware checks. Raw probes accompany every numerical classification."""
from dataclasses import dataclass, field
from typing import Callable
import numpy as np
from ..scientific_contracts import ValidationProfile, ValidatorReport


@dataclass
class PhysicsAdapter:
    name: str
    input_shape: tuple
    output_shape: tuple
    forward: Callable
    adjoint: Callable | None = None
    objective: Callable | None = None
    gradient: Callable | None = None
    conventions: dict = field(default_factory=dict)
    dtype: str = 'float64'

    def capabilities(self):
        return {name:callable(getattr(self, name)) for name in ('forward','adjoint','objective','gradient')}


def validate(adapter, profile, *, point=None, calibration=None):
    profile = ValidationProfile.model_validate(profile)
    rng = np.random.default_rng(profile.seed)
    dtype = np.dtype(adapter.dtype)
    real_dtype = np.empty((), dtype=dtype).real.dtype
    tolerance = profile.tolerances[real_dtype.name]
    def sample(shape):
        value = rng.normal(size=shape)
        if dtype.kind == 'c':
            value = value + 1j*rng.normal(size=shape)
        return value.astype(dtype)
    reports=[]
    def record(check,status,reason,**measurements):
        reports.append(ValidatorReport(check=check,status=status,reason=reason,measurements=measurements,
            profile_id=profile.profile_id,inputs={'adapter':adapter.name,'dtype':dtype.name,'seed':profile.seed,
                                                'inner_product':profile.inner_product}).model_dump(mode='json'))
    for check in profile.checks:
        if check == 'conventions':
            conventions=adapter.conventions
            required=('input_units','output_units','axes')
            missing=[key for key in required if not conventions.get(key)]
            spacing=conventions.get('spacing_m')
            invalid_spacing=spacing is not None and any(not np.isfinite(v) or v<=0 for v in spacing)
            record(check,'fail' if missing or invalid_spacing else 'pass','Declared units/axes and positive grid spacing',missing=missing,conventions=conventions)
        elif check == 'adjoint':
            if adapter.adjoint is None:
                record(check,'not_applicable','Adapter does not declare an adjoint'); continue
            if dtype.kind=='c' and profile.inner_product!='hermitian':
                record(check,'fail','Complex operator requires an explicit Hermitian inner product'); continue
            errors=[]
            for _ in range(profile.probes):
                x,y=sample(adapter.input_shape),sample(adapter.output_shape)
                ax,aty=adapter.forward(x),adapter.adjoint(y)
                lhs,rhs=np.vdot(ax,y),np.vdot(x,aty)
                scale=np.linalg.norm(ax)*np.linalg.norm(y)+np.linalg.norm(x)*np.linalg.norm(aty)
                errors.append(float(abs(lhs-rhs)/max(scale,np.finfo(real_dtype).tiny)))
            record(check,'pass' if max(errors)<=tolerance else 'fail','Normalized dot-product identity',errors=errors,tolerance=tolerance)
        elif check == 'gradient':
            if not profile.smooth or adapter.objective is None or adapter.gradient is None:
                record(check,'not_applicable','Smooth objective/gradient not declared; select a method-specific test'); continue
            x=sample(adapter.input_shape) if point is None else np.asarray(point,dtype=dtype)
            curves=[]
            for _ in range(profile.probes):
                direction=sample(adapter.input_shape); direction/=np.linalg.norm(direction)
                steps=np.logspace(-1,-6,6)
                base=float(adapter.objective(x)); derivative=float(np.vdot(adapter.gradient(x),direction).real)
                errors=[abs(float(adapter.objective(x+h*direction))-base-h*derivative) for h in steps]
                floor=float(np.finfo(real_dtype).eps)*max(1,abs(base))*20
                slopes=[float(np.log(errors[i]/errors[i+1])/np.log(steps[i]/steps[i+1])) for i in range(len(steps)-1) if errors[i]>floor and errors[i+1]>floor]
                # Test the asymptotic interval before roundoff, across directions.
                valid=any(1.7<=slope<=2.3 for slope in slopes)
                curves.append({'steps':steps.tolist(),'remainders':errors,'slopes':slopes,'roundoff_floor':floor,'second_order':valid})
            status='pass' if all(c['second_order'] for c in curves) else 'inconclusive' if all(not c['slopes'] for c in curves) else 'fail'
            record(check,status,'First-order-corrected Taylor remainder should be second order before roundoff',curves=curves)
        elif check == 'calibration':
            if calibration is None:
                record(check,'inconclusive','No approved calibration fixture'); continue
            error=float(np.linalg.norm(adapter.forward(calibration['input'])-calibration['observed']))
            record(check,'pass' if error<=calibration['tolerance'] else 'fail','Forward calibration in declared observation units',error=error,tolerance=calibration['tolerance'])
        else:
            record(check,'not_applicable','No validator registered for this method check')
    return {'profile':profile.model_dump(mode='json'),'capabilities':adapter.capabilities(),'reports':reports,
            'admitted':not any(r['status']=='fail' for r in reports) or profile.failure_action=='warn'}
