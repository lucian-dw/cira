"""Run five tiny, real CPU workflows using imaging-lab's pinned sample inputs.

Run from an installed harness environment; --backend-python selects the numerical runtime.
No packages are installed and no GPU or network is used. All evidence goes to a new
--output directory. This validates integration, not general reconstruction quality.
"""
from __future__ import annotations

import argparse
import importlib.metadata
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import h5py
import numpy as np
import yaml

from cira.config import Settings, write_json
from cira.data_assets import DataAssets
from cira.domain_flows.service import DomainFlows
from cira.experiments.service import ExperimentService
from cira.experiments.worker import Worker
from cira.libraries import Libraries
from cira.projects import Projects

from cira.capability_catalog import release_catalog

PIN = release_catalog()["libraries"]["ct"]["revision"]
DOMAINS = ("ct", "mri", "deconvolution")


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def source_revision(source):
    if (source / ".git").exists():
        return subprocess.check_output(
            ["git", "-C", str(source), "rev-parse", "HEAD"], text=True
        ).strip()
    return (source / "UPSTREAM_VERSION").read_text().strip()


def baselines(source, output, backend_python=sys.executable):
    env = {**os.environ, "PYTHONPATH": str(source), "OMP_NUM_THREADS": "1",
           "MKL_NUM_THREADS": "1", "CUDA_VISIBLE_DEVICES": ""}
    for domain in DOMAINS:
        with (output / (domain + ".log")).open("w") as log:
            subprocess.run(
                [backend_python, "-m", "inv_framework.runner", "--config",
                 str(source / "examples/minimal_cpu" / domain / "request.yaml"),
                 "--output", str(output / domain)],
                env=env, cwd=output, stdout=log, stderr=subprocess.STDOUT,
                check=True, timeout=60,
            )
        result = json.loads((output / domain / "result.json").read_text())
        check(result["status"] == "success", f"{domain}: upstream baseline failed")


def attach(settings, source, backend_python=sys.executable):
    libraries = Libraries(settings)
    plan = libraries.plan("ct", mode="attach", source_path=str(source),
                          python_executable=backend_python, environment_mode="reuse",
                          target_device="cpu")
    state = libraries.confirm(plan["id"])
    deadline = time.monotonic() + 90
    while state["status"] not in {"failed", "completed", "cancelled"}:
        check(time.monotonic() < deadline, "Timed out while attaching the CPU runtime")
        time.sleep(.2)
        state = libraries.status(plan["id"])
    check(state["status"] == "completed", "Attach failed: " + str(state.get("error")))
    binding = libraries.binding("ct")
    check(binding["upstream_revision"] == PIN, "Binding lost pinned upstream provenance")
    domains = {row.get("modality") for row in binding["algorithms"]}
    check(domains == set(DOMAINS), "Attach did not discover all three imaging domains")
    export = Path(binding["source_path"])
    for domain in ("mri", "deconvolution"):
        check((export / "configs" / domain / "algorithms").is_dir(),
              "Frozen export omitted domain configurations")
    return binding


def prepare_case(source, directory, domain, reference):
    shutil.copytree(source / "examples/minimal_cpu" / domain, directory)
    path = directory / "request.yaml"
    request = yaml.safe_load(path.read_text())
    if not reference:
        request.pop("evaluation", None)
        path.write_text(yaml.safe_dump(request))
    if domain == "ct":
        # CT intentionally retains its established catalog-backed adapter.
        case = directory / "case"
        case.mkdir()
        write_json(directory / "catalog.json",
                   {"cases": [{"case_id": "minimal-ct", "path": "case"}]})
        write_json(case / "case.json", {
            "schema_version": "1.0", "case_id": "minimal-ct", "dimension": 2,
            "geometry": request["model"]["geometry"],
            "measurement": request["model"]["measurement"],
            "ground_truth": {"data_range": .02},
        })
        with np.load(directory / "input.npz") as arrays, h5py.File(case / "arrays.h5", "w") as handle:
            handle["measurement/y_observed"] = arrays["observation"]
            handle["measurement/y_clean"] = arrays["observation"]
            handle["truth/x"] = arrays["reference"]
        path = directory / "catalog.json"
    return path, request


