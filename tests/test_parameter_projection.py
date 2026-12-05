"""Shared field translation preserves each native adapter's parameter contract."""
import copy

import pytest

from cira.backends.adapters import legacy_ct_description
from cira.backends.imaging import description


def test_shared_projection_preserves_adapter_default_and_bound_policies():
    specs = [
        {'name': 'gain', 'type': 'float', 'default': .1, 'minimum': 0, 'maximum': 1,
         'inclusive_minimum': False, 'exclusive_minimum': False, 'exclusive_maximum': True},
        {'name': 'optional', 'type': 'int', 'default': 2},
        {'name': 'nullable', 'type': 'bool', 'default': None, 'nullable': True},
        {'name': 'mode', 'type': 'str', 'default': 'stable', 'choices': ['stable', 'fast'], 'nullable': True},
        {'name': 'required', 'type': 'str', 'required': True},
        {'name': 'alias', 'type': 'float', 'default': .5},
        {'name': 'num_iterations', 'type': 'int', 'default': 5},
        {'name': 'seed', 'type': 'int', 'default': 1},
    ]
    aliases = {'alias': 'gain'}
    legacy = {'name': 'fixture', 'geometry_types': ['parallel_2d'],
              'parameters': specs, 'parameter_aliases': aliases}
    imaging = {'name': 'fixture', 'geometry_types': ['parallel_2d'], 'parameter_specs': specs,
               'parameters': {'gain': .2, 'nullable': None, 'mode': None, 'alias': .9,
                              'num_iterations': 6, 'seed': 2}, 'parameter_aliases': aliases,
               'controls': {'native': {'iteration_parameter': 'num_iterations'}}}
    original = copy.deepcopy((legacy, imaging))
    old = legacy_ct_description([legacy], 'fixture')
    new = description('ct', imaging)
    assert (legacy, imaging) == original
    for value in (old, new):
        schema = value['config_schema']
        assert schema['required'] == ['required']
        assert list(schema['properties']) == ['gain', 'optional', 'nullable', 'mode', 'required']
        assert schema['properties']['nullable']['type'] == ['boolean', 'null']
        assert schema['properties']['mode']['enum'] == ['stable', 'fast', None]
        assert schema['properties']['optional']['default'] == 2
        assert schema['properties']['required']['default'] is None
    assert old['config_schema']['properties']['gain'] == {
        'type': 'number', 'description': '', 'default': .1, 'exposure': 'agent',
        'exclusiveMinimum': 0, 'maximum': 1,
    }
    assert new['config_schema']['properties']['gain'] == {
        'type': 'number', 'description': '', 'default': .2, 'exposure': 'agent',
        'minimum': 0, 'exclusiveMaximum': 1,
    }
    assert 'additionalProperties' not in old['config_schema']
    assert new['config_schema']['additionalProperties'] is False
    assert old['default_parameters'] == {'gain': .1, 'optional': 2, 'mode': 'stable'}
    assert new['default_parameters'] == {'gain': .2, 'nullable': None, 'mode': None}


def test_legacy_projection_preserves_selection_and_errors():
    records = [{'name': 'fbp', 'geometry_types': ['parallel_2d', 'fan_2d'], 'parameters': []}]
    assert legacy_ct_description(records, 'fbp')['variant'] == 'parallel_2d'
    value = legacy_ct_description(records, 'fbp', 'fan_2d')
    assert value['variant'] == 'fan_2d'
    assert value['iteration_unit'] == 'closed_form_reconstruction'
    assert value['compute_budget']['iteration_control'] is None
    with pytest.raises(ValueError, match='Unknown CT solver: missing'):
        legacy_ct_description(records, 'missing')
    with pytest.raises(ValueError, match='Unsupported CT physics variant'):
        legacy_ct_description(records, 'fbp', 'cone_3d')
