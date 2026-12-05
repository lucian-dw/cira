"""Small numerical fixtures shared by native contract and replay tests."""
from pathlib import Path

import h5py
import numpy as np

from cira.config import Settings, write_json
from cira.models import EvaluationProtocol, RunSpec


def native_settings(root, **overrides):
    fields = {"workspace": root / "state", "data_root": root, "knowledge_root": root / "knowledge"}
    return Settings(**{**fields, **overrides})


def protocol(**kwargs):
    return EvaluationProtocol(protocol_id='owned-test-v1', evaluator='inverse.evaluation.v1', **kwargs)


def ct_fixture(tmp_path, size=4):
    source = tmp_path / 'private/case'
    source.mkdir(parents=True)
    write_json(source.parent / 'catalog.json', {'cases': [{'case_id': 'test', 'path': 'case'}]})
    write_json(source / 'case.json', {'schema_version': '1.0', 'case_id': 'test', 'dimension': 2,
        'geometry': {'type': 'parallel_2d', 'domain_shape': [1, size, size], 'range_shape': [1, size, size],
                     'angles_rad': [0, 1, 2, 3], 'private_inclusion_radius': 42},
        'ground_truth': {'data_range': 99}, 'provenance': {'private_center': [1, 2]}})
    with h5py.File(source / 'arrays.h5', 'w') as handle:
        handle['truth/x'] = np.ones((1, 1, size, size)) * 9
        handle['measurement/y_observed'] = np.ones((1, 1, size, size)) * 2
        handle['measurement/y_clean'] = np.ones((1, 1, size, size)) * 7
    return {'native_case_id': 'test', 'source': str(source.parent / 'catalog.json'),
            'problem': {'modality': 'ct', 'unknown': {'quantity': 'linear_attenuation', 'units': 'normalized'}}}


def run_spec(tmp_path, case, *, backend='ct', evaluation=None):
    output = tmp_path / 'run'
    output.mkdir(exist_ok=True)
    return RunSpec(run_id='owned-test', study_id='owned-test', backend=backend, algorithm='fbp',
        case_id='test', parameters={}, seed=0, seconds=30, evaluation=evaluation or protocol(),
        versions={}, output_dir=str(output), inputs=case)
