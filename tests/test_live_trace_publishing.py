"""Live trace streaming wrappers (USCT, imaging-lab) and native heartbeat regressions."""

import json
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace

import h5py
import numpy as np
import pytest
import yaml

from cira.backends.adapters import Benchlab
from cira.config import Settings, write_json
from cira.domain_flows.traces import read_trace
from cira.experiments import native
from cira.models import EvaluationProtocol, RunSpec


def _build_fake_usct_source(root: Path, *, legacy: bool = False):
    pkg = root / "src" / "usctbench"
    (pkg / "core").mkdir(parents=True, exist_ok=True)
    (pkg / "algorithms").mkdir(parents=True, exist_ok=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "core" / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "algorithms" / "__init__.py").write_text("", encoding="utf-8")
    if legacy:
        (pkg / "algorithms" / "configuration.py").write_text("# legacy marker\n", encoding="utf-8")
    else:
        (pkg / "algorithms" / "parameters.py").write_text("# current api marker\n", encoding="utf-8")

    (pkg / "core" / "stopping.py").write_text(
        """
from types import SimpleNamespace

class StopMonitor:
    def __init__(self, policy, work=None, *, iteration_unit='iteration'):
        self.policy = policy
        self.work = work
        self.iteration_unit = iteration_unit
        self.history = []
        self.stage_id = None

    def set_stage(self, stage_id):
        self.stage_id = stage_id

    def observe(self, iteration, *, residual_norm, observed_norm, objective,
                update_relative=None, validation_relative=None):
        rel = residual_norm / observed_norm if observed_norm > 0 else None
        self.history.append({
            'iteration': int(iteration),
            'elapsed_s': 0.05 * (iteration + 1),
            'residual_norm': float(residual_norm),
            'relative_residual': rel,
            'objective': float(objective),
            'relative_update': update_relative,
            'stage_id': self.stage_id,
            'validation_relative_residual': validation_relative,
        })
        return None
""",
        encoding="utf-8",
    )

    (pkg / "cli.py").write_text(
        """
import argparse, json, sys
from pathlib import Path
from types import SimpleNamespace
import yaml
from usctbench.core.stopping import StopMonitor

def main(argv=None):
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest='cmd')
    p = sub.add_parser('run')
    p.add_argument('algorithm')
    p.add_argument('--case', required=True)
    p.add_argument('--config', required=True)
    p.add_argument('--out', required=True)
    args = parser.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    cfg = yaml.safe_load(Path(args.config).read_text(encoding='utf-8')) or {}
    trace = out / 'numerical-progress.jsonl'
    live_counts = []
    if args.algorithm != 'fwi_wust':
        max_it = (cfg.get('run_controls') or {}).get('max_iterations') or 6
        mon = StopMonitor(SimpleNamespace(max_iterations=max_it), iteration_unit='cgls_step')
        mon.set_stage('nonlinear_update')
        for i in range(4):
            mon.observe(
                i,
                residual_norm=1.0 / (i + 1),
                observed_norm=2.0,
                objective=0.5 / ((i + 1) ** 2),
                update_relative=0.1 / (i + 1),
                validation_relative=0.6 / (i + 1),
            )
            if trace.is_file():
                lines = trace.read_text(encoding='utf-8').splitlines()
                live_counts.append(len(lines) - 1)
    target = out / 'legacy_case' if (Path(__file__).parent / 'algorithms' / 'configuration.py').exists() else out
    target.mkdir(parents=True, exist_ok=True)
    (target / 'result.h5').write_bytes(b'fake-h5')
    (out / 'observed-live-counts.json').write_text(json.dumps(live_counts), encoding='utf-8')
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
""",
        encoding="utf-8",
    )


