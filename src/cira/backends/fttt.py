"""FTTT contracts and execution in the bound numerical interpreter."""
from pathlib import Path

from jsonschema import validate


def description(record):
    return {**record, "library_id": "fttt", "supported_devices": ["cpu", "cuda"],
            "display_name": record["algorithm_id"].upper(), "implemented": True,
            "task_types": ["reconstruction"], "outputs": ["sound_speed_mps"]}


def resolve(backend, algorithm, parameters, controls, variant):
    contract = backend.describe_algorithm(algorithm, variant).model_dump()
    validate(parameters, contract["config_schema"])
    return {"name": algorithm, "parameters": dict(parameters), "run_controls": controls}, contract["variant"]


# Both paths read the same public case and resolve the prior inside the frozen
# source tree. The stored experiment config therefore remains portable on replay.
DRIVER = """
import json, re, sys, yaml
from pathlib import Path
import torch
from ftttbench import prepare_config, read_case_hdf5, run
from ftttbench.algorithms.fttt.weight_bank import resolve_manifest

name, source, config_file, device, *outputs = sys.argv[1:]
case = read_case_hdf5(source)
config = yaml.safe_load(Path(config_file).read_text(encoding="utf-8"))
if name == "dps":
    dataset = case.metadata.get("dataset_id", "")
    if not isinstance(dataset, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", dataset):
        raise ValueError("DPS requires a dataset_id and a matching trained weight manifest")
    manifest = Path("src/ftttbench/_assets/weights") / dataset / "manifest.json"
    if not manifest.is_file():
        raise ValueError(f"Missing trained FTTT prior for dataset {dataset}")
    if not outputs:
        _, record = resolve_manifest(manifest)
        shape = record["training"].get("image_shape")
        if record["dataset_id"] != dataset or (shape and tuple(shape) != tuple(case.grid.shape)):
            raise ValueError("FTTT prior dataset or image shape does not match the case")
    config["parameters"]["prior_manifest"] = str(manifest.resolve())
deployment = {"neural_device": device}
if outputs:
    result = run(name, case, config, outputs[0], deployment=deployment, score=False)
    if str(result.status) == "failed":
        raise RuntimeError(result.failure_reason)
else:
    prepare_config(name, config, case=case, deployment=deployment)
    if device.startswith("cuda"):
        torch.empty(1, device=device)
    print(json.dumps({"executable": True, "device": device, "case_id": case.case_id,
                      "observation": case.measurement.observable}))
"""


def run(backend, request, source, config):
    output = Path(request.output_dir) / "numeric/backend"
    algorithm = request.algorithm_id or request.algorithm
    args = [algorithm, str(source), str(config), request.inputs.get("device", "cpu"), str(output)]
    completed = backend.command_runner(
        [backend.interpreter(), "-c", DRIVER, *args], cwd=backend.root,
        env=backend.environment(request.inputs.get("cpu_threads", 1)), timeout_s=request.seconds)
    return {"directory": output, "reconstruction": output / "result.h5", "returncode": completed.returncode}
