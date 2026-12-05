"""Construct public CLI inputs by allowlist; private source files stay outside mounts."""
import json
from pathlib import Path

import numpy as np

from .io import contained, h5node, numeric, read_json
from ..config import write_json

CT_GEOMETRY = {'type', 'domain_shape', 'range_shape', 'angles_rad', 'detector_count',
               'detector_spacing', 'detector_rows', 'detector_cols', 'detector_spacing_row',
               'detector_spacing_col', 'source_origin_distance', 'origin_detector_distance',
               'image_layout', 'measurement_layout', 'length_unit', 'voxel_size', 'det_pixel',
               'det_offset_u', 'center', 'vectors', 'window', 'detector_mask'}
USCT_TOF = {'tof_s', 'delta_tof_s', 'tof_first_arrival_s', 'tof_xcorr_s', 'phase_slope_delay_s'}
USCT_OBSERVATIONS = {'frequencies_hz', 'freq_data', 'time_data', 'time_axis_s',
                     'valid_mask', 'feature_quality', 'ray_weights'} | USCT_TOF
USCT_CALIBRATION = {'water_reference', 'water_reference_time', 'source_spectrum', 'source_wavelet'}
USCT_METADATA = {'reference_sound_speed_mps', 'fourier_convention', 'pressure_units',
                 'frequency_units', 'time_units', 'source_spectrum_convention'}


def ct_source(case, data_root):
    catalog = contained(case['source'], data_root)
    records = read_json(catalog)['cases']
    matches = [row for row in records if row['case_id'] == case['native_case_id']]
    if len(matches) != 1:
        raise ValueError('CT catalog must identify exactly one case')
    directory = catalog.parent / matches[0]['path']
    manifest = contained(directory / 'case.json', data_root)
    arrays = contained(directory / 'arrays.h5', data_root)
    metadata = read_json(manifest)
    if metadata['case_id'] != case['native_case_id']:
        raise ValueError('CT manifest and selected case disagree')
    return arrays, metadata


def source_identity(case, data_root):
    return ct_source(case, data_root)[0] if case['problem']['modality'] == 'ct' else contained(case['source'], data_root)



def input_paths(case, data_root):
    """Include every explicitly referenced array in the frozen execution identity."""
    source = contained(case['source'], data_root)
    if case['problem']['modality'] in {'mri', 'deconvolution'}:
        from ..resources.imaging_data import referenced_files
        return [contained(path, data_root) for path in referenced_files(source, case['problem']['modality'])]
    return [source_identity(case, data_root)]

def stage_case(case, destination, data_root):
    if case['problem']['modality'] == 'eit':
        from .eit_case import stage
        return stage(contained(case['source'], data_root), destination)
    if case['problem']['modality'] in {'mri', 'deconvolution'}:
        from ..resources.imaging_data import copy_request
        source = contained(case['source'], data_root)
        return copy_request(source, destination, case['problem']['modality'])
    return stage_ct(case, destination, data_root) if case['problem']['modality'] == 'ct' else stage_usct(case, destination, data_root)


def stage_ct(case, destination, data_root):
    import h5py
    source, private = ct_source(case, data_root)
    # Staging copies measurements; it does not turn photon counts into line integrals.
    domains = (private.get('measurement', {}).get('kind'),
               case.get('problem', {}).get('observation', {}).get('domain'))
    if any(domain is not None and domain != 'line_integral' for domain in domains):
        raise ValueError('CT staging requires line_integral observations; convert incompatible data explicitly')
    destination = Path(destination)
    case_dir = destination / 'case'
    case_dir.mkdir(parents=True, exist_ok=True)
    geometry = {k: v for k, v in private['geometry'].items() if k in CT_GEOMETRY}
    domain = tuple(geometry['domain_shape'])
    expected_range = tuple(geometry['range_shape'])
    if not domain or any(type(v) is not int or v <= 0 for v in domain):
        raise ValueError('Invalid declared CT image grid')
    with h5py.File(source, 'r') as src, h5py.File(case_dir / 'arrays.h5', 'w') as out:
        observed = numeric(h5node(src, 'measurement/y_observed')[()], 'CT observation')
        if observed.shape[1:] != expected_range:
            raise ValueError('CT observation does not match declared grid')
        out.create_dataset('measurement/y_observed', data=observed)
        out.create_dataset('measurement/y_clean', data=observed)  # Explicit compatibility placeholder.
        out.create_dataset('truth/x', data=np.zeros((observed.shape[0], *domain), dtype=np.float32))
        valid = h5node(src, 'masks/valid_measurement', optional=True)
        if valid is not None:
            out.create_dataset('masks/valid_measurement', data=numeric(valid[()], 'valid mask'))
        if case.get('public_roi', False):
            roi = h5node(src, 'masks/roi', optional=True)
            if roi is not None:
                out.create_dataset('masks/roi', data=numeric(roi[()], 'approved public ROI'))
    unknown = case['problem']['unknown']
    # This scale is deployment-owned, never derived from the private phantom.
    scale = case.get('public_data_range', 1.0)
    if not isinstance(scale, (int, float)) or not np.isfinite(scale) or scale <= 0:
        raise ValueError('public_data_range must be finite and positive')
    metadata = {'schema_version': '1.0', 'case_id': case['native_case_id'],
                'dimension': private['dimension'], 'modality': 'xray_ct', 'geometry': geometry,
                'ground_truth': {'quantity': unknown['quantity'], 'unit': unknown['units'], 'data_range': scale},
                'measurement': {k: v for k, v in private.get('measurement', {}).items()
                                if k in {'kind', 'observation_model', 'noise_model', 'units'}},
                'execution': {'backend': case.get('numerical_backend', private.get('execution', {}).get('backend', 'torch')),
                              'model_parameters': {k: v for k, v in private.get('execution', {}).get('model_parameters', {}).items()
                                                   if k in {'image_scale', 'image_offset'}}},
                'public_staging': {'truth': 'zero_shape_placeholder', 'y_clean': 'observed_data_placeholder',
                                   'native_image_metrics': 'invalid_placeholder_scores'}}
    write_json(case_dir / 'case.json', metadata)
    write_json(destination / 'catalog.json', {'schema_version': '1.0', 'cases': [
        {'case_id': case['native_case_id'], 'path': 'case', 'dimension': private['dimension'],
         'geometry_type': geometry['type'], 'capability_tags': []}]})
    return destination / 'catalog.json'


