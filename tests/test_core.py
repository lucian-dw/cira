import json
import time
from pathlib import Path

import pytest

from cira.config import Settings
from cira.experiments.service import ExperimentService
from cira.experiments.worker import Worker, matching_process
from cira.knowledge.cards import Knowledge
from cira.models import ExperienceCard, RunProposal, StudySpec
from cira.domain_flows.research import ResearchController

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def service(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"workspace": str(tmp_path / "workspace"), "data_root": str(tmp_path / "data"), "knowledge_root": str(ROOT / "knowledge")}))
    service = ExperimentService(Settings.load(path))
    service.store.create_study(StudySpec.model_validate_json((ROOT / "examples/fake-study.json").read_text()))
    return service


def poll(worker, condition, seconds=8):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        worker.tick()
        if condition():
            return
        time.sleep(0.05)
    raise AssertionError("Worker did not reach expected state before deadline")


def test_fake_end_to_end(service):
    flow, worker = ResearchController(service), Worker(service.settings)
    flow.plan("fake-demo")
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        worker.tick()
        result = flow.advance("fake-demo")
        if "report" in result:
            break
        time.sleep(0.05)
    assert Path(result["report"]).is_file()
    report = json.loads(Path(result["json"]).read_text())
    assert report["state"]["stage"] == "REPORT"
    assert len(report["comparison"]["rows"]) == 3
    assert all(row["simulated"] for row in report["comparison"]["rows"])
    assert report["comparison"]["best_run_id"] == "fake-demo-candidate-1"
    assert Path(report["figures"]["comparison"]).is_file()
    with pytest.raises(ValueError, match="closed"):
        service.submit("fake-demo", RunProposal(run_id="after-freeze", seconds=1))
    with pytest.raises(ValueError, match="frozen candidate"):
        service.submit("fake-demo", RunProposal(run_id="bad-test", seconds=10, parameters={"noise": 0.4}, seed=7), purpose="test")
    service.submit("fake-demo", RunProposal(run_id="final-test", seconds=10, parameters={"noise": 0.08}, seed=7), purpose="test")
    poll(worker, lambda: service.get("final-test")["status"] == "completed")
    from cira.compare import compare
    assert not compare(service.store, ["final-test", "fake-demo-candidate-1"])["compatible"]
    assert service.store.state("fake-demo").frozen_run_id == "fake-demo-candidate-1"


def test_admission_budget_and_duplicate(service):
    with pytest.raises(ValueError, match="Unapproved seed"):
        service.submit("fake-demo", RunProposal(run_id="bad-seed", seconds=1, seed=8))
    with pytest.raises(ValueError, match="Unapproved"):
        service.submit("fake-demo", RunProposal(run_id="bad", seconds=1, parameters={"trusted_parameters": {"secret": True}}))
    with pytest.raises(ValueError, match="outside"):
        service.submit("fake-demo", RunProposal(run_id="bad", seconds=1, parameters={"noise": 2}))
    with pytest.raises(ValueError, match="Per-run"):
        service.submit("fake-demo", RunProposal(run_id="bad", seconds=20))
    proposal = RunProposal(run_id="unique", seconds=2)
    assert service.submit("fake-demo", proposal) == service.submit("fake-demo", proposal)
    assert len(service.store.jobs()) == 1
    with pytest.raises(ValueError, match="different immutable"):
        service.submit("fake-demo", proposal.model_copy(update={"seconds": 3}))
    policy = service.store.spec("fake-demo").policy
    policy.total_seconds = 2
    service.store.set_policy("fake-demo", policy)
    with pytest.raises(ValueError, match="budget"):
        service.submit("fake-demo", RunProposal(run_id="over-budget", seconds=1))
    policy.enabled = False
    service.store.set_policy("fake-demo", policy)
    Worker(service.settings).tick()
    assert service.get("unique")["result"]["stop_reason"] == "admission_revoked"


