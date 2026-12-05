"""Small read-only views of durable numerical traces, including stopped runs."""

import json
import math
from pathlib import Path
import time

from ..backends.io import contained
from ..models import RunSpec, TERMINAL

MAX_TRACE_RECORDS = 500
CLOSED_FORM_ALGORITHMS = frozenset({"fbp", "fdk", "zero_filled", "wiener_hunt"})
ITERATION_PARAM_KEYS = (
    "num_iterations",
    "max_iter",
    "max_iterations",
    "steps",
    "num_steps",
    "num_inference_steps",
    "epochs",
    "iterations",
)
PHASE_META = {
    "queued": ("排队等待", 0),
    "prepare_public_input": ("准备输入", 1),
    "numerical_solver": ("反演计算", 2),
    "private_evaluation": ("独立评价", 3),
    "diagnostics_and_panels": ("诊断出图", 4),
    "finished": ("已完成", 4),
    "unknown": ("状态未知", 0),
}
STAGE_ID_LABELS = {
    "setup_background": "背景场初始化",
    "initialization": "初始模型构建",
    "nonlinear_update": "非线性外层更新",
}
USCT_DEFAULT_UNITS = {
    "straight_cgls": "cgls_step",
    "straight_sirt": "full_sweep",
    "straight_sart": "full_sweep",
    "bent_ray_gn": "Gauss-Newton outer step",
    "fwi_wust": "frequency_schedule_update",
}
WORKFLOW_DONE = frozenset({"completed", "completed_with_failures", "failed", "cancelled"})

REASONS = {
    "queued": "排队中，等待前序算法完成后启动。",
    "starting_solver": "正在初始化求解器与数据，等待首个迭代回执…",
    "waiting_first_iterate": "反演已启动，正在等待第 1 次已接受迭代的数值回执…",
    "closed_form": "单步解析重建方法，无多步迭代轨迹；完成后直接输出重建结果与评价。",
    "external_kernel_running": "求解器正在内部核函数中计算，暂不输出逐帧迭代，完成后自动汇总轨迹与结果。",
    "no_live_trace": "当前求解器未发布逐步数值轨迹，阶段进度与最终结果仍正常记录。",
    "no_iterates_recorded": "本次运行未记录到完整的迭代步。",
    "trace_unreadable": "数值轨迹记录暂不可读，请稍后重试或查看运行日志。",
}


