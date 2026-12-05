"""Candidate checks: the existing straight-ray pilot or a matrix-free module.

A module supplies forward(x), adjoint(y), and optionally gradient(x) for
0.5 * ||forward(x)||^2. Example: --module candidate.py --input-shape 64 64.
"""
import argparse
import json
import runpy
import numpy as np


def probe_operator(forward, adjoint, input_shape, *, gradient=None, tol=1e-6, seed=0):
    """Probe the actual callables without constructing their matrix."""
    rng = np.random.default_rng(seed)
    u = rng.normal(size=input_shape)
    output = np.asarray(forward(u))
    w = rng.normal(size=output.shape)
    lhs, rhs = np.vdot(output, w), np.vdot(u, adjoint(w))
    adjoint_error = float(abs(lhs-rhs) / max(abs(lhs), 1e-30))
    d = rng.normal(size=input_shape)
    d /= np.linalg.norm(d)
    step = 1e-5
    def objective(x):
        value = np.asarray(forward(x))
        return float(np.vdot(value, value).real / 2)
    grad = gradient(u) if gradient is not None else adjoint(output)
    derivative = float(np.vdot(grad, d).real)
    difference = (objective(u+step*d)-objective(u-step*d)) / (2*step)
    gradient_error = float(abs(derivative-difference) / max(abs(derivative), abs(difference), 1e-30))
    passed = bool(adjoint_error < tol and gradient_error < tol)
    return {'status':'passed' if passed else 'failed', 'profile':'matrix-free-candidate-v1',
            'dtype':str(u.dtype), 'seed':seed, 'tolerance':tol,
            'adjoint_relative_error':adjoint_error, 'gradient_relative_error':gradient_error,
            'gradient':{'directional':derivative, 'finite_difference':difference, 'step':step},
            'scope':'supplied forward/adjoint and quadratic objective gradient; no reconstruction claim'}


def matrix_probe(case_path):
    from usctbench.core.io import read_case_hdf5
    from usctbench.core.config import prepare_config
    from usctbench.core.schema import AlgorithmConfig
    from usctbench.operators.straight_ray import StraightRayProjector
    from usctbench import get_algorithm

    case=read_case_hdf5(case_path);operator=StraightRayProjector.from_case(case)
    b=np.asarray(case.measurement.delta_tof_s).reshape(-1)
    mask=np.isfinite(b)
    if case.measurement.valid_mask is not None:mask &= case.measurement.valid_mask.reshape(-1)
    matrix=operator.matrix[mask];b=b[mask]
    rng=np.random.default_rng(0);x=rng.normal(size=matrix.shape[1])*1e-6;d=rng.normal(size=x.size)*1e-6;y=rng.normal(size=matrix.shape[0])
    lhs,rhs=np.dot(matrix@d,y),np.dot(d,matrix.T@y)
    error=float(abs(lhs-rhs)/max(abs(lhs),abs(rhs),1e-30))
    objective=lambda value:.5*np.linalg.norm(matrix@value-b)**2
    gradient=matrix.T@(matrix@x-b);steps=10.**-np.arange(1,5)
    remainders=[float(abs(objective(x+h*d)-objective(x)-h*np.dot(gradient,d))) for h in steps]
    slopes=[float(np.log(remainders[i]/remainders[i+1])/np.log(10)) for i in range(len(steps)-1) if remainders[i+1]>1e-28]
    config=prepare_config('straight_cgls',AlgorithmConfig(parameters={'regularization_lambda':0.,'roi_update_only':False},run_controls={'max_iterations':5}),case=case)
    result=get_algorithm('straight_cgls').run(case,config)
    finite=bool(np.isfinite(result.sound_speed_mps).all())
    passed=error<1e-9 and finite and all(1.8<s<2.2 for s in slopes)
    return {'status':'passed' if passed else 'failed','profile':'straight-ray-candidate-pilot-v1','dtype':'float64','seed':0,
     'adjoint_relative_error':error,'taylor':{'steps':steps.tolist(),'remainders':remainders,'slopes':slopes},'pilot':{'iterations':5,'finite':finite,'shape':list(case.grid.shape)},
     'scope':'candidate straight-ray operator, quadratic data term and CGLS pilot; no FWI claim'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('case', nargs='?')
    parser.add_argument('--module', help='Python file defining forward(x) and adjoint(y)')
    parser.add_argument('--input-shape', nargs='+', type=int)
    parser.add_argument('--tol', type=float, default=1e-6)
    args = parser.parse_args()
    if args.module:
        if not args.input_shape:
            parser.error('--module requires --input-shape')
        module = runpy.run_path(args.module)
        report = probe_operator(module['forward'], module['adjoint'], tuple(args.input_shape),
                                gradient=module.get('gradient'), tol=args.tol)
    else:
        if not args.case:
            parser.error('provide a case file or --module')
        report = matrix_probe(args.case)
    print(json.dumps(report))
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
