"""Native parameter projection and canonical names, without numerical policy."""


def project_parameter_fields(specs, *, defaults=None, excluded=(), explicit_bounds=False):
    """Project shared field rules while keeping each adapter's default/bound policy.

    Older CT metadata uses inclusive bounds only. Imaging metadata also admits
    explicit exclusive flags, which take precedence over the inclusive flags.
    """
    defaults = {} if defaults is None else defaults
    fields, required = {}, []
    types = {'int': 'integer', 'float': 'number', 'str': 'string', 'bool': 'boolean'}
    for field in specs:
        key = field['name']
        if key in excluded:
            continue
        spec = {'type': types.get(field['type'], field['type']),
                'description': field.get('description', ''),
                'default': defaults.get(key, field.get('default')), 'exposure': 'agent'}
        if field['type'] in {'int_array', 'subset_schedule'}:
            spec['type'] = 'array'
            spec['minItems'] = 1
            item = {'type': 'integer', 'minimum': 0}
            spec['items'] = ({'type': 'array', 'minItems': 1, 'items': item}
                             if field['type'] == 'subset_schedule' else item)
        spec.update(field.get('schema', {}))
        if field.get('nullable'):
            spec['type'] = [spec['type'], 'null']
        for bound in ('minimum', 'maximum'):
            if field.get(bound) is not None:
                exclusive = not field.get('inclusive_' + bound, True)
                if explicit_bounds:
                    exclusive = field.get('exclusive_' + bound, exclusive)
                spec['exclusive' + bound.title() if exclusive else bound] = field[bound]
        if field.get('choices'):
            spec['enum'] = list(field['choices'])
            if field.get('nullable') and None not in spec['enum']:
                spec['enum'].append(None)
        if field.get('required'):
            required.append(key)
        fields[key] = spec
    return fields, required


def canonical_parameters(parameters, aliases):
    result = dict(parameters)
    for alias, canonical in aliases.items():
        if alias not in result:
            continue
        value = result.pop(alias)
        if value is None:
            continue
        if canonical in result and result[canonical] is not None and result[canonical] != value:
            raise ValueError(f'Conflicting parameter alias: {alias} and {canonical}')
        result[canonical] = value
    return result