def workflows(settings, source, output):
    projects = Projects(settings)
    project = projects.open(str(output), trusted=True)
    session_id = projects.create_session(project["id"])["id"]
    flows = DomainFlows(ExperimentService(settings))
    worker = Worker(settings)
    summary = []
    for domain in DOMAINS:
        for reference in ([True] if domain == "ct" else [True, False]):
            label = domain + ("" if reference else "-no-reference")
            path, request = prepare_case(source, settings.data_root / label, domain, reference)
            asset = DataAssets(settings).register(
                source_path=str(path), kind=domain + "_case", library_id=domain,
                project_id=project["id"], visibility="synthetic_public")
            method = {"algorithm_id": request["algorithm"], "parameters": request.get("params", {}),
                      "run_controls": {"max_iterations": 50} if domain != "ct" else {}}
            if domain != "ct":
                method["parameters"]["tolerance"] = request["stopping_policy"]["tolerance"]
            draft = flows.draft({
                "session_id": session_id, "library_id": domain,
                "dataset": {"asset_id": asset["id"]}, "methods": [method],
                "per_run_seconds": 30, "preparation_seconds": 30, "total_seconds": 120,
                "data_range": request.get("evaluation", {}).get("data_range", 1.),
                "evaluation_region": "full_image", "objective": "CPU acceptance: " + label,
            })
            validation = flows.validate(draft["id"])
            check(validation["valid"], f"{label}: {validation['field_errors']}")
            row = flows.confirm(draft["id"], draft["revision"])
            check(flows.confirm(draft["id"], draft["revision"])["id"] == row["id"],
                  "Repeated confirmation created a second workflow")
            deadline = time.monotonic() + 150
            while row["status"] not in {"completed", "completed_with_failures", "failed", "cancelled"}:
                check(time.monotonic() < deadline, f"{label}: workflow timed out")
                worker.tick()
                row = flows.read(row["id"])
                time.sleep(.1)
            write_json(output / (label + "-workflow.json"), row)
            check(row["status"] == "completed", f"{label}: {row.get('error', row['status'])}")
            result = row["report"]["results"][0]
            expected_status = "valid" if reference else "unavailable"
            check(result["evaluation_status"] == expected_status, f"{label}: wrong evaluation status")
            if not reference:
                check(result["metrics"] == {} and row["report"]["ranking"] == [],
                      f"{label}: fabricated metrics or ranking without a reference")
            native = Path(result["artifacts"]["native_result"])
            native_result = json.loads(native.read_text())
            reconstruction = np.load(native.parent / "reconstruction.npy")
            expected = np.load(output / "baseline" / domain / "reconstruction.npy")
            np.testing.assert_allclose(reconstruction, expected, rtol=1e-10, atol=1e-10)
            check(reconstruction.dtype == expected.dtype and np.isfinite(reconstruction).all(),
                  f"{label}: changed dtype or nonfinite reconstruction")
            staging = native.parents[1] / "staging"
            check(not any("reference" in p.name for p in staging.rglob("*")),
                  f"{label}: evaluation reference leaked into solver staging")
            if domain != "ct":
                staged = json.loads((staging / "request.json").read_text())
                check("evaluation" not in staged and staged["model"] == request["model"],
                      f"{label}: staging changed physics or exposed reference")
                check(set(p.name for p in staging.iterdir()) == {
                    "request.json", *[name + ".npy" for name in request["inputs"]]},
                    f"{label}: staging copied undeclared NPZ arrays")
                check(native_result["metrics"] == {}, "Solver was given private evaluation data")
            summary.append({
                "case": label, "workflow_id": row["id"], "run_id": result["run_id"],
                "status": result["status"], "evaluation_status": result["evaluation_status"],
                "metrics": result["metrics"], "stopping": result["numerical_stopping"],
                "output_shape": list(reconstruction.shape), "output_dtype": str(reconstruction.dtype),
                "reference_isolated": True, "native_matches_baseline": True,
                "report_path": str(settings.workspace / "domain-flows" / row["id"] / "report.json"),
            })
            write_json(output / "acceptance-summary.json", summary)
            print(label, result["status"], result["evaluation_status"], result["metrics"], flush=True)
    return summary