def _build_fake_imaging_source(root: Path):
    pkg = root / "inv_framework"
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "capabilities.py").write_text("", encoding="utf-8")
    (pkg / "runner.py").write_text(
        """
import json
from pathlib import Path
from types import SimpleNamespace

def run_experiment(request, output):
    out = Path(output)
    out.mkdir(parents=True, exist_ok=True)
    trace = out / 'numerical-progress.jsonl'
    pre_header = json.loads(trace.read_text(encoding='utf-8').splitlines()[0]) if trace.is_file() else None
    (out / 'pre-header-seen.json').write_text(json.dumps(pre_header), encoding='utf-8')
    alg = request['algorithm']
    if alg == 'fbp':
        payload = {'status': 'success', 'iterations': 0, 'stopping_reason': 'closed_form', 'diagnostics': {}}
    elif alg == 'cg_sense':
        payload = {
            'status': 'success',
            'iterations': 2,
            'stopping_reason': 'converged',
            'diagnostics': {'normal_residual': 0.05, 'residual_history': [1.0, 0.3, 0.05]},
        }
    elif alg == 'richardson_lucy':
        payload = {
            'status': 'success',
            'iterations': 3,
            'stopping_reason': 'max_iterations',
            'diagnostics': {'poisson_nll_history': [12.5, 8.2, 6.1]},
        }
    else:
        payload = {
            'status': 'success',
            'iterations': 2,
            'stopping_reason': 'converged',
            'diagnostics': {
                'iterations_requested': 8,
                'convergence': {'trajectory': [{'iter': 1, 'objective': 4.0}, {'iter': 2, 'objective': 1.5}]},
            },
        }
    (out / 'result.json').write_text(json.dumps(payload), encoding='utf-8')
    (out / 'reconstruction.npy').write_bytes(b'fake-npy')
    return SimpleNamespace(status=payload['status'], stopping_reason=payload['stopping_reason'])
""",
        encoding="utf-8",
    )


@pytest.mark.parametrize("legacy", [False, True])
def test_usct_wrapper_streams_stop_monitor_iterates_live(tmp_path, legacy):
    source = tmp_path / "usct_src"
    _build_fake_usct_source(source, legacy=legacy)
    out_dir = tmp_path / "run_out"
    out_dir.mkdir()
    config = out_dir / "algorithm.yaml"
    config.write_text(
        yaml.safe_dump({"name": "straight_cgls", "parameters": {}, "run_controls": {"max_iterations": 6}}),
        encoding="utf-8",
    )
    case_path = out_dir / "case.h5"
    case_path.write_bytes(b"")

    backend = Benchlab(source, "usct", python_executable=sys.executable)
    run = SimpleNamespace(
        output_dir=out_dir,
        algorithm_id="straight_cgls",
        algorithm="straight_cgls",
        inputs={"cpu_threads": 1, "native_case_id": "legacy_case"},
        seconds=30,
    )
    result = backend.run(run, case_path, config)
    assert result["returncode"] == 0
    if legacy:
        assert result["reconstruction"] == out_dir / "numeric/backend/legacy_case/result.h5"
    else:
        assert result["reconstruction"] == out_dir / "numeric/backend/result.h5"

    trace_path = out_dir / "numeric/backend/numerical-progress.jsonl"
    assert trace_path.is_file()
    header, records, truncated = read_trace(trace_path, root=out_dir)
    assert not truncated
    assert header["supported"] is True
    assert header["algorithm_id"] == "straight_cgls"
    assert header["iteration_unit"] == "cgls_step"
    assert header["max_iterations"] == 6
    assert header["is_closed_form"] is False
    assert isinstance(header["started_at"], float)
    assert [r["iteration"] for r in records] == [0, 1, 2, 3]
    assert records[0]["relative_residual"] == pytest.approx(0.5)
    assert records[-1]["stage_id"] == "nonlinear_update"
    assert all(isinstance(r["timestamp"], float) for r in records)

    # Confirm each iterate was flushed live DURING observe(), not buffered until exit.
    live_counts = json.loads((out_dir / "numeric/backend/observed-live-counts.json").read_text(encoding="utf-8"))
    assert live_counts == [1, 2, 3, 4]


