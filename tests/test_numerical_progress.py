"""Trace readers keep complete numerical records after interruption and expose live metadata."""

import json
from pathlib import Path
from types import SimpleNamespace
import time

from cira.domain_flows.traces import read_trace, workflow_progress
from cira.models import EvaluationProtocol, RunSpec


def _make_run(output_dir: Path, *, run_id="run-1", backend="usct", algorithm="straight_cgls",
              variant="cgls", parameters=None, inputs=None, native_config=None):
    output_dir.mkdir(parents=True, exist_ok=True)
    return RunSpec(
        run_id=run_id,
        study_id="study-1",
        backend=backend,
        algorithm=algorithm,
        algorithm_id=algorithm,
        physics_variant=variant,
        case_id="case-1",
        parameters=parameters or {},
        seed=0,
        seconds=120,
        evaluation=EvaluationProtocol(protocol_id="eval-1"),
        versions={"harness": "1.0.0"},
        output_dir=str(output_dir),
        inputs=inputs or {},
        native_config=native_config or {},
    )


def _make_flows(workflow: dict, jobs: dict[str, dict]):
    class FakeStore:
        def job(self, run_id: str):
            if run_id not in jobs:
                raise KeyError(run_id)
            return jobs[run_id]

    return SimpleNamespace(
        read=lambda wid: workflow,
        service=SimpleNamespace(store=FakeStore()),
    )


def test_trace_tail_is_bounded_and_ignores_interrupted_row(tmp_path):
    path = tmp_path / "numerical-progress.jsonl"
    header = {"supported": True, "iteration_unit": "cgls_step"}
    records = [{"iteration": i, "objective": 1 / (i + 1)} for i in range(750)]
    path.write_text("\n".join(json.dumps(row) for row in [header, *records]) + '\n{"iteration":')
    actual_header, actual, truncated = read_trace(path, root=tmp_path)
    assert actual_header == header
    assert actual == records[-500:]
    assert truncated


def test_workflow_progress_live_trace_and_incremental_metadata(tmp_path):
    out = tmp_path / "run-live"
    run = _make_run(
        out,
        run_id="flow-1-1-run",
        algorithm="born",
        variant="wkb_nonlinear",
        inputs={"run_controls": {"max_iterations": 20}},
    )
    now = time.time()
    (out / "progress.json").write_text(
        json.dumps({
            "seq": 2,
            "phase": "numerical_solver",
            "phase_label": "反演计算",
            "current": 2,
            "total": 4,
            "started_at": now - 12.0,
            "updated_at": now - 1.0,
        }),
        encoding="utf-8",
    )
    trace = out / "numeric/backend/numerical-progress.jsonl"
    trace.parent.mkdir(parents=True)
    header = {
        "supported": True,
        "algorithm_id": "born",
        "iteration_unit": "Ray-Born outer step",
        "max_iterations": 20,
        "is_closed_form": False,
        "started_at": now - 11.5,
        "residual_scope": "training_data",
        "relative_residual_units": "dimensionless",
    }
    rows = [
        {
            "iteration": i,
            "elapsed_s": 0.5 * i,
            "residual_norm": 1.0 / (i + 1),
            "relative_residual": 0.5 / (i + 1),
            "objective": 0.25 / (i + 1),
            "stage_id": "nonlinear_update",
            "timestamp": now - (5 - i),
        }
        for i in range(1, 6)
    ]
    trace.write_text(
        "\n".join(json.dumps(item) for item in [header, *rows]) + "\n",
        encoding="utf-8",
    )
    workflow = {"id": "flow-1", "status": "waiting_for_job", "run_ids": ["flow-1-1-run"], "plan": {"methods": []}}
    jobs = {"flow-1-1-run": {"status": "running", "started": now - 12.0, "spec": run.model_dump_json(), "result": None}}

    payload = workflow_progress(_make_flows(workflow, jobs), "flow-1")
    assert payload["workflow_id"] == "flow-1"
    assert len(payload["runs"]) == 1
    row = payload["runs"][0]
    assert row["run_id"] == "flow-1-1-run"
    assert row["status"] == "running"
    assert row["algorithm_id"] == "born"
    assert row["variant"] == "wkb_nonlinear"
    assert row["iteration_unit"] == "Ray-Born outer step"
    assert row["supported"] is True
    assert row["availability"] == "available"
    assert row["source"] == "native accepted iterates"
    assert row["simulated"] is False
    assert row["truncated"] is False
    assert row["residual_scope"] == "training_data"
    assert row["relative_residual_units"] == "dimensionless"
    assert row["reason"] is None
    assert row["reason_code"] == "live_trace"
    assert row["phase"] == "numerical_solver"
    assert row["phase_label"] == "反演计算"
    assert row["phase_index"] == 2
    assert row["phase_total"] == 4
    assert row["current_iteration"] == 5
    assert row["max_iterations"] == 20
    assert row["is_closed_form"] is False
    assert row["started_at"] == now - 12.0
    assert row["updated_at"] >= now - 1.5
    assert row["elapsed_s"] >= 11.0
    assert row["alive"] is True
    assert row["stage_note"] == "非线性外层更新"
    assert len(row["records"]) == 5


