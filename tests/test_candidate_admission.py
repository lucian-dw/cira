"""Execution grants are checked at admission and again at the launch boundary."""
import json
from pathlib import Path

import pytest

from cira.benchmarks import Benchmarks, study_contract
from cira.config import Settings, write_json
from cira.domain_flows.research import ResearchController
from cira.experiments.candidates import Candidates
from cira.experiments.service import ExperimentService
from cira.experiments.worker import Worker
from cira.models import ResourceRequest, RunProposal, RunResult, RunSpec, StudySpec
from cira.policy import approve, current_approval
from cira.provenance import save_contract


@pytest.fixture
def service(tmp_path):
    config = tmp_path / 'config.json'
    write_json(config, {'workspace': str(tmp_path / 'work'), 'data_root': str(tmp_path / 'data'),
                       'knowledge_root': str(tmp_path / 'knowledge')})
    service = ExperimentService(Settings.load(config))
    study = StudySpec.model_validate_json((Path(__file__).parents[1] / 'examples/fake-study.json').read_text())
    study.policy.ledger_version = 'elapsed-v2'
    service.store.create_study(study)
    save_contract(service.store, study_contract(study, service.settings, 'fixture', 'reproduce'))
    approve(service.store, study.study_id, {'actor': 'fixture', 'contract_revision': 1,
            'datasets': [study.case_id], 'data_classes': ['synthetic_public', 'private_test'],
            'candidate_revisions': ['candidate:1']})
    ResearchController(service).authorize_goal(study.study_id)
    # This source fixture tests authorization/identity, not a native solver.
    root = service.settings.workspace / 'candidates/candidate/revision-1'
    root.mkdir(parents=True)
    candidate = {'candidate_id': 'candidate', 'revision': 1, 'study_id': study.study_id,
                 'backend': 'fake', 'status': 'frozen', 'frozen_root': str(root),
                 'writable_paths': [], 'changes': []}
    Candidates(service)._save(candidate)
    write_json(root / 'candidate-manifest.json', candidate)
    return service


def proposal(identifier='candidate-run'):
    return RunProposal(run_id=identifier, seconds=2, candidate_revision='candidate:1',
        design={'hypothesis_id': 'authority', 'intent': 'reproduce',
                'expected_observations': ['Current execution grant is honored'],
                'comparison_plan': 'Fixed synthetic fixture', 'fidelity': 'pilot'})


def grant(service, **changes):
    approval = current_approval(service.store, 'fake-demo')
    value = approval.model_dump(mode='json')
    value.update(revision=approval.revision + 1, **changes)
    approve(service.store, 'fake-demo', value)


def test_same_study_explicit_candidate_revocation_rejects_public_submission(service):
    service.validate('fake-demo', proposal())
    grant(service, candidate_revisions=[])
    with pytest.raises(ValueError, match='candidate_revisions'):
        service.submit('fake-demo', proposal())
    assert service.store.jobs() == []
    assert service.store.budget_snapshot('fake-demo')['reserved']['runs'] == 0


def test_owned_source_paths_remain_compatible_but_revocable(service):
    candidate = Candidates(service).read('candidate', 1)
    candidate['writable_paths'] = ['src/usctbench/solvers/fixture.py']
    Candidates(service)._save(candidate)
    grant(service, candidate_revisions=[], writable_paths=candidate['writable_paths'])
    service.validate('fake-demo', proposal())
    grant(service, writable_paths=[])
    with pytest.raises(ValueError, match='candidate_revisions'):
        service.validate('fake-demo', proposal())


def test_candidate_backend_must_match_even_with_an_explicit_grant(service):
    candidate = Candidates(service).read('candidate', 1)
    candidate['backend'] = 'usct'
    Candidates(service)._save(candidate)
    with pytest.raises(ValueError, match='backend'):
        service.validate('fake-demo', proposal())