def test_usct_wrapper_fwi_wust_writes_unsupported_header_with_frequency_note(tmp_path):
    source = tmp_path / "usct_src"
    _build_fake_usct_source(source, legacy=False)
    out_dir = tmp_path / "run_fwi"
    out_dir.mkdir()
    config = out_dir / "algorithm.yaml"
    config.write_text(
        yaml.safe_dump({
            "name": "fwi_wust",
            "parameters": {"frequency_schedule_hz": [150000, 200000, 250000]},
            "run_controls": {"max_iterations": 3},
        }),
        encoding="utf-8",
    )
    case_path = out_dir / "case.h5"
    case_path.write_bytes(b"")

    backend = Benchlab(source, "usct", python_executable=sys.executable)
    run = SimpleNamespace(
        output_dir=out_dir,
        algorithm_id="fwi_wust",
        algorithm="fwi_wust",
        inputs={"cpu_threads": 1},
        seconds=30,
    )
    backend.run(run, case_path, config)
    header, records, _ = read_trace(out_dir / "numeric/backend/numerical-progress.jsonl", root=out_dir)
    assert header["supported"] is False
    assert header["is_closed_form"] is False
    assert header["algorithm_id"] == "fwi_wust"
    assert header["iteration_unit"] == "frequency_schedule_update"
    assert header["max_iterations"] == 3
    assert header["stage_note"] == "3 个频段 · 150–250 kHz"
    assert records == []


def test_usct_wrapper_io_failure_never_interrupts_solver(tmp_path):
    source = tmp_path / "usct_src"
    _build_fake_usct_source(source, legacy=False)
    out_dir = tmp_path / "run_io_err"
    # Pre-create a directory at the trace file path so any file open raises OSError/IsADirectoryError.
    (out_dir / "numeric/backend/numerical-progress.jsonl").mkdir(parents=True)
    config = out_dir / "algorithm.yaml"
    config.write_text(
        yaml.safe_dump({"name": "straight_cgls", "parameters": {}, "run_controls": {"max_iterations": 4}}),
        encoding="utf-8",
    )
    case_path = out_dir / "case.h5"
    case_path.write_bytes(b"")

    backend = Benchlab(source, "usct", python_executable=sys.executable)
    run = SimpleNamespace(
        output_dir=out_dir,
        algorithm_id="straight_cgls",
        algorithm="straight_cgls",
        inputs={"cpu_threads": 1},
        seconds=30,
    )
    result = backend.run(run, case_path, config)
    assert result["returncode"] == 0
    assert result["reconstruction"].is_file()


