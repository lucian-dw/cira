import json
from pathlib import Path

import pytest

from cira.agent.session import SessionStore
from cira.config import Settings, write_json
from cira.experiments.service import ExperimentService
from cira.experiments.worker import Worker
from cira.models import RunProposal, RunResult, StudySpec
from cira.monitor import Monitor
from cira.state import Store


@pytest.fixture
def service(tmp_path):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"workspace": str(tmp_path / "workspace"), "data_root": str(tmp_path / "data"), "knowledge_root": str(tmp_path / "knowledge"), "watch_interval_seconds": 10, "watch_max_interval_seconds": 80}))
    service = ExperimentService(Settings.load(config))
    spec = StudySpec.model_validate_json((Path(__file__).parents[1] / "examples/fake-study.json").read_text())
    spec.policy.ledger_version = "elapsed-v2"
    service.store.create_study(spec)
    return service


def test_batch_watch_budget_and_pause_are_atomic(service):
    proposals = [RunProposal(run_id=f"run-{i}", seconds=10) for i in range(5)]
    with pytest.raises(ValueError, match="budget"):
        service.submit_batch("fake-demo", proposals)
    assert service.store.jobs() == service.store.watches() == []
    assert service.store.budget_snapshot("fake-demo")["reserved"]["seconds"] == 0
    service.submit_batch("fake-demo", proposals[:2], turn_id="turn-origin")
    assert len(service.store.watches()) == 2
    assert service.store.watch("run-0")["turn_id"] == "turn-origin"
    service.store.set_paused("fake-demo")
    Worker(service.settings).tick()
    assert all(job["status"] == "queued" for job in service.store.jobs())
    with pytest.raises(ValueError, match="paused"):
        service.submit("fake-demo", proposals[2])
    service.cancel("run-0")
    assert service.store.budget_snapshot("fake-demo")["remaining"] == {"runs": 3, "seconds": 30}


def test_adaptive_checks_use_new_progress_and_dedup_anomalies(service):
    service.submit("fake-demo", RunProposal(run_id="progress", seconds=10))
    output = service.settings.workspace / "runs/progress"
    monitor = Monitor(service.settings, service.store)
    def progress(seq, current, now, **extra):
        write_json(output / "progress.json", {"seq": seq, "phase": "solve", "current": current, "total": 1000, **extra})
        return monitor.check("progress", now=now)
    assert progress(1, 1, 100)["interval_seconds"] == 10
    assert progress(2, 2, 110)["healthy_count"] == 1
    assert progress(3, 3, 120)["interval_seconds"] == 20
    assert progress(3, 3, 140)["interval_seconds"] == 10  # Same sample is not health evidence.
    for seq in range(4, 12):
        watch = progress(seq, seq, 140+seq*10)
    assert watch["interval_seconds"] == 80
    alarm = {"kind": "backend_stall", "severity": "warning", "message": "Explicit backend diagnostic"}
    assert progress(12, 12, 270, anomaly=alarm)["interval_seconds"] == 10
    progress(12, 12, 280, anomaly=alarm)
    assert len(service.store.events()) == 1
    progress(13, 13, 290)
    assert {event["kind"] for event in service.store.events()} == {"anomaly", "recovery"}
    assert service.store.watch("progress")["eta"]["status"] == "estimated"


def test_receipt_survives_restart_and_late_cancel_once(service, monkeypatch):
    service.submit("fake-demo", RunProposal(run_id="done", seconds=10))
    result = RunResult(run_id="done", status="completed", evaluation_status="valid", elapsed_seconds=2, metrics={"image.rmse": .1})
    write_json(service.settings.workspace / "runs/done/result.json", result.model_dump(mode="json"))
    assert service.cancel("done")["status"] == "completed"
    monitor = Monitor(service.settings, service.store)
    monitor.check("done")
    original = SessionStore.append_external
    def crash_after_append(self, *args, **kwargs):
        original(self, *args, **kwargs)
        raise OSError("simulated monitor crash after durable append")
    monkeypatch.setattr(SessionStore, "append_external", crash_after_append)
    with pytest.raises(OSError):
        monitor.dispatch()
    assert service.store.events()[0]["status"] == "processing"
    monkeypatch.setattr(SessionStore, "append_external", original)
    recovered = Monitor(service.settings, Store(service.settings.workspace))
    recovered.tick()
    recovered.tick()
    snapshot = SessionStore(service.settings.workspace).snapshot("research-fake-demo")
    assert len(snapshot["messages"]) == 1
    assert len(service.store.events()) == 1
    assert service.store.watch("done")["final_handoff"] == "handled"
    assert service.store.budget_snapshot("fake-demo")["spent"] == {"runs": 1, "seconds": 2}


def test_active_session_defers_handoff_and_unknown_never_replays(service):
    service.submit("fake-demo", RunProposal(run_id="lost", seconds=10))
    with service.store.connect() as db:
        db.execute("UPDATE jobs SET status='running',started=1 WHERE run_id='lost'")
    sessions = SessionStore(service.settings.workspace)
    with sessions.turn_gate("research-fake-demo"):
        Worker(service.settings).tick()
        assert service.store.job("lost")["status"] == "unknown"
        assert service.store.events()[0]["status"] == "pending"
    Worker(service.settings).tick()
    assert len(service.store.jobs()) == 1
    assert service.store.events()[0]["status"] == "handled"
    assert service.store.events()[0]["analysis_status"] == "blocked"
    assert service.store.budget_snapshot("fake-demo")["reserved"]["seconds"] == 10


def test_historical_charging_final_reserve_and_bounded_artifact(service):
    policy = service.store.spec("fake-demo").policy
    policy.ledger_version = "reserved-v1"
    service.store.set_policy("fake-demo", policy)
    service.submit("fake-demo", RunProposal(run_id="old", seconds=10))
    service.cancel("old")
    policy.ledger_version = "elapsed-v2"
    policy.final_test_reserved = True
    service.store.set_policy("fake-demo", policy)
    budget = service.store.budget_snapshot("fake-demo")
    assert budget["historical_reserved"]
    assert budget["remaining"] == {"runs": 2, "seconds": 20}
    assert budget["final_test_reserved"] == {"runs": 1, "seconds": 10}
    artifact = service.read_artifact("fake-demo", "old", "spec", limit=20, offset=10)
    assert artifact["next_offset"] == 30 and len(artifact["text"]) == 20
    assert artifact["eof"] is False


def test_authorized_goal_resumes_from_terminal_without_replaying(service):
    from cira.domain_flows.research import ResearchController
    flow = ResearchController(service)
    flow.plan("fake-demo")
    flow.authorize_goal("fake-demo")
    flow.advance("fake-demo")
    baseline = service.store.state("fake-demo").baseline_run_id
    service.store.finish_job(baseline, RunResult(run_id=baseline, status="completed", simulated=True,
        evaluation_status="valid", validation={"valid": True}, elapsed_seconds=1, metrics={"image.rmse": .2}))
    monitor = Monitor(service.settings, service.store)
    monitor.tick()
    assert len(service.store.jobs()) == 2
    assert service.store.state("fake-demo").candidate_run_ids == ["fake-demo-candidate-1"]
    Monitor(service.settings).tick()
    assert len(service.store.jobs()) == 2
    assert service.store.events()[0]["continuation_status"] == "handled"
