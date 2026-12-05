from ..filelock import lock_file
import os
from contextlib import nullcontext
import platform
import subprocess
import sys
import time
from pathlib import Path

import psutil

from ..config import Settings, write_json
from ..models import RunProposal, RunResult, RunSpec, StudySpec, StudyState
from ..monitor import Monitor
from ..runtime import python_command, detached_process, CODE_IDENTITY
from .service import ExperimentService


def compat_pythonpath_entries() -> list[str]:
    """Return fallback PYTHONPATH entries required on Windows (e.g. POSIX `resource` shim)."""
    if os.name != "nt":
        return []
    compat_dir = Path(__file__).resolve().parents[1] / "resources" / "win_compat"
    return [str(compat_dir)] if compat_dir.is_dir() else []


def append_compat_pythonpath(existing: str = "") -> str:
    """Append Windows compatibility shims at the end of PYTHONPATH without duplicating entries."""
    entries = [entry for entry in existing.split(os.pathsep) if entry]
    compat_entries = compat_pythonpath_entries()
    if not compat_entries:
        return os.pathsep.join(entries)
    compat_keys = {os.path.normcase(os.path.normpath(entry)) for entry in compat_entries}
    deduped: list[str] = []
    seen: set[str] = set()
    for entry in entries:
        key = os.path.normcase(os.path.normpath(entry))
        if key in compat_keys or key in seen:
            continue
        seen.add(key)
        deduped.append(entry)
    for entry in compat_entries:
        key = os.path.normcase(os.path.normpath(entry))
        if key not in seen:
            seen.add(key)
            deduped.append(entry)
    return os.pathsep.join(deduped)


def child_environment() -> dict[str, str]:
    # An allowlist, so API keys and unrelated control credentials never reach solvers.
    names = ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LANG", "LC_ALL", "LD_LIBRARY_PATH", "CUDA_VISIBLE_DEVICES",
             "PYTHONPATH", "PYTHONDONTWRITEBYTECODE", "CUDA_HOME", "CUDA_PATH",
             "CC", "CXX", "CUDACXX", "TORCH_CUDA_ARCH_LIST", "MAX_JOBS")
    env = {key: os.environ[key] for key in names if key in os.environ} | {
        "PYTHONUNBUFFERED": "1",
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
    }
    pythonpath = append_compat_pythonpath(env.get("PYTHONPATH", ""))
    if pythonpath:
        env["PYTHONPATH"] = pythonpath
    return env


def matching_process(job: dict):
    if not job["pid"] or not job["process_started"]:
        return None
    if job.get("process_host") and job["process_host"] != platform.node():
        return None
    try:
        process = psutil.Process(job["pid"])
        if abs(process.create_time() - job["process_started"]) < 0.01 and process.status() != psutil.STATUS_ZOMBIE:
            return process
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        pass
    return None


