"""Persistent deterministic watches. Ordinary checks never call a model.

The worker's flock is the single supervisor lock. Events survive a crash between
session append and acknowledgement because the session append uses event_id.
"""
import json
import math
import os
import time
from pathlib import Path

from .config import Settings, write_json
from .models import RunResult, RunSpec, TERMINAL
from .state import Store


class Monitor:
    def __init__(self, settings: Settings, store: Store | None = None):
        self.settings = settings
        self.store = store or Store(settings.workspace)
        self._heartbeat_at = 0.0

    @staticmethod
    def _read_increment(output, cursor):
        cursor = dict(cursor or {})
        path = output / "execution.log"
        if path.is_file() and path.resolve().is_relative_to(output.resolve()):
            size = path.stat().st_size
            offset = int(cursor.get("log_offset", 0))
            if offset > size:
                offset = 0
            with path.open("rb") as handle:
                handle.seek(offset)
                fragment = handle.read(16384)
                cursor["log_offset"] = handle.tell()
            cursor["log_bytes"] = size
            if fragment:
                cursor["last_log_excerpt"] = fragment.decode("utf-8", errors="replace")[-2000:]
            cursor['log_eof']=cursor['log_offset']>=size
        progress = None
        path = output / "progress.json"
        if path.is_file() and path.resolve().is_relative_to(output.resolve()) and path.stat().st_size <= 32768:
            try:
                with path.open("rb") as handle:
                    progress = json.loads(handle.read(32768))
                if not isinstance(progress, dict):
                    progress = None
            except (ValueError, OSError):
                pass  # An incomplete telemetry write is not evidence of solver failure.
        return progress, cursor

    @staticmethod
    def _number(value):
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)

    def _event(self, db, watch, kind, payload, now, *, severity="info", suffix="v1"):
        event_id = f"{watch['run_id']}:{kind}:{suffix}"
        analysis = "blocked" if kind == "anomaly" else "not_required"
        reason = "No automatic model analysis is configured; deterministic monitoring continues." if analysis == "blocked" else None
        continuation = "pending" if kind == "terminal" else "not_required"
        db.execute("INSERT OR IGNORE INTO watch_events(event_id,watch_id,run_id,study_id,session_id,kind,severity,payload,created,analysis_status,analysis_reason,continuation_status,turn_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (event_id, watch["watch_id"], watch["run_id"], watch["study_id"], watch["session_id"], kind, severity, json.dumps(payload, allow_nan=False), now, analysis, reason, continuation, watch["turn_id"]))
        return event_id

    def check(self, run_id, *, now=None):
        now = time.time() if now is None else now
        watch, job = self.store.watch(run_id), self.store.job(run_id)
        run = RunSpec.model_validate_json(job["spec"])
        if watch["status"] == "historical" or watch["final_handoff"] == "handled":
            return watch
        base = self.settings.watch_interval_seconds
        maximum = max(base, self.settings.watch_max_interval_seconds)
        if job["status"] in TERMINAL:
            result = RunResult.model_validate_json(job["result"]) if job["result"] else None
            receipt = {"kind": "experiment_handoff", "run_id": run_id, "study_id": run.study_id,
                       "execution_status": job["status"], "evaluation_status": result.evaluation_status if result else "not_evaluated",
                       "stop_reason": result.stop_reason if result else "missing_receipt", "elapsed_seconds": result.elapsed_seconds if result else None,
                       "metrics": result.metrics if result else {}, "artifacts": result.artifacts if result else {},
                       "error": result.error if result else "Terminal job has no result receipt", "simulated": run.backend == "fake",
                       "anomaly": watch["anomaly"] or None, "purpose": run.purpose,
                       "decision_needed": "Final test is held out; its results must not drive further search." if run.purpose == "test" else "Review evaluation and current approved plan before any next experiment.",
                       "ordinary_poll_messages": 0, "model_analysis": "not_requested"}
            with self.store.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                self._event(db, watch, "terminal", receipt, now, severity="error" if job["status"] == "failed" else "info")
                db.execute("UPDATE watches SET status='terminal',phase=?,last_checked_at=?,next_check_at=?,receipt=?,reason='terminal_receipt',check_count=check_count+1 WHERE watch_id=?",
                           (job["status"], now, now, json.dumps(receipt), watch["watch_id"]))
            return self.store.watch(run_id)
        progress, cursor = self._read_increment(Path(run.output_dir), watch["cursor"])
        phase = str((progress or {}).get("phase", job["status"]))[:100]
        phase_changed = phase != watch["phase"]
        seq = (progress or {}).get("seq")
        new = isinstance(seq, int) and not isinstance(seq, bool) and (watch["last_progress_seq"] is None or seq > watch["last_progress_seq"])
        previous = watch["progress"] or {}
        current, total = (progress or {}).get("current"), (progress or {}).get("total")
        measurable = self._number(current) and self._number(total) and total > 0 and 0 <= current <= total
        advanced = new and measurable and (not self._number(previous.get("current")) or current > previous["current"])
        healthy = advanced and not phase_changed
        anomaly = {}
        if job["status"] == "unknown":
            anomaly = {"kind": "process_unknown", "severity": "error", "message": "No matching process or final receipt; inspect before any recovery. The experiment will not be replayed."}
        elif isinstance((progress or {}).get("anomaly"), dict):
            raw = progress["anomaly"]
            anomaly = {"kind": str(raw.get("kind", "backend_anomaly"))[:100], "severity": str(raw.get("severity", "warning"))[:30], "message": str(raw.get("message", ""))[:1200]}
        elif watch["last_progress_at"] and not advanced and not (progress or {}).get("silence_expected") and now-watch["last_progress_at"] > max(4*base, 2*watch["interval_seconds"]):
            anomaly = {"kind": "progress_uncertain", "severity": "warning", "message": "No new measurable progress; this is not proof of numerical failure."}
        recovering = bool(watch["anomaly"]) and not anomaly and (advanced or phase_changed)
        if watch["anomaly"] and not anomaly and not recovering:
            anomaly = watch["anomaly"]  # Silence cannot resolve an outstanding episode.
        interval, count, reason = watch["interval_seconds"], watch["healthy_count"], "waiting_for_new_progress"
        eta = {"status": "unknown", "basis": "No measured throughput", "range_seconds": None, "confidence": "unknown"}
        if healthy and self._number(previous.get("current")) and watch["last_progress_at"] and now > watch["last_progress_at"]:
            remaining = (total-current)*(now-watch["last_progress_at"])/(current-previous["current"])
            eta = {"status": "estimated", "basis": "Two new structured progress samples in the same phase", "range_seconds": [round(remaining*.7, 2), round(remaining*1.5, 2)], "completion_range": [now+remaining*.7, now+remaining*1.5], "confidence": "observed_throughput"}
        if phase_changed or anomaly or recovering:
            interval, count = base, 0
            reason = "anomaly" if anomaly else "progress_recovered" if recovering else "phase_changed"
        elif healthy:
            count += 1
            reason = "new_measurable_progress"
            if count >= 2:
                interval, count, reason = min(maximum, interval*2), 0, "two_healthy_observations_backoff"
        else:
            count, interval, reason = 0, base, "progress_unknown" if not measurable else "no_new_progress"
        if eta["status"] == "estimated" and eta["range_seconds"][1] < interval:
            interval = max(base, min(interval, eta["range_seconds"][1]/2))
            reason = "approaching_estimated_completion"
        episode = watch["episode"]
        changed_anomaly = anomaly and (phase_changed or not watch["anomaly"] or anomaly["kind"] != watch["anomaly"].get("kind") or anomaly["severity"] != watch["anomaly"].get("severity"))
        stored_progress = {"status": "measured" if measurable else "progress_unknown", "phase": phase}
        if new:
            stored_progress.update({key: progress[key] for key in ("seq", "unit", "silence_expected") if key in progress})
            if measurable:
                stored_progress.update(current=current, total=total)
        elif progress:
            stored_progress = previous or stored_progress
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if changed_anomaly:
                episode += 1
                self._event(db, watch, "anomaly", {"run_id": run_id, "phase": phase, "anomaly": anomaly, "artifact": "log", "decision_needed": "Inspect evidence; no automatic cancellation or rerun."}, now, severity=anomaly["severity"], suffix=str(episode))
            if recovering:
                self._event(db, watch, "recovery", {"run_id": run_id, "phase": phase, "resolved_episode": watch["episode"], "evidence": "New measurable progress or phase transition"}, now, suffix=str(watch["episode"]))
            db.execute("""UPDATE watches SET status=?,last_checked_at=?,next_check_at=?,interval_seconds=?,healthy_count=?,
                       last_progress_seq=?,last_progress_at=?,phase=?,progress=?,eta=?,cursor=?,anomaly=?,episode=?,reason=?,check_count=check_count+1 WHERE watch_id=?""",
                       ("unknown" if job["status"] == "unknown" else "active", now, now+interval, interval, count,
                        seq if new else watch["last_progress_seq"], now if advanced else None if phase_changed else watch["last_progress_at"], phase,
                        json.dumps(stored_progress), json.dumps(eta), json.dumps(cursor), json.dumps(anomaly), episode, reason, watch["watch_id"]))
        return self.store.watch(run_id)

    def dispatch(self):
        # SessionStore owns its tables; monitor never mutates them directly.
        from .agent.session import SessionStore
        sessions = SessionStore(self.settings.workspace)
        with self.store.connect() as db:
            events = [dict(row) for row in db.execute("SELECT * FROM watch_events WHERE status IN ('pending','processing') ORDER BY created LIMIT 100")]
        for event in events:
            try:
                with sessions.turn_gate(event["session_id"]):
                    with self.store.connect() as db:
                        db.execute("UPDATE watch_events SET status='processing' WHERE event_id=? AND status='pending'", (event["event_id"],))
                    sessions.append_external(event["session_id"], event["study_id"], event["event_id"], json.loads(event["payload"]))
                    with self.store.connect() as db:
                        db.execute("BEGIN IMMEDIATE")
                        db.execute("UPDATE watch_events SET status='handled',handled_at=? WHERE event_id=?", (time.time(), event["event_id"]))
                        if event["kind"] == "terminal":
                            db.execute("UPDATE watches SET final_handoff='handled' WHERE watch_id=?", (event["watch_id"],))
            except RuntimeError as exc:
                if "active" not in str(exc).lower() and "busy" not in str(exc).lower():
                    raise

    def continue_goals(self):
        from .agent.session import SessionStore
        from .experiments.service import ExperimentService
        from .domain_flows.research import ResearchController
        sessions = SessionStore(self.settings.workspace)
        with self.store.connect() as db:
            events = [dict(row) for row in db.execute("SELECT * FROM watch_events WHERE status='handled' AND continuation_status='pending' ORDER BY created LIMIT 20")]
        for event in events:
            state = self.store.state(event["study_id"])
            if state.workflow_id:
                with self.store.connect() as db:
                    db.execute("UPDATE watch_events SET continuation_status='handled',analysis_reason='Owned by confirmed scientific workflow' WHERE event_id=?", (event["event_id"],))
                continue
            spec = self.store.spec(event['study_id'])
            if spec.research_mode == 'adaptive' and event['kind'] == 'terminal':
                from .knowledge.cards import retain_run
                service = ExperimentService(self.settings)
                retain_run(service, event['run_id'])
                if not state.paused and not state.plan_stale and state.goal_authorized and json.loads(event['payload']).get('purpose') != 'test':
                    ResearchController(service).on_result(event['study_id'], event['run_id'])
                    with self.store.connect() as db:
                        db.execute("UPDATE watch_events SET continuation_status='handled',analysis_status='scheduled',analysis_reason='Durable adaptive analysis requested' WHERE event_id=?", (event['event_id'],))
                continue
            if state.paused or state.plan_stale:
                continue
            # A receipt grants no execution permission; held-out results never restart search.
            held_out = json.loads(event["payload"]).get("purpose") == "test"
            if not state.goal_authorized or held_out or state.stage in {"INTAKE", "REPORT"}:
                with self.store.connect() as db:
                    db.execute("UPDATE watch_events SET continuation_status='not_authorized' WHERE event_id=?", (event["event_id"],))
                continue
            try:
                with sessions.turn_gate(event["session_id"]):
                    # A few deterministic transitions may be needed to reach the next queue boundary.
                    flow = ResearchController(ExperimentService(self.settings))
                    for _ in range(4):
                        before = self.store.state(event["study_id"])
                        result = flow.advance(event["study_id"])
                        after = self.store.state(event["study_id"])
                        if after.running_job_ids or after.stage == "REPORT" or after.stage == before.stage or result.get("waiting_for_answers"):
                            break
                    with self.store.connect() as db:
                        db.execute("UPDATE watch_events SET continuation_status='handled' WHERE event_id=?", (event["event_id"],))
            except (BlockingIOError, RuntimeError) as exc:
                # Session/Study busy: retry on a later tick without replaying numerical jobs.
                if isinstance(exc, BlockingIOError) or "active" in str(exc).lower() or "busy" in str(exc).lower():
                    continue
                with self.store.connect() as db:
                    db.execute("UPDATE watch_events SET continuation_status='blocked',analysis_reason=? WHERE event_id=?", (str(exc)[:1200], event["event_id"]))
            except (ValueError, KeyError) as exc:
                with self.store.connect() as db:
                    db.execute("UPDATE watch_events SET continuation_status='blocked',analysis_reason=? WHERE event_id=?", (str(exc)[:1200], event["event_id"]))

    def tick(self, *, now=None):
        now = time.time() if now is None else now
        if now-self._heartbeat_at >= 5:
            write_json(self.settings.workspace / "monitor.json", {"pid": os.getpid(), "last_checked_at": now, "interval_seconds": self.settings.watch_interval_seconds, "model_calls": 0})
            self._heartbeat_at = now
        for watch in self.store.watches():
            if watch["status"] == "historical" or watch["final_handoff"] == "handled":
                continue
            job = self.store.job(watch["run_id"])
            if job["status"] in TERMINAL or (job["status"] == "unknown" and watch["status"] != "unknown") or watch["next_check_at"] <= now:
                self.check(watch["run_id"], now=now)
        self.dispatch()
        self.continue_goals()
        from .ssh_jobs import tick as tick_ssh
        from .analysis import AnalysisQueue
        from .experiments.service import ExperimentService
        from .domain_flows.research import ResearchController
        service = ExperimentService(self.settings)
        tick_ssh(service, now)
        queue = AnalysisQueue(service)
        queue.dispatch()
        # Reconcile the research boundary after a control-process restart, even
        # if the numerical completion event was already acknowledged.
        for study in self.store.studies():
            spec = self.store.spec(study['spec']['study_id']) if isinstance(study['spec'], dict) else None
            if spec and spec.research_mode == 'adaptive':
                state = self.store.state(spec.study_id)
                if not state.workflow_id and state.goal_authorized and not state.paused and not state.plan_stale and not state.running_job_ids and state.stage != 'REPORT':
                    ResearchController(service).advance(spec.study_id)
