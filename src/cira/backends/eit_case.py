"""Public mesh and acquisition fields accepted by EIT BenchLab."""
from pathlib import Path

import h5py
import numpy as np

from .io import h5node

PUBLIC_FIELDS = ("case_id", "nodes", "triangles", "boundary_edges", "electrode_ids",
                 "currents_A", "measurement_matrix", "voltages_V", "reference_voltages_V",
                 "measurement_mask", "thickness_m", "contact_impedance_ohm_m2", "background_conductivity_S_m")


def public_data(path):
    suffix = Path(path).suffix.lower()
    fields = (*PUBLIC_FIELDS, "data_kind")
    if suffix == ".npz":
        with np.load(path, allow_pickle=False) as source:
            data = {key: source[key] for key in fields if key in source}
    elif suffix in {".h5", ".hdf5"}:
        with h5py.File(path) as source:
            if source.attrs.get("schema", "eitbench.case.v1") != "eitbench.case.v1":
                raise ValueError("Unsupported EIT case schema")
            data = {}
            for key in fields:
                if key in source:
                    value = h5node(source, key)[()]
                    data[key] = np.asarray(value.decode() if isinstance(value, bytes) else value)
    else:
        raise ValueError("EIT acquisitions use NPZ or HDF5")
    missing = set(PUBLIC_FIELDS).difference(data)
    if missing:
        raise ValueError("Missing EIT acquisition fields: " + ", ".join(sorted(missing)))
    return data


def inspect_case(path):
    case = public_data(path)
    mask = case["measurement_mask"]
    if mask.ndim != 2 or mask.dtype.kind != "b" or not mask.any() or mask.shape != case["voltages_V"].shape:
        raise ValueError("EIT requires a boolean measurement mask matching the voltage matrix")
    return {"case_id": str(case["case_id"].item()), "nodes": len(case["nodes"]),
            "triangles": len(case["triangles"]), "shape": list(mask.shape),
            "valid_measurements": int(mask.sum())}


def stage(path, directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / "case.npz"
    np.savez_compressed(target, **public_data(path))
    return target
