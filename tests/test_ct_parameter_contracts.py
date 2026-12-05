"""CT aliases, nullable constraints and required native parameters (INV-005/006)."""
from types import SimpleNamespace
import pytest
from jsonschema import validate, ValidationError
from cira.backends.adapters import Benchlab
from cira.backends.parameters import canonical_parameters


def test_aliases_override_defaults_only_after_canonicalization():
    aliases = {'reg_strength':'strength'}
    assert {**{'strength':.01}, **canonical_parameters({'reg_strength':.001}, aliases)} == {'strength':.001}
    assert canonical_parameters({'strength':.001,'reg_strength':None},aliases)=={'strength':.001}
    with pytest.raises(ValueError, match='Conflicting'):
        canonical_parameters({'strength':.01,'reg_strength':.001},aliases)


def test_ct_schema_exposes_constraints_required_fields_and_exclusive_bounds(tmp_path):
    (tmp_path/'inv_framework').mkdir()
    (tmp_path/'inv_framework/ct_runtime.py').touch()
    backend=Benchlab(tmp_path,'ct')
    backend.query=lambda *_: [{'name':'fixture','geometry_types':['parallel_2d'],
        'parameter_aliases':{'reg_strength':'strength'},'parameters':[
        {'name':'strength','type':'float','default':.01,'minimum':0,'inclusive_minimum':False},
        {'name':'reg_strength','type':'float','default':None},
        {'name':'min_value','type':'float','default':None,'nullable':True},
        {'name':'epsilon_source','type':'str','required':True,'default':None},
        {'name':'order','type':'str','nullable':True,'choices':['cyclic','random'],'default':None},
        {'name':'relaxation','type':'float','maximum':2,'inclusive_maximum':False,'default':1},
        {'name':'num_iterations','type':'int','default':3}]}]
    desc=backend.describe_algorithm('fixture').model_dump()
    schema=desc['config_schema']
    assert 'reg_strength' not in schema['properties']
    assert 'num_iterations' not in schema['properties']
    validate({'strength':.001,'min_value':None,'epsilon_source':'calibration','order':None},schema)
    with pytest.raises(ValidationError): validate({'epsilon_source':'x','relaxation':2},schema)
    with pytest.raises(ValidationError): validate({'strength':0,'epsilon_source':'x'},schema)
    with pytest.raises(ValidationError): validate({'strength':.001},schema)


def test_ct_public_range_does_not_become_solver_constraint(tmp_path, monkeypatch):
    from native_fixtures import ct_fixture, native_settings, protocol, run_spec
    from cira.experiments.native import resolve_native
    case=ct_fixture(tmp_path)
    case.update(evaluation=protocol().model_dump(), public_image_bounds=[0,.004],
                run_controls={'max_iterations':2})
    settings=native_settings(tmp_path, cases={'test':case}, backend_roots={'ct':tmp_path})
    settings.workspace.mkdir()
    run=run_spec(tmp_path,case)
    run.algorithm='tikhonov'
    desc={'variant':'parallel_2d','parameter_names':['num_iterations','min_value','max_value']}
    class Backend:
        def describe_algorithm(self,*_): return SimpleNamespace(model_dump=lambda:desc)
        def resolve_config(self,algorithm,params,*args):
            assert 'min_value' not in params and 'max_value' not in params
            return {'parameters':params},'parallel_2d'
    monkeypatch.setattr('cira.experiments.native.native_backend',lambda *_:Backend())
    study=SimpleNamespace(evaluation=protocol(),policy=SimpleNamespace(parameters={}))
    resolve_native(settings,study,run)
    assert not run.inputs['parameter_resolution']['public_image_bounds_used_as_constraints']
    assert run.inputs['parameter_resolution']['origin_by_field']['num_iterations']=='run_control'


@pytest.fixture
def ct_parser(tmp_path):
    """Exercise the subprocess serialization bridge with a strict native-parser fixture."""
    import textwrap

    package = tmp_path / 'backend/inv_framework'
    (package / 'solvers').mkdir(parents=True)
    (package / '__init__.py').touch()
    (package / 'solvers/__init__.py').touch()
    (package / 'solvers/specs.py').write_text(
        "from types import SimpleNamespace\n"
        "SOLVER_SPECS = {'fixture': SimpleNamespace(metadata={'parameter_aliases': "
        "{'reg_strength': 'strength'}})}\n"
    )
    (package / 'ct_runtime.py').write_text(textwrap.dedent('''
        import yaml
        def load_algorithm_config(path, expected_solver):
            values = yaml.safe_load(open(path))['parameters']
            if 'subset_count' in values and values['subset_count'] is None:
                raise ValueError('subset_count cannot be null in serialized input')
            return expected_solver, {
                'strength': values.get('reg_strength') or values.get('strength', .01),
                'reg_strength': None,
                'subset_count': values.get('subset_count'),
                'min_value': values.get('min_value', 0.0),
                'max_value': values.get('max_value'),
            }, None
    '''))
    return Benchlab(package.parent, 'ct')


