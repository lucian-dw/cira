"""Bounded file identities and plain numeric reads at the scientific boundary."""
import json
from pathlib import Path

import numpy as np


def contained(path, root):
    result = Path(path).resolve()
    if not result.is_relative_to(Path(root).resolve()):
        raise ValueError(f"File escapes allowed root: {path}")
    if not result.is_file():
        raise FileNotFoundError(result)
    return result


def read_json(path):
    def reject(value):
        raise ValueError(f"Non-finite JSON value: {value}")
    return json.loads(Path(path).read_text(encoding="utf-8"), parse_constant=reject)


def h5node(handle, path, *, optional=False):
    """Never follow links or external/virtual numeric storage, including parents."""
    import h5py
    node = handle
    for component in path.strip('/').split('/'):
        link = node.get(component, getlink=True)
        if link is None and optional:
            return None
        if not isinstance(link, h5py.HardLink):
            raise ValueError(f"Missing or redirected HDF5 field: {path}")
        node = node[component]
    if isinstance(node, h5py.Dataset):
        if node.is_virtual or node.external:
            raise ValueError(f"External/virtual HDF5 storage is forbidden: {path}")
    return node


def numeric(value, label="array"):
    result = np.asarray(value)
    if result.dtype.kind not in "biufc" or result.size == 0 or not np.isfinite(result).all():
        raise ValueError(f"{label} must be a nonempty finite numeric array")
    return result


def load_reconstruction(path, *, root, modality):
    path = contained(path, root)
    if path.suffix == '.npy':
        value = np.load(path, allow_pickle=False)
    elif path.suffix == '.json':
        value = read_json(path)['reconstruction']
    elif path.suffix == '.pt' and modality == 'ct':
        import torch
        # A tensor-only load is mandatory. Never fall back to unrestricted pickle.
        bundle = torch.load(path, map_location='cpu', weights_only=True)
        value = bundle['reconstruction']
        if not isinstance(value, torch.Tensor):
            raise ValueError('CT reconstruction must be a tensor')
        value = value.detach().cpu().numpy()
    elif path.suffix in {'.h5', '.hdf5'} and modality in {'usct', 'fttt'}:
        import h5py
        with h5py.File(path, 'r') as handle:
            value = h5node(handle, 'sound_speed_mps')[()]
    else:
        raise ValueError(f"Unsupported numeric artifact: {path.suffix}")
    return numeric(value, 'reconstruction')