def test_imaging_wrapper_closed_form_and_post_run_trajectory_normalization(tmp_path):
    source = tmp_path / "imaging_src"
    _build_fake_imaging_source(source)

    # 1) CT closed-form FBP
    ct_case = tmp_path / "ct_public"
    (ct_case / "case").mkdir(parents=True)
    catalog = ct_case / "catalog.json"
    catalog.write_text(json.dumps({"cases": [{"case_id": "c1"}]}), encoding="utf-8")
    (ct_case / "case/case.json").write_text(json.dumps({"execution": {"backend": "torch"}}), encoding="utf-8")
    fbp_dir = tmp_path / "fbp_run"
    fbp_dir.mkdir()
    fbp_cfg = fbp_dir / "algorithm.yaml"
    fbp_cfg.write_text(yaml.safe_dump({"name": "fbp", "parameters": {}}), encoding="utf-8")
    ct_backend = Benchlab(source, "ct", python_executable=sys.executable)
    ct_backend.run(
        SimpleNamespace(output_dir=fbp_dir, algorithm_id="fbp", algorithm="fbp", inputs={"device": "cpu"}, seconds=30),
        catalog,
        fbp_cfg,
    )
    fbp_trace = fbp_dir / "numeric/backend/numerical-progress.jsonl"
    fbp_header, fbp_records, _ = read_trace(fbp_trace, root=fbp_dir)
    assert fbp_header["supported"] is False
    assert fbp_header["is_closed_form"] is True
    assert fbp_header["iteration_unit"] == "closed_form_reconstruction"
    assert fbp_header["max_iterations"] is None
    assert fbp_records == []
    seen = json.loads((fbp_dir / "numeric/backend/pre-header-seen.json").read_text(encoding="utf-8"))
    assert seen["is_closed_form"] is True

    # 2) MRI cg_sense with residual_history post-run normalization
    mri_req = tmp_path / "mri_request.json"
    mri_req.write_text(json.dumps({"inputs": {"kspace": {"path": "arr.npy"}}}), encoding="utf-8")
    (tmp_path / "arr.npy").write_bytes(b"")
    mri_dir = tmp_path / "mri_run"
    mri_dir.mkdir()
    mri_cfg = mri_dir / "algorithm.yaml"
    mri_cfg.write_text(yaml.safe_dump({"name": "cg_sense", "parameters": {"max_iter": 10}}), encoding="utf-8")
    mri_backend = Benchlab(source, "mri", python_executable=sys.executable)
    mri_backend.run(
        SimpleNamespace(output_dir=mri_dir, algorithm_id="cg_sense", algorithm="cg_sense", inputs={"device": "cpu"}, seconds=30),
        mri_req,
        mri_cfg,
    )
    pre_mri = json.loads((mri_dir / "numeric/backend/pre-header-seen.json").read_text(encoding="utf-8"))
    assert pre_mri["supported"] is False
    assert pre_mri["is_closed_form"] is False
    assert pre_mri["max_iterations"] == 10
    mri_header, mri_records, _ = read_trace(mri_dir / "numeric/backend/numerical-progress.jsonl", root=mri_dir)
    assert mri_header["supported"] is True
    assert mri_header["source"] == "completed trajectory"
    assert mri_header["max_iterations"] == 10
    assert mri_records == [
        {"iteration": 0, "residual_norm": 1.0},
        {"iteration": 1, "residual_norm": 0.3},
        {"iteration": 2, "residual_norm": 0.05},
    ]

    # 3) Deconvolution richardson_lucy with poisson_nll_history
    dec_dir = tmp_path / "dec_run"
    dec_dir.mkdir()
    dec_cfg = dec_dir / "algorithm.yaml"
    dec_cfg.write_text(yaml.safe_dump({"name": "richardson_lucy", "parameters": {"num_iterations": 5}}), encoding="utf-8")
    dec_backend = Benchlab(source, "deconvolution", python_executable=sys.executable)
    dec_backend.run(
        SimpleNamespace(output_dir=dec_dir, algorithm_id="richardson_lucy", algorithm="richardson_lucy", inputs={"device": "cpu"}, seconds=30),
        mri_req,
        dec_cfg,
    )
    dec_header, dec_records, _ = read_trace(dec_dir / "numeric/backend/numerical-progress.jsonl", root=dec_dir)
    assert dec_header["supported"] is True
    assert dec_header["max_iterations"] == 5
    assert dec_records == [
        {"iteration": 1, "objective": 12.5},
        {"iteration": 2, "objective": 8.2},
        {"iteration": 3, "objective": 6.1},
    ]

    # 4) Generic convergence.trajectory with `iter` field
    traj_dir = tmp_path / "traj_run"
    traj_dir.mkdir()
    traj_cfg = traj_dir / "algorithm.yaml"
    traj_cfg.write_text(yaml.safe_dump({"name": "admm", "parameters": {}}), encoding="utf-8")
    mri_backend.run(
        SimpleNamespace(output_dir=traj_dir, algorithm_id="admm", algorithm="admm", inputs={"device": "cpu"}, seconds=30),
        mri_req,
        traj_cfg,
    )
    traj_header, traj_records, _ = read_trace(traj_dir / "numeric/backend/numerical-progress.jsonl", root=traj_dir)
    assert traj_header["supported"] is True
    assert traj_header["max_iterations"] == 8
    assert [r["iteration"] for r in traj_records] == [1, 2]
    assert [r["objective"] for r in traj_records] == [4.0, 1.5]