def test_restart_query_and_process_cancellation(service):
    proposal = RunProposal(run_id="cancel-me", seconds=10, parameters={"delay": 5})
    service.submit("fake-demo", proposal)
    first = Worker(service.settings)
    first.tick()
    poll(first, lambda: (service.settings.workspace / "runs/cancel-me/execution.log").exists())
    restarted = ExperimentService(Settings.load(service.settings.config_path))
    state = restarted.store.state("fake-demo")
    assert state.running_job_ids == ["job-cancel-me"]
    assert state.remaining_runs == 3 and state.remaining_seconds == 30
    assert restarted.store.spec("fake-demo").objective == service.store.spec("fake-demo").objective
    restarted.cancel("cancel-me")
    second = Worker(service.settings)
    poll(second, lambda: restarted.get("cancel-me")["status"] == "cancelled")
    job = restarted.store.job("cancel-me")
    # The final receipt is written before Python finishes process teardown.
    assert first.children[job["pid"]].wait(timeout=2) == 0
    assert matching_process(job) is None
    restarted.submit("fake-demo", RunProposal(run_id="timeout-alone", seconds=1, parameters={"delay": 5}))
    second.tick()
    # No worker polling during execution: the independent runner still owns its deadline.
    time.sleep(1.5)
    second.reconcile()
    assert restarted.get("timeout-alone")["result"]["stop_reason"] == "time_limit"


def test_knowledge_conditions_source_and_artifact_boundary(service):
    card = ExperienceCard(card_id="source-card", topic="residual plateau", conditions={"modality": "usct", "version": "pin"},
        action="inspect stop reason", observation="one experiment", interpretation="limited evidence", hypothesis="check units",
        evidence=["https://github.com/lucian-dw/usct-benchlab/blob/71d763812811e144ad09575c582493466bc2012c/docs/parameter_contract.md"])
    Knowledge(service.store).save(card)
    restored = Knowledge(ExperimentService(service.settings).store)
    assert restored.search("residual", {"modality": "usct"})[0]["evidence"] == card.evidence
    assert restored.search("residual", {"modality": "ct"}) == []
    service.submit("fake-demo", RunProposal(run_id="artifact", seconds=1))
    with pytest.raises(ValueError, match="not published"):
        service.read_artifact("fake-demo", "artifact", "../../.env")


def test_optuna_ask_tell_restart_and_failure(service):
    pytest.importorskip("optuna")
    from cira.search import OptunaSearch
    policy = service.store.spec("fake-demo").policy
    policy.parameters.pop("delay")
    service.store.set_policy("fake-demo", policy)
    first = OptunaSearch(service, "fake-demo").ask()
    worker = Worker(service.settings)
    poll(worker, lambda: service.get(first["job"]["run_id"])["status"] == "completed")
    restarted = OptunaSearch(service, "fake-demo")
    assert restarted.tell(first["trial"])["status"] == "complete"
    second = restarted.ask()
    service.cancel(second["job"]["run_id"])
    assert restarted.tell(second["trial"]) == {"trial": second["trial"], "status": "failed", "value": None}
    assert restarted.study.trials[0].params != restarted.study.trials[1].params


def test_comparison_rejects_changed_scientific_inputs(service):
    from cira.compare import compare
    from cira.models import RunResult
    for rid in ('data-a','data-b'):
        service.submit('fake-demo',RunProposal(run_id=rid,seconds=1))
        job=service.store.job(rid)
        spec=json.loads(job['spec'])
        spec['inputs']={'source':'/data/'+rid,'run_controls':{'max_iterations':3}}
        result=RunResult(run_id=rid,status='completed',evaluation_status='valid',metrics={'image.rmse':0.1})
        with service.store.connect() as db:
            db.execute("UPDATE jobs SET spec=?,status='completed',result=? WHERE run_id=?",(json.dumps(spec),result.model_dump_json(),rid))
    result=compare(service.store,['data-a','data-b'])
    assert not result['compatible'] and result['best_run_id'] is None
    assert 'snapshotted data' in str(result['incompatibilities'])
