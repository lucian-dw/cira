import numpy as np
from cira.diagnostics.numerical import PhysicsAdapter, validate
from cira.scientific_contracts import ValidationProfile
from cira.diagnostics.panels import panels
from cira.agent.messages import Message
from cira.agent.provider import wire_message
from cira.agent.provider_native import anthropic_messages, responses_input
from cira.agent.token_meter import TokenMeter


def test_method_checks_distinguish_wrong_operators_and_gradients():
    for dtype in ('float32','float64','complex64','complex128'):
        a=np.array([[1,2],[3,4]],dtype=dtype)
        if 'complex' in dtype:a=a+1j*np.eye(2,dtype=dtype)
        adapter=PhysicsAdapter('matrix',(2,),(2,),lambda x:a@x,lambda y:a.conj().T@y,
            lambda x:float(.5*np.linalg.norm(a@x)**2),lambda x:a.conj().T@(a@x),dtype=dtype)
        profile=ValidationProfile(profile_id='test',checks=['adjoint','gradient'],inner_product='hermitian' if 'complex' in dtype else 'real')
        report=validate(adapter,profile)
        assert report['admitted'],report
        adapter.adjoint=lambda y:2*a.conj().T@y
        assert not validate(adapter,profile)['admitted']
        adapter.adjoint=lambda y:a.conj().T@y
        adapter.gradient=lambda x:3*a.conj().T@(a@x)
        assert not validate(adapter,profile)['admitted']
        profile.smooth=False
        assert validate(adapter,profile)['reports'][1]['status']=='not_applicable'


def test_candidate_black_box_probe_detects_adjoint_and_gradient_sign_errors(tmp_path):
    import json
    import subprocess
    import sys
    from cira.resources import candidate_physics_probe as probe
    forward = lambda x: np.roll(x, 1)
    adjoint = lambda y: np.roll(y, -1)
    correct = probe.probe_operator(forward, adjoint, (32,))
    wrong_adjoint = probe.probe_operator(forward, lambda y: -adjoint(y), (32,))
    wrong_gradient = probe.probe_operator(forward, adjoint, (32,), gradient=lambda x: -x)
    assert correct['status'] == 'passed'
    assert wrong_adjoint['status'] == wrong_gradient['status'] == 'failed'
    assert wrong_adjoint['adjoint_relative_error'] > 1.9
    assert wrong_gradient['gradient_relative_error'] > 1.9
    module = tmp_path/'operator.py'
    module.write_text('import numpy as np\ndef forward(x): return np.roll(x, 1)\ndef adjoint(y): return np.roll(y, -1)\n')
    result = subprocess.run([sys.executable, probe.__file__, '--module', str(module), '--input-shape', '32'],
                            capture_output=True, text=True, check=True)
    assert json.loads(result.stdout)['status'] == 'passed'


def test_panels_metadata_and_three_image_payloads(tmp_path):
    truth=np.zeros((16,16)); truth[5:11,5:11]=1
    image=truth+.1
    result=panels(image,reference=truth,residual=np.zeros((4,4)),spacing=(.001,.001),output=tmp_path)
    import json
    value=json.loads(open(result['panels']).read())
    assert abs(value['spatial']['rmse']-.1)<1e-12
    assert value['profile']['y_m']==.0085
    assert value['spectrum']['units']=='cycles/m'
    message=Message('user','diagnose',images=[{'type':'image','data_url':'data:image/png;base64,eA==','token_budget':2048}])
    assert wire_message(message)['content'][1]['type']=='image_url'
    assert anthropic_messages([message])[1][0]['content'][1]['source']['data']=='eA=='
    assert responses_input([message])[0]['content'][1]['type']=='input_image'
    assert TokenMeter().measure([message],[])['components']['images']==2048