def stage_usct(case, destination, data_root):
    import h5py
    source = contained(case['source'], data_root)
    case_id = case['native_case_id']
    if not isinstance(case_id, str) or Path(case_id).name != case_id or case_id in {'.', '..'}:
        raise ValueError('USCT case identity must be a single safe output directory name')
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    path = destination / 'case.h5'
    calibration = set(case.get('public_calibration', []))
    if calibration - USCT_CALIBRATION:
        raise ValueError('Unknown public calibration field')
    fttt = case.get('problem', {}).get('modality') == 'fttt'
    metadata_fields = {'dataset_id', 'measurement_provenance', 'reference_sound_speed_mps', 'reference_tof_definition'} if fttt else USCT_METADATA
    observations = {'tof_s', 'delta_tof_s', 'valid_mask', 'ray_weights'} if fttt else USCT_OBSERVATIONS | calibration
    metadata = dict(case.get('public_metadata', {}))
    if metadata.keys() - metadata_fields:
        raise ValueError('Unknown public USCT metadata field')
    # Copy values, never HDF5 objects/attributes wholesale.
    with h5py.File(source, 'r') as src, h5py.File(path, 'w') as out:
        source_metadata = json.loads(src.attrs.get('metadata_json', '{}'))
        # Observation reference/conventions are public physical information.
        # Dropping them can silently reinterpret delta travel times at a wrong c0.
        for name in metadata_fields:
            if name in source_metadata:
                if name in metadata and metadata[name] != source_metadata[name]:
                    raise ValueError(f'Public observation convention disagrees with source: {name}')
                value = source_metadata[name]
                if not isinstance(value, (str, int, float)) or isinstance(value, bool):
                    raise ValueError(f'Expected a scalar public physical convention: {name}')
                metadata[name] = value
        if h5node(src, 'measurement/delta_tof_s', optional=True) is not None:
            reference = metadata.get('reference_sound_speed_mps')
            if not isinstance(reference, (int, float)) or not np.isfinite(reference) or reference <= 0:
                raise ValueError('Delta travel times require an explicit public reference sound speed')
        if not fttt and 'pressure_contract' in source_metadata:
            allowed={'data_units','fourier_sign','pressure_type','real_pressure','spectrum_normalization'}
            metadata['pressure_contract']={k:v for k,v in source_metadata['pressure_contract'].items() if k in allowed}
        case_id = src.attrs['case_id']
        if case_id != case['native_case_id']:
            raise ValueError('USCT source and selected case disagree')
        out.attrs.update(schema_version='0.1', record_type='FTTTCase' if fttt else 'USCTCase', case_id=case_id,
                         metadata_json=json.dumps(metadata, allow_nan=False))
        for group, attributes in {'grid': ('shape', 'spacing_m', 'origin_m'),
                                  'geometry': ('type', 'radius_m'), 'measurement': ('domain', 'observable') if fttt else ('domain',)}.items():
            source_group = h5node(src, group)
            target_group = out.create_group(group)
            for name in attributes:
                if name in source_group.attrs:
                    target_group.attrs[name] = source_group.attrs[name]
        allowed = {'geometry/tx_pos_m', 'geometry/rx_pos_m'} | {
            'measurement/' + name for name in observations}
        if case.get('public_roi', False):
            allowed.add('grid/roi_mask')
        mask_node = h5node(src, 'measurement/valid_mask', optional=True)
        valid_mask = numeric(mask_node[()], 'valid mask').astype(bool) if mask_node is not None else None
        for name in sorted(allowed):
            node = h5node(src, name, optional=True)
            if node is not None:
                value = node[()]
                if (name.removeprefix('measurement/') in USCT_TOF
                        and valid_mask is not None and value.shape == valid_mask.shape):
                    # Missing channels stay missing; only active measurements
                    # must be finite. Never turn an absent arrival into zero.
                    numeric(np.where(valid_mask, value, 0), name)
                else:
                    numeric(value, name)
                out.create_dataset(name, data=value)
        out.create_group('ground_truth')  # Upstream loader expects this empty group.
    return path