def replay(settings, results, output, backend_python=sys.executable):
    """Re-run the exported bundle using only its frozen code and selected data."""
    from cira.bundle import export_bundle, prepare_replay, verify_replay

    original = ExperimentService(settings)
    studies = [original.store.job(row["run_id"])["study_id"] for row in results]
    bundle = output / "bundle"
    export_bundle(original, studies, bundle)
    prepared = prepare_replay(bundle, output / "replay-state",
                              backend_pythons={"ct": backend_python})
    restored_settings = Settings.load(prepared["config"])
    worker = Worker(restored_settings)
    deadline = time.monotonic() + 180
    while any(job["status"] not in {"completed", "failed", "cancelled"}
              for job in worker.store.jobs()):
        check(time.monotonic() < deadline, "Bundle replay timed out")
        worker.tick()
        time.sleep(.1)
    restored = ExperimentService(restored_settings)
    report = verify_replay(restored, bundle, atol=0, rtol=0)
    check(len(report["rows"]) == len(results), "Bundle replay omitted a run")
    for row in report["rows"]:
        run_id = row["run_id"]
        before = original.get(run_id)["result"]
        after = restored.get(run_id)["result"]
        check(row["execution_status"] == "completed", f"Replay failed: {run_id}")
        check(after["evaluation_status"] == before["evaluation_status"],
              "Replay changed reference availability")
        np.testing.assert_array_equal(np.load(before["artifacts"]["reconstruction"]),
                                      np.load(after["artifacts"]["reconstruction"]))
        row["reconstruction_identical"] = True
        if before["evaluation_status"] == "valid":
            check(row["reproduced"], f"Replay metrics changed: {run_id}")
        else:
            check(after["metrics"] == {} and not row["reproduced"],
                  "Replay fabricated scientific metrics without a reference")
    # all_reproduced remains false for reference-free rows: array reproducibility
    # and reference-based scientific metric verification are separate claims.
    report["all_reconstructions_identical"] = True
    write_json(output / "bundle-replay-report.json", report)
    print(f"PASS: {len(report['rows'])} bundle replays; all arrays identical", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--imaging-source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="New directory for all evidence")
    parser.add_argument("--backend-python", default=sys.executable)
    parser.add_argument("--with-replay", action="store_true", help="Export and re-run all five cases")
    args = parser.parse_args()
    source, output = args.imaging_source.resolve(), args.output.resolve()
    check(source_revision(source) == PIN, "Use the documented pinned imaging-lab revision")
    check(not output.exists(), "Choose a new output directory; existing evidence is never overwritten")
    output.mkdir(parents=True)
    (output / "baseline").mkdir()
    baselines(source, output / "baseline", args.backend_python)
    write_json(output / "config.json", {
        "workspace": "state", "data_root": "data", "knowledge_root": "knowledge",
        "execution": "local-trusted",
    })
    settings = Settings.load(output / "config.json")
    settings.data_root.mkdir(exist_ok=True)
    settings.knowledge_root.mkdir(exist_ok=True)
    binding = attach(settings, source, args.backend_python)
    write_json(output / "binding.json", binding)
    write_json(output / "environment.json", {
        "python": sys.version, "platform": sys.platform, "upstream_revision": PIN,
        "solver_python": args.backend_python,
        "packages": binding.get("runtime", {}).get("packages", {}),
        "scope": "CPU, synthetic examples, trusted local processes; no isolation/GPU acceptance",
    })
    results = workflows(settings, source, output)
    if args.with_replay:
        replay(settings, results, output, args.backend_python)
    print(f"PASS: {len(results)} real CPU workflows. Evidence: {output}", flush=True)


if __name__ == "__main__":
    main()