def test_native_progress_preserves_started_at_labels_and_heartbeat_thread(tmp_path, monkeypatch):
    run_dir = tmp_path / "run_hb"
    run_dir.mkdir()
    dummy_run = SimpleNamespace(output_dir=run_dir)

    native.progress(dummy_run, 1, "prepare_public_input")
    p1 = json.loads((run_dir / "progress.json").read_text(encoding="utf-8"))
    assert p1["phase"] == "prepare_public_input"
    assert p1["phase_label"] == "准备输入"
    assert p1["current"] == 1 and p1["total"] == 4
    first_started = p1["started_at"]

    time.sleep(0.02)
    native.progress(dummy_run, 2, "numerical_solver")
    p2 = json.loads((run_dir / "progress.json").read_text(encoding="utf-8"))
    assert p2["phase_label"] == "反演计算"
    assert p2["started_at"] == first_started
    assert p2["updated_at"] >= p1["updated_at"]

    native.progress(dummy_run, 4, "diagnostics_and_panels")
    p4 = json.loads((run_dir / "progress.json").read_text(encoding="utf-8"))
    assert p4["phase_label"] == "诊断出图"
    assert p4["current"] == 4 and p4["total"] == 4
    assert p4["started_at"] == first_started

    native.progress(dummy_run, 5, "finished")
    p5 = json.loads((run_dir / "progress.json").read_text(encoding="utf-8"))
    assert p5["phase_label"] == "已完成"
    assert p5["current"] == 4 and p5["total"] == 4
    assert p5["started_at"] == first_started

    # Now verify execute()'s heartbeat refreshes progress.json during backend.run() and stops cleanly.
    exec_dir = tmp_path / "run_exec"
    exec_dir.mkdir()
    (exec_dir / "algorithm.yaml").write_text("name: straight_cgls\nparameters: {}\n", encoding="utf-8")
    backend_root = tmp_path / "export_root"
    (backend_root / "src").mkdir(parents=True)
    (backend_root / "UPSTREAM_VERSION").write_text("v1\n", encoding="utf-8")
    settings = Settings(
        workspace=tmp_path / "ws",
        data_root=tmp_path / "data",
        knowledge_root=tmp_path / "kn",
        backend_roots={"usct": backend_root},
        execution="local-trusted",
        source_layout="export",
    )
    settings.workspace.mkdir()
    settings.data_root.mkdir()
    run_spec = RunSpec(
        run_id="hb-run-1",
        study_id="hb-study",
        backend="usct",
        algorithm="straight_cgls",
        algorithm_id="straight_cgls",
        physics_variant="cgls",
        case_id="case-1",
        parameters={},
        seed=0,
        seconds=30,
        evaluation=EvaluationProtocol(protocol_id="p1", units="m/s"),
        versions={"harness": "1.0.0"},
        output_dir=str(exec_dir),
        inputs={"device": "cpu"},
    )
    observed_updates = []

    class SlowBackend:
        root = backend_root
        command_runner = None

        def run(self, r, public, cfg):
            for _ in range(5):
                time.sleep(0.06)
                snap = json.loads((exec_dir / "progress.json").read_text(encoding="utf-8"))
                observed_updates.append((snap["started_at"], snap["updated_at"], snap["phase"]))
            out = exec_dir / "numeric/backend"
            out.mkdir(parents=True, exist_ok=True)
            h5_path = out / "result.h5"
            with h5py.File(h5_path, "w") as handle:
                handle.attrs["status"] = "success"
                handle["sound_speed_mps"] = np.full((4, 4), 1500.0)
            return {"reconstruction": h5_path, "directory": out, "returncode": 0}

    monkeypatch.setattr(native, "HEARTBEAT_INTERVAL_S", 0.04)
    monkeypatch.setattr(native, "native_backend", lambda *_: SlowBackend())
    monkeypatch.setattr(native, "stage_case", lambda inputs, target, data_root: (target.mkdir(parents=True, exist_ok=True) or target / "case.h5"))
    monkeypatch.setattr("cira.backends.model_resources.stage_config", lambda inputs, cfg, pub, num: cfg)
    monkeypatch.setattr(native, "evaluate", lambda r, rec, root: ({"evaluation_status": "valid", "valid": True, "metrics": {"image.rmse": 1.0}}, {}))
    monkeypatch.setattr("cira.diagnostics.service.generate", lambda s, r, res: {})

    result = native.execute(settings, run_spec)
    assert result.status == "completed"
    # Heartbeat updated `updated_at` multiple times while keeping `started_at` constant.
    unique_updated = {u for _, u, _ in observed_updates}
    unique_started = {s for s, _, _ in observed_updates}
    assert len(unique_updated) >= 2
    assert len(unique_started) == 1
    assert all(ph == "numerical_solver" for _, _, ph in observed_updates)
    # Heartbeat thread is stopped and joined cleanly.
    lingering = [t for t in threading.enumerate() if t.name == "progress-heartbeat-hb-run-1"]
    assert lingering == []
    final_progress = json.loads((exec_dir / "progress.json").read_text(encoding="utf-8"))
    assert final_progress["phase"] == "finished"
    assert final_progress["phase_label"] == "已完成"
    assert final_progress["started_at"] == next(iter(unique_started))