class Worker:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.service = ExperimentService(settings)
        self.store = self.service.store
        self.children: dict[int, subprocess.Popen] = {}
        self.monitor = Monitor(settings, self.store)
        from .resources import Resources
        self.resources = Resources(self.store, settings)
        from ..knowledge.outbox import MemoryPump
        self.memory = MemoryPump(self.service)

    def reconcile(self):
        for pid, child in list(self.children.items()):
            if child.poll() is not None:
                self.children.pop(pid)
        for job in self.store.jobs():
            if job["status"] not in {"running", "cancelling", "unknown"}:
                continue
            process = matching_process(job)
            run = RunSpec.model_validate_json(job["spec"])
            result_path = Path(run.output_dir) / "result.json"
            if result_path.exists():
                try:
                    result = RunResult.model_validate_json(result_path.read_text(encoding="utf-8"))
                    self.store.finish_job(job["job_id"], result)
                    write_json(Path(run.output_dir)/'supervisor-receipt.json',{'run_id':run.run_id,'phase':'receipt_adopted','receipt':str(result_path),'process_alive':process is not None,'at':time.time()})
                except (ValueError, OSError):
                    with self.store.connect() as db:
                        db.execute("UPDATE jobs SET status='unknown' WHERE job_id=? AND status NOT IN ('completed','failed','cancelled')", (job["job_id"],))
                continue
            if process is not None:
                if job["status"] == "cancelling":
                    # Windows terminate() cannot invoke the runner's SIGTERM
                    # handler. A durable request lets its parent collect a receipt.
                    (Path(run.output_dir) / 'cancel.requested').touch(exist_ok=True)
                continue
            else:
                # A lost process without a final receipt needs human inspection; never rerun silently.
                with self.store.connect() as db:
                    db.execute(
                        "UPDATE jobs SET status='unknown' WHERE job_id=?",
                        (job["job_id"],),
                    )

    def tick(self) -> int:
        from ..domain_flows.service import DomainFlows, hydrate_cases
        from ..libraries import binding_settings, Libraries

        installing = Libraries(self.settings).reconcile()
        hydrate_cases(binding_settings(self.settings))
        domain = DomainFlows(self.service)
        domain.tick()
        self.reconcile()
        self.resources.reconcile()
        jobs = self.store.jobs()
        active = sum(j["status"] in {"running", "cancelling", "unknown"} for j in jobs)
        flow_by_study = {
            sid: flow
            for flow in domain.records.list("workflow")
            for sid in flow["study_ids"]
        }
        flow_active = {}
        for job in jobs:
            owner = flow_by_study.get(job["study_id"])
            if owner and job["status"] in {"running", "cancelling", "unknown"}:
                flow_active[owner["id"]] = flow_active.get(owner["id"], 0) + 1
        for job in jobs:
            if job["status"] != "queued" or active >= self.settings.max_concurrent:
                continue
            run = RunSpec.model_validate_json(job["spec"])
            owner = flow_by_study.get(run.study_id)
            if (
                owner
                and flow_active.get(owner["id"], 0) >= owner["plan"]["concurrency"]
            ):
                continue
            state = self.store.state(run.study_id)
            if state.paused or state.plan_stale:
                continue
            try:
                study = self.store.spec(run.study_id)
                # Recheck revoked permissions immediately before launching a queued snapshot.
                proposal=RunProposal.model_validate(run.request_identity) if run.request_identity else RunProposal(
                    run_id=run.run_id, parameters={k:v for k,v in run.parameters.items() if k in study.policy.parameters},
                    seconds=run.seconds, seed=run.seed, candidate_revision=run.candidate_code_revision)
                from ..libraries import verify_binding_source
                verify_binding_source(run.inputs.get("backend_binding") or {})
                if run.candidate_code_revision and ':' in run.candidate_code_revision:
                    from .candidates import Candidates
                    Candidates(self.service).resolve(run.candidate_code_revision, run.study_id)
                current = self.service.resolve(study, proposal, run.purpose,
                                               binding=run.inputs.get("backend_binding"))
                if run.backend == 'ct':
                    from ..provenance import selected_input_identities
                    current.inputs['input_identities'] = selected_input_identities(current)
                    original = run.model_copy(update={'inputs': {
                        **run.inputs, 'input_identities': selected_input_identities(run),
                    }})
                else:
                    original = run
                mutable_receipts = {'request_identity', 'design', 'manifest_id'}
                if current.model_dump(exclude=mutable_receipts) != original.model_dump(exclude=mutable_receipts):
                    raise ValueError("Current permissions, inputs or backend configuration no longer admit this snapshot")
            except (ValueError, RuntimeError, OSError, KeyError) as exc:
                result = RunResult(run_id=run.run_id, status="failed", simulated=run.backend == "fake", stop_reason="admission_revoked", error=str(exc))
                self.store.finish_job(job["job_id"], result)
                continue
            # Final handoff is short: slow native validation happened above.
            # Control takes the same process-shared lock and therefore observes
            # the recorded child identity before signalling cancellation.
            with domain._control_lock(owner["id"]) if owner else nullcontext():
                if owner:
                    live_owner = domain.read(owner["id"])
                    if live_owner["paused"] or live_owner["status"] in {
                        "cancelling", "cancelled", "failed", "completed", "completed_with_failures"
                    }:
                        continue
                output = Path(run.output_dir)
                with self.store.connect() as db:
                    db.execute("BEGIN IMMEDIATE")
                    current = db.execute("SELECT status FROM jobs WHERE job_id=?", (job["job_id"],)).fetchone()[0]
                    study_row = db.execute("SELECT state,spec FROM studies WHERE study_id=?", (run.study_id,)).fetchone()
                    state = StudyState.model_validate_json(study_row["state"])
                    if current != "queued" or state.paused or state.plan_stale:
                        continue
                    if StudySpec.model_validate_json(study_row["spec"]) != study:
                        continue  # Policy changed since validation; re-admit on the next tick.
                    from ..policy import admit, budget_after_admission
                    try:
                        totals = budget_after_admission(self.store, run, db=db)
                        admit(self.store, study, run, db=db, totals=totals)
                        if totals["max_runs"] > study.policy.max_runs or totals["total_seconds"] > study.policy.total_seconds:
                            raise ValueError("Current study budget no longer admits queued run")
                    except (ValueError, KeyError) as exc:
                        result = RunResult(run_id=run.run_id, status="failed",
                            simulated=run.backend == "fake", stop_reason="admission_revoked", error=str(exc))
                        self.store.finish_in_transaction(db, job, result)
                        continue
                    devices = self.resources.acquire(db, run)
                    if devices is None:
                        continue
                    # Committing resources and running status authorizes this launch.
                    # A crash after this point requires receipt reconciliation.
                    db.execute("UPDATE jobs SET status='running', started=? WHERE job_id=?", (time.time(), job["job_id"]))
                try:
                    with (output / "worker.log").open("ab") as log:
                        env = child_environment()
                        run_home = output / "home"
                        run_home.mkdir(exist_ok=True)
                        env["HOME"] = str(run_home)
                        if os.name == "nt":
                            env["USERPROFILE"] = str(run_home)
                        if devices:
                            env['CUDA_VISIBLE_DEVICES'] = ','.join(devices)
                        child = subprocess.Popen(python_command("cira.experiments.runner", self.settings.config_path, run.run_id),
                                                 stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                                 env=env, **detached_process())
                    self.children[child.pid] = child
                    with self.store.connect() as db:
                        db.execute("UPDATE jobs SET pid=?, process_started=?, process_host=? WHERE job_id=?", (child.pid, psutil.Process(child.pid).create_time(), platform.node(), job["job_id"]))
                except (OSError, psutil.NoSuchProcess):
                    # The launch may have happened. Never assume safe replay from this window.
                    with self.store.connect() as db:
                        db.execute("UPDATE jobs SET status='unknown' WHERE job_id=?", (job["job_id"],))
            active += 1
            if owner:
                flow_active[owner["id"]] = flow_active.get(owner["id"], 0) + 1
        self.monitor.tick()
        self.memory.tick()
        return installing + sum(j["status"] in {"queued", "running", "cancelling", "unknown"} for j in self.store.jobs()) + sum(
            r['status'] not in {'completed','completed_with_failures','failed','cancelled'} and not r['paused'] for r in domain.records.list('workflow'))

    def run(self, *, until_idle=False):
        # Exactly one local supervisor; it may manage a configured number of processes.
        with (self.settings.workspace / "worker.lock").open("w") as lock:
            lock_file(lock, blocking=False)
            write_json(self.settings.workspace / "worker.json", {"pid": os.getpid(), "process_started": psutil.Process().create_time(), "process_host": platform.node(), 'protocol':'scientific-workflow-v1', 'code_identity':CODE_IDENTITY})
            while True:
                active = self.tick()
                if until_idle and not active:
                    self.memory.close()
                    return
                time.sleep(0.15)