def test_ct_native_parser_roundtrip_keeps_canonical_nullable_bounds(ct_parser, tmp_path):
    import yaml

    path = tmp_path / 'algorithm.yaml'
    path.write_text(yaml.safe_dump({'parameters': {'reg_strength': .002, 'min_value': None}}))
    config, variant = ct_parser.resolve_config('fixture', {}, {}, {}, 'parallel_2d', path)
    assert config['parameters'] == {'strength': .002, 'min_value': None, 'max_value': None}
    assert variant == 'parallel_2d'
    path.write_text(yaml.safe_dump(config))
    repeated, _ = ct_parser.resolve_config('fixture', {}, {}, {}, variant, path)
    assert repeated == config


def test_ct_native_parser_roundtrip_rejects_semantic_drift(ct_parser, tmp_path):
    from cira.backends.command import CommandFailed

    module = ct_parser.root / 'inv_framework/ct_runtime.py'
    module.write_text(module.read_text().replace(
        "'reg_strength': None,", "'reg_strength': values.get('reg_strength'),"
    ))
    path = tmp_path / 'algorithm.yaml'
    path.write_text('parameters:\n  reg_strength: 0.002\n')
    with pytest.raises(CommandFailed, match='canonical serialization changes native parameter semantics'):
        ct_parser.resolve_config('fixture', {}, {}, {}, 'parallel_2d', path)


@pytest.mark.parametrize('bounds', [None, [0, .004]])
@pytest.mark.parametrize('minimum', [None, 0.0])
def test_ct_explicit_bounds_and_nullable_defaults_resolve_independently(tmp_path, monkeypatch, bounds, minimum):
    from native_fixtures import ct_fixture, protocol, run_spec
    from cira.config import Settings
    from cira.experiments.native import resolve_native

    case = ct_fixture(tmp_path)
    case.update(evaluation=protocol().model_dump(), public_image_bounds=bounds,
                run_controls={'max_iterations': 2})
    settings = Settings(workspace=tmp_path / 'state', data_root=tmp_path,
                        knowledge_root=tmp_path / 'knowledge', cases={'test': case},
                        backend_roots={'ct': tmp_path})
    settings.workspace.mkdir()
    run = run_spec(tmp_path, case)
    run.parameters = {'min_value': minimum, 'max_value': None, 'subset_count': None,
                      'epsilon_source': None, 'reg_strength': .002}
    description = {
        'variant': 'parallel_2d',
        'parameter_names': ['num_iterations', 'min_value', 'max_value'],
        'parameter_aliases': {'reg_strength': 'strength'},
        'config_schema': {'properties': {'subset_count': {'default': None}},
                          'required': ['epsilon_source']},
    }

    class Backend:
        def describe_algorithm(self, *_):
            return SimpleNamespace(model_dump=lambda: description)

        def resolve_config(self, algorithm, parameters, *args):
            assert parameters == {'min_value': minimum, 'max_value': None,
                                  'epsilon_source': None, 'strength': .002, 'num_iterations': 2}
            return {'parameters': parameters}, 'parallel_2d'

    monkeypatch.setattr('cira.experiments.native.native_backend', lambda *_: Backend())
    study = SimpleNamespace(evaluation=protocol(), policy=SimpleNamespace(parameters={}))
    resolve_native(settings, study, run)
    assert run.parameters['min_value'] is minimum
    assert run.parameters['max_value'] is None
    assert 'reg_strength' not in run.parameters
    assert len(run.inputs['input_identities']) == 3


def test_ct_closed_form_resolution_discards_legacy_iteration_control(tmp_path, monkeypatch):
    from native_fixtures import ct_fixture, protocol, run_spec
    from cira.config import Settings
    from cira.experiments.native import resolve_native

    case = ct_fixture(tmp_path)
    case.update(evaluation=protocol().model_dump(), run_controls={'max_iterations': 20})
    settings = Settings(workspace=tmp_path / 'state', data_root=tmp_path,
                        knowledge_root=tmp_path / 'knowledge', cases={'test': case},
                        backend_roots={'ct': tmp_path})
    settings.workspace.mkdir()
    run = run_spec(tmp_path, case)

    class Backend:
        def describe_algorithm(self, *_):
            return SimpleNamespace(model_dump=lambda: {
                'variant': 'parallel_2d', 'parameter_names': [],
                'iteration_unit': 'closed_form_reconstruction',
            })

        def resolve_config(self, algorithm, parameters, controls, *_):
            assert controls == {}
            assert parameters == {}
            return {'parameters': parameters}, 'parallel_2d'

    monkeypatch.setattr('cira.experiments.native.native_backend', lambda *_: Backend())
    study = SimpleNamespace(evaluation=protocol(), policy=SimpleNamespace(parameters={}))
    resolve_native(settings, study, run)
    assert run.inputs['run_controls'] == {}
    assert settings.cases['test']['run_controls'] == {'max_iterations': 20}
