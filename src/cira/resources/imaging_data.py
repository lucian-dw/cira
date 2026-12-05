"""Portable MRI/deconvolution case files and explicit numeric array references.

This module also runs in the numerical library's Python. It deliberately has no
harness or solver imports, so input preparation cannot invoke a reconstruction.
"""
from pathlib import Path
import hashlib
import json

import numpy as np

DOMAINS = {"mri", "deconvolution"}
INPUTS = {
    "mri": {"kspace", "sampling_mask", "trajectory", "sensitivity_maps", "data_weights",
            "initial_estimate", "calibration_data"},
    "deconvolution": {"observation", "psf", "data_weights", "initial_estimate", "initial_psf"},
}
MODEL_FIELDS = {
    "mri": {"axes", "spatial_shape", "sampling", "fft_centered", "fft_norm",
            "trajectory_units", "noise_model"},
    "deconvolution": {"axes", "psf_origin", "boundary", "noise_model", "gain",
                      "background", "kernel_shape"},
}


def array_path(reference, directory):
    """Resolve only explicit local references within the registered case directory."""
    if not isinstance(reference, dict) or set(reference) - {"path", "key"} or not isinstance(reference.get("path"), str) or not reference["path"]:
        raise ValueError("Array inputs require explicit NPY/NPZ path/key references")
    directory = Path(directory).resolve()
    path = (directory / reference["path"]).resolve()
    if not path.is_relative_to(directory) or not path.is_file():
        raise ValueError("Array reference is missing or escapes the case directory")
    if path.suffix.lower() not in {".npy", ".npz"}:
        raise ValueError("Imaging arrays must be NPY or NPZ files")
    if path.suffix.lower() == ".npz":
        if not isinstance(reference.get("key"), str) or not reference["key"]:
            raise ValueError("NPZ references require a nonempty key")
    elif "key" in reference:
        raise ValueError("NPY references do not accept a key")
    return path


def read_array(reference, directory):
    path = array_path(reference, directory)
    if path.suffix.lower() == ".npz":
        with np.load(path, allow_pickle=False) as archive:
            value = archive[reference["key"]]
    else:
        value = np.load(path, allow_pickle=False)
    if value.dtype.kind not in "biufc" or not value.size or not np.isfinite(value).all():
        raise ValueError("Imaging arrays must be nonempty finite numeric arrays")
    return value


def read_request(path, domain):
    path = Path(path).resolve()
    if domain not in DOMAINS or path.suffix.lower() not in {".json", ".yaml", ".yml"}:
        raise ValueError("MRI/deconvolution datasets require a JSON or YAML request file")
    if not path.is_file() or path.stat().st_size > 8 * 1024 * 1024:
        raise ValueError("Imaging request file is missing or exceeds 8 MiB")
    if path.suffix.lower() == ".json":
        value = json.loads(path.read_text(encoding="utf-8"))
    else:
        import yaml
        value = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict) or value.get("modality") != domain:
        raise ValueError("Imaging request modality must match the selected library")
    inputs, model = value.get("inputs"), value.get("model")
    if not isinstance(inputs, dict) or not inputs or set(inputs) - INPUTS[domain]:
        raise ValueError("Unsupported or missing imaging inputs; reference belongs in evaluation")
    if not isinstance(model, dict) or set(model) - MODEL_FIELDS[domain]:
        raise ValueError("Unsupported or missing imaging model fields")
    if not isinstance(value.get("task_type", "reconstruction"), str) or value.get("task_type", "reconstruction") not in {"reconstruction", "blind_deconvolution", "calibration"}:
        raise ValueError("Unknown imaging task_type")
    if value.get("fidelity") is not None and (not isinstance(value["fidelity"], str) or value["fidelity"] not in {"l2", "wls", "gaussian_nll", "poisson_nll"}):
        raise ValueError("Unsupported imaging fidelity")
    constraints = value.get("problem_constraints")
    if constraints is not None and (not isinstance(constraints, dict) or set(constraints) - {
            "nonnegative", "min_value", "max_value"}):
        raise ValueError("Unsupported imaging problem constraints")
    if constraints:
        for name, bound in constraints.items():
            if (name == "nonnegative" and type(bound) is not bool) or (name != "nonnegative" and
                    bound is not None and (type(bound) not in (int, float) or not np.isfinite(bound))):
                raise ValueError("Invalid imaging problem constraint")
    # JSON round-trip rejects YAML-specific objects and non-finite physical metadata.
    json.dumps(model, allow_nan=False)
    for reference in inputs.values():
        array_path(reference, path.parent)
    evaluation = value.get("evaluation", {})
    if not isinstance(evaluation, dict) or set(evaluation) - {"reference", "data_range", "mode"}:
        raise ValueError("evaluation accepts only reference, data_range and mode")
    if evaluation:
        if "reference" not in evaluation:
            raise ValueError("evaluation requires a reference")
        array_path(evaluation["reference"], path.parent)
        scale = evaluation.get("data_range")
        if type(scale) not in (int, float) or not np.isfinite(scale) or scale <= 0:
            raise ValueError("Reference evaluation requires a finite positive data_range")
        if evaluation.get("mode", "magnitude" if domain == "mri" else "real") not in (
                {"magnitude", "complex"} if domain == "mri" else {"real"}):
            raise ValueError("Choose magnitude/complex evaluation for MRI or real for deconvolution")
    return value