def _finite_float(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        fv = float(value)
        return fv if math.isfinite(fv) else None
    return None


def _nonneg_int(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, float) and math.isfinite(value) and value.is_integer() and value >= 0:
        return int(value)
    return None


def _sanitize_value(value):
    if isinstance(value, bool) or value is None or isinstance(value, (str, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {str(k): _sanitize_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_sanitize_value(item) for item in value]
    return None


def _read_optional_json(path: Path, root, *, expected=dict):
    try:
        safe = contained(path, root)
        stat = safe.stat()
        data = json.loads(safe.read_text(encoding="utf-8"))
        return (data, stat.st_mtime) if isinstance(data, expected) else (None, None)
    except (OSError, ValueError):
        return None, None


def reached_evaluation(run_summary):
    """The numerical process has already returned when these phases are published."""
    if run_summary["status"] == "completed":
        return True
    if run_summary["status"] not in {"running", "failed"}:
        return False
    output = Path(run_summary["spec_path"]).parent
    progress, _ = _read_optional_json(output / "progress.json", output)
    return progress is not None and progress.get("phase") in {"private_evaluation", "diagnostics_and_panels", "finished"}


def _format_freq_note(freqs):
    if not isinstance(freqs, (list, tuple)) or not freqs:
        return None
    vals = [v for v in (_finite_float(item) for item in freqs) if v is not None and v > 0]
    if not vals:
        return None
    lo, hi = min(vals), max(vals)
    unique_count = len(set(vals))
    if hi >= 1000.0:
        span = f"{lo / 1000.0:g}–{hi / 1000.0:g} kHz" if lo != hi else f"{lo / 1000.0:g} kHz"
    else:
        span = f"{lo:g}–{hi:g} Hz" if lo != hi else f"{lo:g} Hz"
    if unique_count < len(vals):
        return f"{unique_count} 个频段（{len(vals)} 次更新）· {span}"
    return f"{len(vals)} 个频段 · {span}"


def _format_stage_id(stage_id):
    if not stage_id:
        return None
    text = str(stage_id).strip()
    if not text:
        return None
    return STAGE_ID_LABELS.get(text, text)


def _catalog_entry(run: RunSpec, algorithm_id: str, variant: str | None):
    binding = run.inputs.get("backend_binding")
    if not isinstance(binding, dict):
        return None
    snapshot = binding.get("catalog_snapshot")
    if not isinstance(snapshot, dict):
        return None
    algorithms = snapshot.get("algorithms")
    if not isinstance(algorithms, list):
        return None
    for row in algorithms:
        if not isinstance(row, dict):
            continue
        if row.get("algorithm_id") == algorithm_id and (
            variant is None or row.get("variant") == variant
        ):
            return row
    for row in algorithms:
        if isinstance(row, dict) and row.get("algorithm_id") == algorithm_id:
            return row
    return None


def _default_iteration_unit(algorithm_id: str | None, variant: str | None, is_closed_form: bool):
    if is_closed_form:
        return "closed_form_reconstruction"
    if not algorithm_id:
        return None
    if algorithm_id == "born":
        if variant and str(variant).endswith("_fixed"):
            return "Ray-Born CGLS step"
        return "Ray-Born outer step"
    return USCT_DEFAULT_UNITS.get(algorithm_id)


def _extract_max_iterations_from_mapping(mapping):
    if not isinstance(mapping, dict):
        return None
    for key in ITERATION_PARAM_KEYS:
        value = _nonneg_int(mapping.get(key))
        if value is not None:
            return value
    return None


def _resolve_max_iterations(
    *,
    is_closed_form: bool,
    header: dict | None,
    run: RunSpec,
    stopping: dict | None,
):
    if is_closed_form:
        return None
    candidates = [
        (header or {}).get("max_iterations"),
        (run.inputs.get("run_controls") or {}).get("max_iterations")
        if isinstance(run.inputs.get("run_controls"), dict)
        else None,
        ((run.native_config or {}).get("run_controls") or {}).get("max_iterations")
        if isinstance(run.native_config, dict)
        and isinstance(run.native_config.get("run_controls"), dict)
        else None,
        _extract_max_iterations_from_mapping(
            (run.native_config or {}).get("parameters")
            if isinstance(run.native_config, dict)
            else None
        ),
        _extract_max_iterations_from_mapping(run.parameters),
        (stopping or {}).get("requested_iterations"),
        ((stopping or {}).get("resolved_policy") or {}).get("max_iterations")
        if isinstance((stopping or {}).get("resolved_policy"), dict)
        else None,
    ]
    for candidate in candidates:
        value = _nonneg_int(candidate)
        if value is not None:
            return value
    return None


def _read_completed_fallback(output_dir: Path, limit: int = MAX_TRACE_RECORDS):
    """Fallback to trajectory.json, then curve.json when live jsonl has no iterates."""
    traj_data, traj_mtime = _read_optional_json(output_dir / "trajectory.json", output_dir, expected=(dict, list))
    if isinstance(traj_data, dict):
        raw_records = traj_data.get("records")
        traj_unit = traj_data.get("iteration_unit")
    elif isinstance(traj_data, list):
        raw_records = traj_data
        traj_unit = None
    else:
        raw_records = None
        traj_unit = None

    if isinstance(raw_records, list) and raw_records:
        normalized = []
        for idx, row in enumerate(raw_records):
            if not isinstance(row, dict):
                continue
            cleaned = _sanitize_value(row)
            iteration = _nonneg_int(cleaned.get("iteration"))
            if iteration is None:
                iteration = _nonneg_int(cleaned.get("iter"))
            if iteration is None:
                iteration = idx
            cleaned["iteration"] = iteration
            normalized.append(cleaned)
        if normalized:
            return (
                normalized[-limit:],
                len(normalized) > limit,
                traj_unit if isinstance(traj_unit, str) else None,
                traj_mtime,
            )

    curve_data, curve_mtime = _read_optional_json(output_dir / "curve.json", output_dir)
    if isinstance(curve_data, dict) and isinstance(curve_data.get("residual"), list):
        residuals = curve_data["residual"]
        constructed = []
        for idx, value in enumerate(residuals):
            num = _finite_float(value)
            if num is not None:
                constructed.append({"iteration": idx + 1, "residual_norm": num})
        if constructed:
            return constructed[-limit:], len(constructed) > limit, None, curve_mtime

    return [], False, None, None


def _resolve_phase(status: str, progress_data: dict | None, has_header_or_records: bool):
    progress_phase = (
        str(progress_data.get("phase"))
        if isinstance(progress_data, dict) and progress_data.get("phase")
        else None
    )
    if status in {"failed", "cancelled"}:
        outcome = "失败" if status == "failed" else "已取消"
        if progress_phase in PHASE_META and progress_phase not in {"finished", "unknown"}:
            label, index = PHASE_META[progress_phase]
            return progress_phase, f"{label} · {outcome}", index, 4
        return status, outcome, 0, 4
    if status == "completed":
        phase = "finished"
    elif status == "queued":
        phase = "queued"
    elif status == "unknown":
        phase = "unknown"
    elif progress_phase in PHASE_META:
        phase = progress_phase
    elif has_header_or_records:
        phase = "numerical_solver"
    else:
        phase = "prepare_public_input"
    label, index = PHASE_META.get(phase, ("状态未知", 0))
    return phase, label, index, 4


def _build_planned_queued_row(run_id: str, method: dict):
    algorithm_id = method.get("algorithm_id")
    variant = method.get("variant")
    iteration_unit = (method.get("native_description") or {}).get("iteration_unit")
    is_closed_form = iteration_unit == "closed_form_reconstruction" or algorithm_id in CLOSED_FORM_ALGORITHMS
    run_controls = method.get("run_controls") if isinstance(method.get("run_controls"), dict) else {}
    params = method.get("parameters") if isinstance(method.get("parameters"), dict) else {}
    max_iterations = None
    if not is_closed_form:
        max_iterations = _nonneg_int(run_controls.get("max_iterations"))
        if max_iterations is None:
            max_iterations = _extract_max_iterations_from_mapping(params)
    stage_note = None
    if algorithm_id == "fwi_wust":
        stage_note = _format_freq_note(params.get("frequency_schedule_hz"))
    return {
        "run_id": run_id,
        "status": "queued",
        "algorithm_id": algorithm_id,
        "variant": variant,
        "iteration_unit": iteration_unit or _default_iteration_unit(algorithm_id, variant, is_closed_form),
        "supported": False,
        "availability": "waiting",
        "source": "native accepted iterates",
        "simulated": False,
        "records": [],
        "truncated": False,
        "residual_scope": None,
        "relative_residual_units": None,
        "reason": REASONS["queued"],
        "phase": "queued",
        "phase_label": PHASE_META["queued"][0],
        "phase_index": 0,
        "phase_total": 4,
        "current_iteration": None,
        "max_iterations": max_iterations,
        "is_closed_form": is_closed_form,
        "started_at": None,
        "updated_at": None,
        "elapsed_s": None,
        "alive": True,
        "reason_code": "queued",
        "stage_note": stage_note,
    }


def read_trace(path, *, root, limit=MAX_TRACE_RECORDS):
    path = contained(path, root)
    with path.open("rb") as stream:
        header = json.loads(stream.readline(8192))
        if not isinstance(header, dict):
            raise ValueError("Invalid trace header")
        start = stream.tell()
        stream.seek(0, 2)
        end = stream.tell()
        offset = max(start, end - 262144)
        stream.seek(offset)
        if offset > start:
            stream.readline()  # Ignore a row whose start preceded the window.
        lines = stream.read(max(0, end - stream.tell())).splitlines(keepends=True)
    records = []
    for line in lines:
        if not line.endswith(b"\n"):
            break  # A writer may still be publishing the final row.
        records.append(json.loads(line))
    return header, records[-limit:], offset > start or len(records) > limit


def workflow_progress(flows, workflow_id):
    workflow = flows.read(workflow_id)
    plan = workflow.get("plan") if isinstance(workflow.get("plan"), dict) else {}
    planned_methods = plan.get("methods") if isinstance(plan.get("methods"), list) else []
    planned_seeds = plan.get("seeds") if isinstance(plan.get("seeds"), list) and plan.get("seeds") else [0]
    workflow_terminal = workflow.get("status") in WORKFLOW_DONE
    run_ids = workflow.get("run_ids") or []
    rows = []

    for idx, run_id in enumerate(run_ids):
        try:
            job = flows.service.store.job(run_id)
        except KeyError:
            if not workflow_terminal and planned_methods:
                method = planned_methods[(idx // len(planned_seeds)) % len(planned_methods)]
                if isinstance(method, dict):
                    rows.append(_build_planned_queued_row(run_id, method))
            continue  # Compilation has not submitted this run yet.

        run = RunSpec.model_validate_json(job["spec"])
        status = job["status"]
        is_terminal = status in TERMINAL
        alive = status not in TERMINAL and status != "unknown"
        algorithm_id = run.algorithm_id or run.algorithm
        variant = run.physics_variant
        output_dir = Path(run.output_dir)

        progress_data, progress_mtime = _read_optional_json(output_dir / "progress.json", output_dir)
        timings_data, _ = _read_optional_json(output_dir / "timings.json", output_dir)
        result_data, _ = _read_optional_json(output_dir / "result.json", output_dir)
        if result_data is None and job.get("result"):
            try:
                parsed = json.loads(job["result"])
                if isinstance(parsed, dict):
                    result_data = parsed
            except (TypeError, ValueError):
                result_data = None

        native_result_data = None
        if result_data is None:
            native_result_data, _ = _read_optional_json(
                output_dir / "numeric/backend/result.json", output_dir
            )

        validation = result_data.get("validation") if isinstance(result_data, dict) else None
        stopping = validation.get("numerical_stopping") if isinstance(validation, dict) else None
        if not isinstance(stopping, dict):
            stopping = {}

        trace_path = output_dir / "numeric/backend/numerical-progress.jsonl"
        header = None
        records = []
        truncated = False
        trace_error = None
        trace_mtime = None
        try:
            header, raw_records, truncated = read_trace(trace_path, root=run.output_dir)
            records = [_sanitize_value(r) for r in raw_records if isinstance(r, dict)]
            try:
                trace_mtime = trace_path.stat().st_mtime
            except OSError:
                trace_mtime = None
        except FileNotFoundError:
            pass
        except (ValueError, OSError) as error:
            # A writer may have just created a 0-byte file before flushing the header.
            empty_live = False
            if not is_terminal:
                try:
                    safe = contained(trace_path, run.output_dir)
                    empty_live = safe.is_file() and safe.stat().st_size == 0
                except (ValueError, OSError):
                    empty_live = False
            if not empty_live:
                trace_error = error

        fallback_used = False
        fallback_unit = None
        if not records:
            fb_records, fb_truncated, fb_unit, fb_mtime = _read_completed_fallback(output_dir)
            if fb_records:
                records = fb_records
                truncated = fb_truncated
                fallback_unit = fb_unit
                fallback_used = True
                if fb_mtime is not None:
                    trace_mtime = max(trace_mtime or 0.0, fb_mtime)

        catalog_row = _catalog_entry(run, algorithm_id, variant)
        iteration_unit = (
            ((header or {}).get("iteration_unit") if run.backend in {"usct", "fttt", "eit"} else None)
            or run.inputs.get("iteration_unit")
            or (catalog_row or {}).get("iteration_unit")
            or (header or {}).get("iteration_unit")
            or fallback_unit
            or stopping.get("iteration_unit")
        )
        is_closed_form = (
            bool((header or {}).get("is_closed_form"))
            or algorithm_id in CLOSED_FORM_ALGORITHMS
            or iteration_unit == "closed_form_reconstruction"
        )
        if not iteration_unit:
            iteration_unit = _default_iteration_unit(algorithm_id, variant, is_closed_form)

        max_iterations = _resolve_max_iterations(
            is_closed_form=is_closed_form,
            header=header,
            run=run,
            stopping=stopping,
        )

        current_iteration = None
        if records:
            last_iter = _nonneg_int(records[-1].get("iteration"))
            if last_iter is None:
                last_iter = _nonneg_int(records[-1].get("iter"))
            current_iteration = last_iter
        elif not is_closed_form:
            for candidate in (
                stopping.get("actual_iterations"),
                stopping.get("completed_iterations"),
                stopping.get("selected_iteration"),
                native_result_data.get("iterations") if isinstance(native_result_data, dict) else None,
            ):
                value = _nonneg_int(candidate)
                if value is not None:
                    current_iteration = value
                    break

        phase, phase_label, phase_index, phase_total = _resolve_phase(
            status, progress_data, bool(header is not None or records)
        )

        if status == "queued":
            started_at = None
        else:
            started_at = next(
                (
                    ts
                    for ts in (
                        _finite_float(job.get("started")),
                        _finite_float((progress_data or {}).get("started_at")),
                        _finite_float((header or {}).get("started_at")),
                        _finite_float(job.get("process_started")),
                    )
                    if ts is not None
                ),
                None,
            )

        updated_candidates = [
            ts
            for ts in (
                trace_mtime,
                _finite_float((progress_data or {}).get("updated_at")),
                progress_mtime,
                _finite_float(records[-1].get("timestamp")) if records else None,
                _finite_float(job.get("ended")),
            )
            if ts is not None
        ]
        updated_at = max(updated_candidates) if updated_candidates else started_at

        elapsed_s = None
        if status == "queued":
            elapsed_s = None
        elif is_terminal:
            for candidate in (
                _finite_float((result_data or {}).get("elapsed_seconds")),
                _finite_float((timings_data or {}).get("total_seconds")),
            ):
                if candidate is not None and candidate >= 0:
                    elapsed_s = candidate
                    break
            if elapsed_s is None and started_at is not None:
                ended_ts = _finite_float(job.get("ended"))
                if ended_ts is not None:
                    elapsed_s = max(0.0, ended_ts - started_at)
                elif updated_at is not None:
                    elapsed_s = max(0.0, updated_at - started_at)
        elif started_at is not None:
            elapsed_s = max(0.0, time.time() - started_at)

        stage_note = None
        if records:
            stage_note = _format_stage_id(records[-1].get("stage_id"))
        if not stage_note and isinstance(header, dict) and header.get("stage_note"):
            stage_note = str(header["stage_note"])
        if not stage_note and algorithm_id == "fwi_wust":
            params_src = (
                (run.native_config or {}).get("parameters")
                if isinstance(run.native_config, dict)
                else None
            )
            freqs = (
                params_src.get("frequency_schedule_hz")
                if isinstance(params_src, dict)
                else None
            ) or (run.parameters.get("frequency_schedule_hz") if isinstance(run.parameters, dict) else None)
            stage_note = _format_freq_note(freqs)

        source = "native accepted iterates"
        if records:
            supported = True
            availability = "available"
            if fallback_used or (header or {}).get("source") == "completed trajectory":
                source = "completed trajectory"
                reason_code = "completed_trajectory"
            else:
                reason_code = "live_trace"
            reason = None
        elif trace_error is not None:
            supported = False
            availability = "unavailable"
            reason_code = "trace_unreadable"
            reason = REASONS["trace_unreadable"]
        elif status == "queued":
            supported = False
            availability = "waiting"
            reason_code = "queued"
            reason = REASONS["queued"]
        elif is_closed_form:
            supported = False
            availability = "unavailable"
            reason_code = "closed_form"
            reason = REASONS["closed_form"]
        elif header is not None:
            supported = bool(header.get("supported"))
            if not supported:
                availability = "unavailable"
                if not is_terminal:
                    reason_code = "external_kernel_running"
                    reason = REASONS["external_kernel_running"]
                else:
                    reason_code = "no_live_trace"
                    reason = REASONS["no_live_trace"]
            elif is_terminal:
                availability = "unavailable"
                reason_code = "no_iterates_recorded"
                reason = REASONS["no_iterates_recorded"]
            else:
                availability = "waiting"
                reason_code = "waiting_first_iterate"
                reason = REASONS["waiting_first_iterate"]
        else:
            supported = False
            if not is_terminal:
                if algorithm_id == "fwi_wust" and phase == "numerical_solver":
                    availability = "unavailable"
                    reason_code = "external_kernel_running"
                    reason = REASONS["external_kernel_running"]
                else:
                    availability = "waiting"
                    reason_code = "starting_solver"
                    reason = REASONS["starting_solver"]
            else:
                availability = "unavailable"
                reason_code = "no_live_trace"
                reason = REASONS["no_live_trace"]

        rows.append(
            {
                "run_id": run_id,
                "status": status,
                "algorithm_id": algorithm_id,
                "variant": variant,
                "iteration_unit": iteration_unit,
                "supported": supported,
                "availability": availability,
                "source": source,
                "simulated": run.backend == "fake",
                "records": records,
                "truncated": truncated,
                "residual_scope": header.get("residual_scope") if isinstance(header, dict) else None,
                "relative_residual_units": header.get("relative_residual_units") if isinstance(header, dict) else None,
                "reason": reason,
                "phase": phase,
                "phase_label": phase_label,
                "phase_index": phase_index,
                "phase_total": phase_total,
                "current_iteration": current_iteration,
                "max_iterations": max_iterations,
                "is_closed_form": is_closed_form,
                "started_at": started_at,
                "updated_at": updated_at,
                "elapsed_s": elapsed_s,
                "alive": alive,
                "reason_code": reason_code,
                "stage_note": stage_note,
            }
        )

    if not rows and not workflow_terminal and planned_methods:
        index = 0
        for method in planned_methods:
            if not isinstance(method, dict):
                continue
            for _seed in planned_seeds:
                index += 1
                rows.append(_build_planned_queued_row(f"{workflow_id}-planned-{index}", method))

    return {"workflow_id": workflow_id, "runs": rows}