@pytest.mark.parametrize('after_resolve', [False, True])
def test_queued_revocation_never_launches_and_releases_budget(service, monkeypatch, after_resolve):
    service.submit('fake-demo', proposal())
    worker = Worker(service.settings)
    if after_resolve:
        resolve = worker.service.resolve
        def revoke_after_preflight(*args, **kwargs):
            run = resolve(*args, **kwargs)
            grant(service, candidate_revisions=[])
            return run
        monkeypatch.setattr(worker.service, 'resolve', revoke_after_preflight)
    else:
        grant(service, candidate_revisions=[])
    launches = []
    monkeypatch.setattr('cira.experiments.worker.subprocess.Popen',
                        lambda *args, **kwargs: launches.append(args))
    # Keep this test about the launch boundary, not automatic research planning.
    monkeypatch.setattr(worker.monitor, 'tick', lambda: None)
    monkeypatch.setattr(worker.memory, 'tick', lambda: None)
    worker.tick()
    job = service.get('candidate-run')
    assert job['status'] == 'failed'
    assert job['result']['stop_reason'] == 'admission_revoked'
    assert 'candidate_revisions' in job['result']['error']
    assert not launches
    budget = service.store.budget_snapshot('fake-demo')
    assert budget['reserved'] == {'runs': 0, 'seconds': 0}
    assert budget['spent'] == {'runs': 0, 'seconds': 0}


def test_benchmark_names_imported_candidate_and_honors_revocation(service):
    suite = Benchmarks(service).create({'suite_id': 'candidate-suite', 'template_study_id': 'fake-demo',
        'cases': ['synthetic-phantom'], 'methods': [{'id': 'frozen', 'algorithm': 'fake-reconstruction',
        'candidate_revision': 'candidate:1'}], 'seeds': [7], 'budgets_seconds': [2],
        'approved_by': 'fixture', 'rationale': 'Frozen source under fixed conditions'})
    sid = suite['entries'][0]['study_id']
    approval = current_approval(service.store, sid)
    assert approval.candidate_revisions == ['candidate:1']
    request = RunProposal.model_validate(suite['entries'][0]['proposal'])
    service.validate(sid, request)
    approve(service.store, sid, {**approval.model_dump(), 'revision': 2, 'candidate_revisions': []})
    with pytest.raises(ValueError, match='candidate_revisions'):
        service.submit(sid, request)


def test_final_test_keeps_frozen_candidate_and_resources(service):
    request = proposal().model_copy(update={'resources': ResourceRequest(cpu_threads=2, ram_mb=512)})
    service.submit('fake-demo', request)
    service.store.finish_job('candidate-run', RunResult(run_id='candidate-run', status='completed',
        simulated=True, evaluation_status='valid', metrics={'image.rmse': .1}))
    state = service.store.state('fake-demo')
    state.frozen_run_id = 'candidate-run'
    service.store.save_state(state)
    changed = request.model_copy(update={'run_id': 'changed-test',
        'resources': ResourceRequest(cpu_threads=1, ram_mb=512)})
    with pytest.raises(ValueError, match='frozen candidate configuration'):
        service.submit('fake-demo', changed, purpose='test')
    service.final_test('fake-demo')
    heldout = RunSpec.model_validate_json(service.store.job('fake-demo-test')['spec'])
    assert heldout.candidate_code_revision == 'candidate:1'
    assert heldout.resources == request.resources
    assert heldout.evaluation.partition == 'private_test'


@pytest.mark.parametrize('limit', [{'max_runs': 1}, {'total_seconds': 2}])
def test_batch_approval_sees_earlier_reservations_and_rolls_back(service, limit):
    grant(service, compute_budget=limit)
    with pytest.raises(ValueError, match='Approval scope extension required'):
        service.submit_batch('fake-demo', [proposal('first'), proposal('second')])
    assert service.store.jobs() == []
    assert service.store.budget_snapshot('fake-demo')['entries'] == []


@pytest.mark.parametrize('reserve_final', [False, True])
def test_final_test_replaces_hold_and_retry_does_not_charge_again(service, reserve_final):
    sid = 'fake-demo'
    policy = service.store.spec(sid).policy
    policy.max_runs = 2
    policy.total_seconds = 20
    policy.final_test_reserved = reserve_final
    service.store.set_policy(sid, policy)
    grant(service, compute_budget={'max_runs': 2, 'total_seconds': 20})
    request = proposal('frozen').model_copy(update={'seconds': 10})
    service.submit(sid, request)
    service.store.finish_job('frozen', RunResult(run_id='frozen', status='completed',
        simulated=True, elapsed_seconds=10, evaluation_status='valid', metrics={'image.rmse': .1}))
    state = service.store.state(sid)
    state.frozen_run_id = 'frozen'
    service.store.save_state(state)
    assert service.final_test(sid)['run_id'] == service.final_test(sid)['run_id']
    budget = service.store.budget_snapshot(sid)
    assert budget['reserved'] == budget['spent'] == {'runs': 1, 'seconds': 10}
    assert budget['final_test_reserved'] == {'runs': 0, 'seconds': 0}