def test_native_execute_stops_heartbeat_thread_on_solver_error(tmp_path, monkeypatch):
    exec_dir = tmp_path / "run_err"
    exec_dir.mkdir()
    (exec_dir / "algorithm.yaml").write_text("name: straight_cgls\nparameters: {}\n", encoding="utf-8")
    backend_root = tmp_path / "export_root"
    (backend_root / "src").mkdir(parents=True)
    (backend_root / "UPSTREAM_VERSION").write_text("v1\n", encoding="utf-8")
    settings = Settings(
        workspace=tmp_path / "ws",
        data_root=tmp_path / "data",
        knowledge_root=tmp_path / "kn",
        backend_roots={"usct": backend_root},
        execution="local-trusted",
        source_layout="export",
    )
    settings.workspace.mkdir()
    settings.data_root.mkdir()
    run_spec = RunSpec(
        run_id="hb-err-1",
        study_id="hb-study",
        backend="usct",
        algorithm="straight_cgls",
        algorithm_id="straight_cgls",
        physics_variant="cgls",
        case_id="case-1",
        parameters={},
        seed=0,
        seconds=30,
        evaluation=EvaluationProtocol(protocol_id="p1", units="m/s"),
        versions={"harness": "1.0.0"},
        output_dir=str(exec_dir),
        inputs={"device": "cpu"},
    )

    class FailingBackend:
        root = backend_root
        command_runner = None

        def run(self, r, public, cfg):
            time.sleep(0.08)
            raise RuntimeError("boom")

    monkeypatch.setattr(native, "HEARTBEAT_INTERVAL_S", 0.03)
    monkeypatch.setattr(native, "native_backend", lambda *_: FailingBackend())
    monkeypatch.setattr(native, "stage_case", lambda inputs, target, data_root: (target.mkdir(parents=True, exist_ok=True) or target / "case.h5"))
    monkeypatch.setattr("cira.backends.model_resources.stage_config", lambda inputs, cfg, pub, num: cfg)

    with pytest.raises(RuntimeError, match="boom"):
        native.execute(settings, run_spec)
    lingering = [t for t in threading.enumerate() if t.name == "progress-heartbeat-hb-err-1"]
    assert lingering == []