def referenced_files(path, domain):
    value = read_request(path, domain)
    refs = list(value["inputs"].values())
    if value.get("evaluation"):
        refs.append(value["evaluation"]["reference"])
    return sorted({Path(path).resolve(), *(array_path(ref, Path(path).parent) for ref in refs)})


def copy_request(source, destination, domain, *, include_reference=False):
    """Extract each selected array, never expose another member of an NPZ archive."""
    source, destination = Path(source).resolve(), Path(destination)
    value = read_request(source, domain)
    destination.mkdir(parents=True, exist_ok=True)
    allowed_files = {"request.json", *(name + ".npy" for name in value["inputs"])}
    if include_reference and value.get("evaluation"):
        allowed_files.add("reference.npy")
    if any(path.name not in allowed_files or not path.is_file() or path.is_symlink()
           for path in destination.iterdir()):
        raise ValueError("Imaging staging destination contains unrelated or redirected files")
    inputs = {}
    for name, reference in value["inputs"].items():
        np.save(destination / (name + ".npy"), read_array(reference, source.parent), allow_pickle=False)
        inputs[name] = {"path": name + ".npy"}
    public = {"modality": domain, "task_type": value.get("task_type", "reconstruction"),
              "inputs": inputs, "model": value["model"]}
    for name in ("fidelity", "problem_constraints"):
        if name in value:
            public[name] = value[name]
    if include_reference and value.get("evaluation"):
        np.save(destination / "reference.npy", read_array(value["evaluation"]["reference"], source.parent),
                allow_pickle=False)
        public["evaluation"] = {**value["evaluation"], "reference": {"path": "reference.npy"}}
    path = destination / "request.json"
    path.write_text(json.dumps(public, indent=2, allow_nan=False), encoding="utf-8")
    return path


def case_metadata(path, domain):
    return read_case(path, domain)[1]


def read_case(path, domain):
    """Read one request and derive its validated image metadata in the same pass."""
    value = read_request(path, domain)
    return value, _case_metadata(value, path, domain)


