"""Independent two-pixel bounded least-squares reference for candidate CGLS code.

Input contains public synthetic observations only. The reference is SciPy BVLS,
not the candidate's own objective or evaluator.
"""
import json
import numpy as np
from scipy.optimize import lsq_linear
from usctbench import get_algorithm
from usctbench.core.config import prepare_config
from usctbench.core.schema import AlgorithmConfig, GeometrySpec, GridSpec, MeasurementSpec, USCTCase

case=USCTCase(case_id='candidate-bounded-reference',grid=GridSpec(shape=(1,2),spacing_m=(.001,.001)),
    geometry=GeometrySpec(type='custom',tx_pos_m=[[.0001,.0001],[-.001,.0015]],rx_pos_m=[[.00011,.0001],[.002,.0015]]),
    measurement=MeasurementSpec(domain='features',delta_tof_s=[[1e-6,0],[0,2.5e-9]],valid_mask=np.eye(2,dtype=bool)),
    metadata={'reference_sound_speed_mps':1500.})
rows=[]
for sign in (-1,1):
    case.measurement.delta_tof_s=np.diag([sign*1e-6,sign*2.5e-9])
    matrix=np.diag([.01,1.]); data=sign*np.array([100.,.25])
    expected=lsq_linear(matrix,data,bounds=(-1,1),method='bvls',tol=1e-13).x
    config=prepare_config('straight_cgls',AlgorithmConfig(parameters={'sound_speed_bounds_mps':[1/(1/1500+1e-5),1/(1/1500-1e-5)],
        'regularization_lambda':0.,'roi_update_only':False},run_controls={'max_iterations':30}),case=case)
    result=get_algorithm('straight_cgls').run(case,config)
    actual=(1/result.sound_speed_mps-1/1500).ravel()/1e-5
    np.testing.assert_allclose(actual,expected,rtol=1e-9,atol=1e-10)
    assert result.metrics['solver_optimality']['converged']
    rows.append({'sign':sign,'expected':expected.tolist(),'actual':actual.tolist(),'stop':result.metrics['stop_reason']})
print(json.dumps({'status':'passed','reference':'independent scipy BVLS','checks':rows,'device':'cpu'}))