def test_workflow_progress_fallbacks_to_trajectory_and_curve_json(tmp_path):
    # 1) Historical completed run with trajectory.json (>500 rows + legacy `iter` field) and timings.json.
    out_traj = tmp_path / "run-traj"
    run_traj = _make_run(
        out_traj,
        run_id="flow-hist-1-run",
        algorithm="straight_cgls",
        variant="cgls",
        inputs={"run_controls": {"max_iterations": 520}},
    )
    (out_traj / "trajectory.json").write_text(
        json.dumps({
            "iteration_unit": "cgls_step",
            "source": "native iteration_history",
            "records": [{"iter": i, "residual_norm": 1.0 / (i + 1), "relative_residual": 0.5 / (i + 1)} for i in range(520)],
        }),
        encoding="utf-8",
    )
    (out_traj / "timings.json").write_text(
        json.dumps({"total_seconds": 4.25, "phases_seconds": {"native_process_and_export": 3.0}}),
        encoding="utf-8",
    )
    # 2) Completed run with header-only jsonl + curve.json fallback.
    out_curve = tmp_path / "run-curve"
    run_curve = _make_run(
        out_curve,
        run_id="flow-hist-2-run",
        backend="mri",
        algorithm="cg_sense",
        variant="cartesian",
        native_config={"parameters": {"max_iter": 10}},
    )
    trace = out_curve / "numeric/backend/numerical-progress.jsonl"
    trace.parent.mkdir(parents=True)
    trace.write_text(json.dumps({"supported": False, "algorithm_id": "cg_sense", "max_iterations": 10}) + "\n", encoding="utf-8")
    (out_curve / "curve.json").write_text(
        json.dumps({"simulated": False, "residual": [1.0, 0.4, 0.08]}),
        encoding="utf-8",
    )

    workflow = {
        "id": "flow-hist",
        "status": "completed",
        "run_ids": ["flow-hist-1-run", "flow-hist-2-run"],
        "plan": {"methods": []},
    }
    jobs = {
        "flow-hist-1-run": {"status": "completed", "started": 100.0, "ended": 105.0, "spec": run_traj.model_dump_json(), "result": None},
        "flow-hist-2-run": {"status": "completed", "started": 200.0, "ended": 203.5, "spec": run_curve.model_dump_json(), "result": None},
    }
    payload = workflow_progress(_make_flows(workflow, jobs), "flow-hist")
    first, second = payload["runs"]

    assert first["supported"] is True
    assert first["availability"] == "available"
    assert first["source"] == "completed trajectory"
    assert first["reason"] is None
    assert first["reason_code"] == "completed_trajectory"
    assert first["iteration_unit"] == "cgls_step"
    assert first["truncated"] is True
    assert len(first["records"]) == 500
    assert first["records"][0]["iteration"] == 20
    assert first["current_iteration"] == 519
    assert first["max_iterations"] == 520
    assert first["phase"] == "finished"
    assert first["phase_label"] == "已完成"
    assert first["phase_index"] == 4
    assert first["elapsed_s"] == 4.25
    assert first["alive"] is False

    assert second["supported"] is True
    assert second["availability"] == "available"
    assert second["source"] == "completed trajectory"
    assert second["reason"] is None
    assert second["reason_code"] == "completed_trajectory"
    assert second["records"] == [
        {"iteration": 1, "residual_norm": 1.0},
        {"iteration": 2, "residual_norm": 0.4},
        {"iteration": 3, "residual_norm": 0.08},
    ]
    assert second["current_iteration"] == 3
    assert second["max_iterations"] == 10
    assert second["elapsed_s"] == 3.5