def _case_metadata(value, path, domain):
    model, refs = value["model"], value["inputs"]
    if value.get("task_type", "reconstruction") not in {"reconstruction", "blind_deconvolution"}:
        raise ValueError("Scientific image workflows require reconstruction outputs, not calibration")
    if domain == "mri":
        spatial = model.get("spatial_shape")
        if (not isinstance(spatial, list) or len(spatial) not in (2, 3)
                or any(type(n) is not int or n < 1 for n in spatial)):
            raise ValueError("MRI spatial_shape requires two or three positive integers")
        names = ["y", "x"] if len(spatial) == 2 else ["z", "y", "x"]
        if model.get("axes") != ["batch", "coil", *names]:
            raise ValueError("MRI axes must be batch,coil followed by spatial axes")
        if model.get("fft_centered", True) is not True or model.get("fft_norm", "ortho") != "ortho":
            raise ValueError("MRI requires centered orthonormal FFT conventions")
        y = read_array(refs["kspace"], Path(path).parent)
        if not np.iscomplexobj(y) or y.ndim < 3:
            raise ValueError("MRI kspace must preserve native complex values and batch/coil axes")
        sampling = model.get("sampling")
        if sampling == "cartesian":
            mask = read_array(refs["sampling_mask"], Path(path).parent)
            if y.shape[2:] != tuple(spatial) or mask.shape != y.shape or not np.isin(mask, [0, 1]).all():
                raise ValueError("Cartesian kspace/mask must match the declared grid and binary sampling")
        elif sampling == "noncartesian":
            trajectory = read_array(refs["trajectory"], Path(path).parent)
            if (y.ndim != 3 or trajectory.shape != (y.shape[-1], len(spatial))
                    or np.iscomplexobj(trajectory) or model.get("trajectory_units") not in {
                        "radians/voxel", "cycles/voxel", "grid_indices"}):
                raise ValueError("Non-Cartesian MRI requires an explicit trajectory and units")
        else:
            raise ValueError("MRI sampling must be cartesian or noncartesian")
        shape, axes = [y.shape[0], *spatial], ["batch", *names]
        quantity, units, observation = "complex_object", "arbitrary_signal", "kspace"
    else:
        y = read_array(refs["observation"], Path(path).parent)
        axes = model.get("axes")
        allowed_axes = [["y", "x"], ["z", "y", "x"], ["y", "x", "channel"], ["z", "y", "x", "channel"]]
        if axes not in allowed_axes or len(axes) != y.ndim or np.iscomplexobj(y):
            raise ValueError("Deconvolution needs real observations and explicit spatial/channel axes")
        if model.get("boundary") not in {"periodic", "zero"} or model.get("noise_model") not in {"gaussian", "poisson"}:
            raise ValueError("Declare deconvolution boundary and noise_model")
        if "psf" in refs:
            psf = read_array(refs["psf"], Path(path).parent)
            origin = model.get("psf_origin")
            if (np.iscomplexobj(psf) or psf.ndim != len([a for a in axes if a != "channel"])
                    or not isinstance(origin, list) or len(origin) != psf.ndim
                    or any(type(o) is not int or not 0 <= o < n for o, n in zip(origin, psf.shape))):
                raise ValueError("PSF requires real spatial coefficients and explicit in-support origin")
        elif value.get("task_type") != "blind_deconvolution":
            raise ValueError("Known-PSF reconstruction requires inputs.psf")
        gain, background = model.get("gain", 1), model.get("background", 0)
        if (type(gain) not in (float, int) or not np.isfinite(gain) or gain <= 0
                or type(background) not in (float, int) or not np.isfinite(background) or background < 0):
            raise ValueError("gain must be positive and background nonnegative, both finite")
        shape = list(y.shape)
        quantity, units, observation = "object_intensity", "object_intensity", "image"
    if "data_weights" in refs:
        weights = read_array(refs["data_weights"], Path(path).parent)
        if weights.shape != y.shape or np.iscomplexobj(weights) or np.any(weights < 0):
            raise ValueError("data_weights must be real nonnegative inverse variances matching observations")
    return {"grid": shape, "output_axes": axes,
            "spatial_axes": [i for i, name in enumerate(axes) if name in {"z", "y", "x"}],
            "reference_status": "available" if value.get("evaluation") else "unavailable",
            "problem": {"modality": domain, "unknown": {"quantity": quantity, "units": units},
                        "observation": {"domain": observation},
                        "forward_model": {"model_id": "sense_encoding" if domain == "mri" else "convolution",
                                          "conventions": model}}}


def snapshot_identity(paths):
    """Keep the established imaging digest: sorted basenames followed by file bytes."""
    identity = hashlib.sha256()
    paths = sorted(paths)
    total = 0
    for path in paths:
        identity.update(path.name.encode())
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                identity.update(chunk)
        total += path.stat().st_size
    return {"sha256": identity.hexdigest(), "files": len(paths), "bytes": total}


def prepare_case(source, target, domain, *, source_digest=None):
    path = copy_request(source, Path(target) / "case", domain, include_reference=True)
    if source_digest is None:
        source_digest = snapshot_identity(referenced_files(path, domain))["sha256"]
    if (not isinstance(source_digest, str) or len(source_digest) != 64
            or any(char not in "0123456789abcdef" for char in source_digest)):
        raise ValueError("Prepared case identity requires a SHA-256 source digest")
    return {"source": str(path), "native_case_id": domain + "-" + source_digest[:16],
            "partition": "validation", **case_metadata(path, domain)}
