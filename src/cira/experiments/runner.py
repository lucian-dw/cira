"""Durable per-job parent. Survives CLI/MCP/worker shutdown and owns the deadline."""
import json
import math
import os
import signal
import subprocess
import sys
import time
import traceback
from pathlib import Path

import psutil

from ..config import Settings, write_json
from ..models import RunResult, RunSpec
from ..state import Store
from ..runtime import python_command
from .worker import child_environment


def stop_child(child):
    if os.name == 'posix' and child.poll() is None:
        try:
            os.killpg(child.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    try:
        descendants = psutil.Process(child.pid).children(recursive=True)
    except psutil.NoSuchProcess:
        descendants = []
    for process in reversed(descendants):
        try:
            process.terminate()
        except psutil.NoSuchProcess:
            pass
    child.terminate() if child.poll() is None else None
    _, alive = psutil.wait_procs(descendants, timeout=2)
    for process in alive:
        process.kill()
    try:
        child.wait(timeout=2)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait()


def attach_timings(output, result):
    path = output / "timings.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        phases = data["phases_seconds"]
        if not isinstance(phases, dict) or not phases or any(
            type(seconds) not in {int, float} or not math.isfinite(seconds) or seconds < 0
            for seconds in phases.values()
        ):
            raise ValueError("Invalid phase timing values")
    except FileNotFoundError:
        result.validation["telemetry_status"] = "missing"
    except OSError:
        result.validation["telemetry_status"] = "unreadable"
    except (ValueError, TypeError, KeyError, OverflowError):
        result.validation["telemetry_status"] = "invalid"
    else:
        result.validation.update(telemetry_status="available", phase_timings_seconds=phases)
        result.artifacts["phase_timings"] = str(path)


def main():
    settings = Settings.load(sys.argv[1])
    run = RunSpec.model_validate_json(Store(settings.workspace).job(sys.argv[2])["spec"])
    output = Path(run.output_dir)
    if len(sys.argv) > 3 and sys.argv[3] == "execute":
        try:
            from ..backends.registry import registry
            result=registry.get(run.backend).execute(settings,run)
        except Exception as exc:
            traceback.print_exc()
            result = RunResult(run_id=run.run_id, status="failed", simulated=run.backend == "fake", stop_reason="execution_error", error=f"{type(exc).__name__}: {exc}")
        if run.backend != "fake":
            attach_timings(output, result)
        write_json(output / "payload-result.json", result.model_dump(mode="json"))
        return
    cancelled = False
    def on_term(signum, frame):
        nonlocal cancelled
        cancelled = True
    signal.signal(signal.SIGTERM, on_term)
    started = time.monotonic()
    env = child_environment()
    # HOME is run-local, never the researcher's credentials directory.
    env["HOME"] = str(output / "home")
    if os.name == "nt":
        env["USERPROFILE"] = str(output / "home")
    Path(env["HOME"]).mkdir(exist_ok=True)
    temporary = settings.workspace / "tmp"
    plot_cache = settings.workspace / "cache" / "matplotlib"
    temporary.mkdir(exist_ok=True)
    plot_cache.mkdir(parents=True, exist_ok=True)
    env.update(TMPDIR=str(temporary), TMP=str(temporary), TEMP=str(temporary),
               MPLCONFIGDIR=str(plot_cache))
    threads = str(run.resources.cpu_threads if run.resources else run.inputs.get("cpu_threads", 1))
    for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS",
                 "VECLIB_MAXIMUM_THREADS", "NUMEXPR_NUM_THREADS"):
        env[name] = threads
    with (output / "execution.log").open("wb") as log:
        child = subprocess.Popen(python_command("cira.experiments.runner", settings.config_path, run.run_id, "execute"), env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=os.name == 'posix')
        peak_rss = 0
        resource_failure = None
        while child.poll() is None and not cancelled and time.monotonic() - started < run.seconds:
            cancelled = (output / 'cancel.requested').exists()
            try:
                parent = psutil.Process(child.pid)
                rss = sum(process.memory_info().rss for process in [parent, *parent.children(recursive=True)])
                peak_rss = max(peak_rss, rss)
                if run.resources and rss > run.resources.ram_mb * 1024**2:
                    resource_failure = 'ram_limit'
                    break
            except psutil.NoSuchProcess:
                pass
            time.sleep(0.05)
        # A completed payload is immutable even when a late TERM reaches its parent.
        payload_path = output / "payload-result.json"
        if payload_path.exists():
            result = RunResult.model_validate_json(payload_path.read_text(encoding="utf-8"))
            if child.poll() is None:
                try:
                    child.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    stop_child(child)
        elif cancelled or child.poll() is None:
            stop_child(child)
            result = RunResult(run_id=run.run_id, status="cancelled" if cancelled else "failed", simulated=run.backend == "fake", stop_reason="cancelled" if cancelled else resource_failure or "time_limit", error=None if cancelled else resource_failure or f"Exceeded {run.seconds}s wall-clock budget")
        else:
            result = RunResult(run_id=run.run_id, status="failed", simulated=run.backend == "fake", stop_reason="process_exit", error=f"Execution process exited {child.returncode}; see execution.log")
    result.elapsed_seconds = time.monotonic() - started
    result.validation['resource_usage'] = {'peak_process_tree_rss_mb':peak_rss/1024**2, 'sampling_seconds':0.05,
                                         'cuda_visible_devices':env.get('CUDA_VISIBLE_DEVICES')}
    result.artifacts["log"] = str(output / "execution.log")
    write_json(output / "result.json", result.model_dump(mode="json"))


if __name__ == "__main__":
    main()