def test_workflow_progress_chinese_states_and_planned_queued_runs(tmp_path):
    now = time.time()
    # Queued submitted job
    run_queued = _make_run(tmp_path / "q", run_id="r-queued", algorithm="bent_ray_gn", variant="eikonal_gn",
                           inputs={"run_controls": {"max_iterations": 15}})
    # Running starting solver (no jsonl yet)
    run_starting = _make_run(tmp_path / "s", run_id="r-starting", algorithm="straight_sirt", variant="sirt",
                             inputs={"run_controls": {"max_iterations": 30}})
    # Running waiting for first iterate (header supported=True, 0 rows)
    out_wait = tmp_path / "w"
    run_wait = _make_run(out_wait, run_id="r-wait", algorithm="straight_sart", variant="sart",
                         inputs={"run_controls": {"max_iterations": 25}})
    (out_wait / "numeric/backend").mkdir(parents=True)
    (out_wait / "numeric/backend/numerical-progress.jsonl").write_text(
        json.dumps({"supported": True, "iteration_unit": "full_sweep", "max_iterations": 25}) + "\n",
        encoding="utf-8",
    )
    # Closed-form FBP running
    run_fbp = _make_run(tmp_path / "fbp", run_id="r-fbp", backend="ct", algorithm="fbp", variant="parallel_2d")
    # External kernel FWI running
    out_fwi = tmp_path / "fwi"
    run_fwi = _make_run(out_fwi, run_id="r-fwi", algorithm="fwi_wust", variant="wust")
    (out_fwi / "numeric/backend").mkdir(parents=True)
    (out_fwi / "numeric/backend/numerical-progress.jsonl").write_text(
        json.dumps({
            "supported": False,
            "algorithm_id": "fwi_wust",
            "iteration_unit": "frequency_schedule_update",
            "is_closed_form": False,
            "stage_note": "3 个频段 · 150–250 kHz",
        }) + "\n",
        encoding="utf-8",
    )
    # Terminal supported with 0 iterates
    out_no_iter = tmp_path / "no-iter"
    run_no_iter = _make_run(out_no_iter, run_id="r-no-iter", algorithm="straight_cgls")
    (out_no_iter / "numeric/backend").mkdir(parents=True)
    (out_no_iter / "numeric/backend/numerical-progress.jsonl").write_text(
        json.dumps({"supported": True, "iteration_unit": "cgls_step"}) + "\n",
        encoding="utf-8",
    )
    # Terminal with no trace file at all
    run_no_trace = _make_run(tmp_path / "no-trace", run_id="r-no-trace", backend="ct", algorithm="dip")
    # Corrupted trace file
    out_bad = tmp_path / "bad"
    run_bad = _make_run(out_bad, run_id="r-bad", algorithm="straight_cgls")
    (out_bad / "numeric/backend").mkdir(parents=True)
    (out_bad / "numeric/backend/numerical-progress.jsonl").write_text('["invalid header"]\n', encoding="utf-8")
    (out_no_iter / "progress.json").write_text('{"phase":"numerical_solver"}', encoding="utf-8")

    workflow = {
        "id": "flow-states",
        "status": "waiting_for_job",
        "run_ids": [
            "r-queued", "r-starting", "r-wait", "r-fbp", "r-fwi",
            "r-no-iter", "r-no-trace", "r-bad", "r-unsubmitted",
        ],
        "plan": {
            "seeds": [0],
            "methods": [
                {"algorithm_id": "straight_cgls", "variant": "cgls", "run_controls": {"max_iterations": 12}},
            ],
        },
    }
    jobs = {
        "r-queued": {"status": "queued", "started": None, "spec": run_queued.model_dump_json(), "result": None},
        "r-starting": {"status": "running", "started": now - 2, "spec": run_starting.model_dump_json(), "result": None},
        "r-wait": {"status": "running", "started": now - 3, "spec": run_wait.model_dump_json(), "result": None},
        "r-fbp": {"status": "running", "started": now - 1, "spec": run_fbp.model_dump_json(), "result": None},
        "r-fwi": {"status": "running", "started": now - 5, "spec": run_fwi.model_dump_json(), "result": None},
        "r-no-iter": {"status": "failed", "started": now - 10, "ended": now - 8, "spec": run_no_iter.model_dump_json(), "result": None},
        "r-no-trace": {"status": "completed", "started": now - 10, "ended": now - 7, "spec": run_no_trace.model_dump_json(), "result": None},
        "r-bad": {"status": "completed", "started": now - 10, "ended": now - 9, "spec": run_bad.model_dump_json(), "result": None},
    }

    by_id = {row["run_id"]: row for row in workflow_progress(_make_flows(workflow, jobs), "flow-states")["runs"]}
    assert by_id["r-queued"]["reason_code"] == "queued"
    assert by_id["r-queued"]["phase"] == "queued"
    assert by_id["r-queued"]["phase_label"] == "排队等待"
    assert by_id["r-queued"]["alive"] is True

    assert by_id["r-starting"]["reason_code"] == "starting_solver"
    assert by_id["r-starting"]["availability"] == "waiting"

    assert by_id["r-wait"]["reason_code"] == "waiting_first_iterate"
    assert by_id["r-wait"]["availability"] == "waiting"
    assert by_id["r-wait"]["supported"] is True

    assert by_id["r-fbp"]["reason_code"] == "closed_form"
    assert by_id["r-fbp"]["is_closed_form"] is True
    assert by_id["r-fbp"]["max_iterations"] is None

    assert by_id["r-fwi"]["reason_code"] == "external_kernel_running"
    assert by_id["r-fwi"]["stage_note"] == "3 个频段 · 150–250 kHz"
    assert by_id["r-fwi"]["alive"] is True

    assert by_id["r-no-iter"]["reason_code"] == "no_iterates_recorded"
    assert by_id["r-no-iter"]["phase_label"] == "反演计算 · 失败"
    assert by_id["r-no-trace"]["reason_code"] == "no_live_trace"
    assert by_id["r-bad"]["reason_code"] == "trace_unreadable"

    assert by_id["r-unsubmitted"]["status"] == "queued"
    assert by_id["r-unsubmitted"]["algorithm_id"] == "straight_cgls"
    assert by_id["r-unsubmitted"]["max_iterations"] == 12
    assert by_id["r-unsubmitted"]["reason_code"] == "queued"

    # Zero legacy English reason leakage.
    for row in by_id.values():
        reason = row["reason"] or ""
        assert "No live numerical trace" not in reason
        assert "This backend does not publish" not in reason
        assert "Waiting for the first" not in reason
        assert "Numerical trace could not be read" not in reason


