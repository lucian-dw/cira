"""Convert public CT file requests with the selected numerical interpreter.

Only data conversion is performed. References remain private to the harness;
solver staging later creates its own public observation-only input.
"""
import json
from pathlib import Path
import sys

import h5py
import numpy as np
import yaml


def read_array(value, base):
    if isinstance(value, dict):
        if set(value) - {'path', 'key'}:
            raise ValueError('Array reference accepts path/key only')
        path = (base / value['path']).resolve()
        if not path.is_relative_to(base) or not path.is_file():
            raise ValueError('CT array reference escapes the request directory or is missing')
        if path.suffix == '.npy':
            value = np.load(path, allow_pickle=False)
        elif path.suffix == '.npz':
            with np.load(path, allow_pickle=False) as archive:
                value = archive[value['key']]
        else:
            raise ValueError('CT inputs require explicit NPY/NPZ arrays')
    value = np.asarray(value)
    if value.dtype.kind not in 'biuf' or not value.size or not np.isfinite(value).all():
        raise ValueError('CT arrays must be finite nonempty real numeric data')
    return value


def convert(source, destination, case_id, truth_unit='normalized_inverse_length'):
    source, destination = Path(source).resolve(), Path(destination)
    if not case_id or Path(case_id).name != case_id or case_id in {'.', '..'}:
        raise ValueError('case_id must be a single safe directory name')
    if destination.exists():
        raise FileExistsError(destination)
    if source.suffix == '.npz':
        from inv_framework.ct.toy import toy_experiment
        # Deep parameters carry source image_scale/image_offset declarations.
        request = toy_experiment(source, algorithm='dip')
    elif source.suffix in {'.json', '.yaml', '.yml'}:
        request = yaml.safe_load(source.read_text(encoding='utf-8'))
    else:
        raise ValueError('CT import requires a public JSON/YAML request or source toy NPZ')
    if request.get('modality') != 'ct':
        raise ValueError('Expected a CT experiment request')
    geometry = request['model']['geometry']
    measurement = request['model']['measurement']
    if measurement.get('kind') != 'line_integral':
        raise ValueError('Convert observations to line_integral explicitly before import')
    dimension = 3 if geometry['type'] in {'cone_3d', 'parallel_3d'} else 2
    observation = read_array(request['inputs']['observation'], source.parent)
    if tuple(observation.shape[1:]) != tuple(geometry['range_shape']):
        raise ValueError('CT observation must include batch axis and match declared range_shape')
    evaluation = request.get('evaluation', {})
    reference = read_array(evaluation['reference'], source.parent) if 'reference' in evaluation else None
    if reference is not None and reference.shape != (observation.shape[0], *geometry['domain_shape']):
        raise ValueError('CT reference must match the declared image grid including batch axis')
    metadata = {'schema_version': '1.0', 'case_id': case_id, 'dimension': dimension,
                'modality': 'xray_ct', 'geometry': geometry, 'measurement': measurement,
                'ground_truth': {'quantity': 'linear_attenuation', 'unit': truth_unit,
                                 'data_range': evaluation.get('data_range', 1.0)},
                'execution': {'backend': request.get('backend', 'torch'),
                              'model_parameters': {k: v for k, v in request.get('params', {}).items()
                                                   if k in {'image_scale', 'image_offset'}}}}
    # Validate strict JSON metadata before publishing any output.
    encoded = json.dumps(metadata, allow_nan=False, indent=2)
    mask = request['inputs'].get('valid_measurement_mask')
    mask = read_array(mask, source.parent) if mask is not None else None
    if mask is not None and (mask.shape != observation.shape or not np.isin(mask, [0, 1]).all()):
        raise ValueError('CT valid_measurement_mask must be binary and match the observation')
    destination.mkdir(parents=True)
    directory = destination / case_id
    directory.mkdir()
    with h5py.File(directory / 'arrays.h5', 'w') as handle:
        handle['measurement/y_observed'] = observation
        if reference is not None:
            handle['truth/x'] = reference
        if mask is not None:
            handle['masks/valid_measurement'] = mask
    (directory / 'case.json').write_text(encoded, encoding='utf-8')
    (destination / 'catalog.json').write_text(json.dumps({'schema_version': '1.0', 'cases': [
        {'case_id': case_id, 'path': case_id, 'dimension': dimension, 'geometry_type': geometry['type']}]}, ensure_ascii=False), encoding='utf-8')
    return {'source': str(destination / 'catalog.json'), 'native_case_id': case_id,
            'numerical_backend': metadata['execution']['backend'], 'dimension': dimension,
            'reference_available': reference is not None}


if __name__ == '__main__':
    print(json.dumps(convert(*sys.argv[1:])))