def test_workflow_progress_empty_zero_byte_trace_while_running_is_not_error(tmp_path):
    out = tmp_path / "run-zero"
    run = _make_run(out, run_id="r-zero", algorithm="straight_cgls")
    trace = out / "numeric/backend/numerical-progress.jsonl"
    trace.parent.mkdir(parents=True)
    trace.write_bytes(b"")
    workflow = {"id": "flow-z", "status": "waiting_for_job", "run_ids": ["r-zero"], "plan": {"methods": []}}
    jobs = {"r-zero": {"status": "running", "started": time.time() - 1, "spec": run.model_dump_json(), "result": None}}
    row = workflow_progress(_make_flows(workflow, jobs), "flow-z")["runs"][0]
    assert row["reason_code"] == "starting_solver"
    assert row["availability"] == "waiting"


def test_workflow_progress_planned_methods_before_compilation_and_terminal_empty():
    active_wf = {
        "id": "flow-plan",
        "status": "running",
        "run_ids": [],
        "plan": {
            "seeds": [0],
            "methods": [
                {"algorithm_id": "fbp", "variant": "parallel_2d", "run_controls": {}},
                {"algorithm_id": "fwi_wust", "variant": "wust", "parameters": {"frequency_schedule_hz": [150000, 250000]}, "run_controls": {"max_iterations": 2}},
            ],
        },
    }
    payload = workflow_progress(_make_flows(active_wf, {}), "flow-plan")
    assert len(payload["runs"]) == 2
    assert payload["runs"][0]["algorithm_id"] == "fbp"
    assert payload["runs"][0]["is_closed_form"] is True
    assert payload["runs"][0]["max_iterations"] is None
    assert payload["runs"][0]["reason_code"] == "queued"
    assert payload["runs"][1]["algorithm_id"] == "fwi_wust"
    assert payload["runs"][1]["stage_note"] == "2 个频段 · 150–250 kHz"

    failed_wf = {**active_wf, "status": "failed"}
    assert workflow_progress(_make_flows(failed_wf, {}), "flow-plan")["runs"] == []
