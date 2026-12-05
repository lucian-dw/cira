"""Scientific validation and advice never grant execution permissions."""
import json
import time
from .scientific_contracts import StudyApproval


def approve(store, study_id, approval):
    approval = StudyApproval.model_validate(approval)
    spec = store.spec(study_id)
    if approval.contract_revision != spec.contract_revision:
        raise ValueError('Approval must refer to the current contract revision')
    with store.connect() as db:
        db.execute('INSERT INTO study_approvals VALUES(?,?,?,?)', (study_id, approval.revision, approval.model_dump_json(), time.time()))
    return approval.model_dump(mode='json')


def current_approval(store, study_id, *, db=None):
    if db is None:
        with store.connect() as connection:
            return current_approval(store, study_id, db=connection)
    row = db.execute(
        'SELECT body FROM study_approvals WHERE study_id=? ORDER BY revision DESC LIMIT 1',
        (study_id,),
    ).fetchone()
    return StudyApproval.model_validate_json(row[0]) if row else None


def budget_after_admission(store, run, *, db):
    budget = store.budget_snapshot(run.study_id, db=db)
    existing = db.execute('SELECT 1 FROM jobs WHERE run_id=?', (run.run_id,)).fetchone()
    hold = budget['final_test_reserved'] if not existing and run.purpose == 'test' else {}
    return {
        'max_runs': budget['spent']['runs'] + budget['reserved']['runs']
                    + (0 if existing else 1) - hold.get('runs', 0),
        'total_seconds': budget['spent']['seconds'] + budget['reserved']['seconds']
                         + (0 if existing else run.seconds) - hold.get('seconds', 0),
    }


def admit(store, study, run, *, db=None, totals=None):
    if not study.contract_id:
        return  # Legacy studies continue to use their original StudyPolicy.
    if db is None:
        with store.connect() as connection:
            connection.execute('BEGIN')
            return admit(store, study, run, db=connection)
    approval = current_approval(store, study.study_id, db=db)
    if approval is None or approval.contract_revision != study.contract_revision:
        raise ValueError('Current scientific contract requires a matching approval revision')
    if approval.expires_at is not None and approval.expires_at < time.time():
        raise ValueError('Research approval has expired')
    data_class = 'private_test' if run.evaluation.partition == 'private_test' else run.inputs.get('data_class', 'synthetic_public')
    changes = {}
    if run.case_id not in approval.datasets:
        changes['datasets'] = run.case_id
    if 'local' not in approval.executors:
        changes['executors'] = 'local'
    if data_class not in approval.data_classes:
        changes['data_classes'] = data_class
    reference = run.candidate_code_revision
    if reference and ':' in reference:
        identifier, revision = reference.rsplit(':', 1)
        row = db.execute(
            'SELECT body FROM candidate_revisions WHERE candidate_id=? AND revision=?',
            (identifier, int(revision)),
        ).fetchone()
        if row is None:
            raise ValueError('Unknown candidate revision: ' + reference)
        candidate = json.loads(row[0])
        if candidate['backend'] != run.backend:
            raise ValueError('Candidate backend does not match the run')
        # Existing source-edit studies authorize their own revisions through
        # explicit writable paths. Imported revisions need an exact grant.
        paths = candidate.get('writable_paths', [])
        owned_source = (candidate['study_id'] == study.study_id and paths
                        and set(paths).issubset(approval.writable_paths))
        if reference not in approval.candidate_revisions and not owned_source:
            changes['candidate_revisions'] = reference
    for name, limits in approval.parameter_ranges.items():
        value=run.parameters.get(name)
        if value is not None and (limits.get('low') is not None and value<limits['low'] or limits.get('high') is not None and value>limits['high']):
            changes['parameter.'+name]=value
    for name,value in {'per_run_seconds':run.seconds,'cpu_threads':run.resources.cpu_threads,
                       'ram_mb':run.resources.ram_mb,'gpu_count':run.resources.gpu_count}.items():
        if name in approval.compute_budget and value>approval.compute_budget[name]:
            changes['compute.'+name]=value
    if {'total_seconds','max_runs'} & approval.compute_budget.keys():
        totals = totals if totals is not None else budget_after_admission(store, run, db=db)
        for name,value in totals.items():
            if name in approval.compute_budget and value>approval.compute_budget[name]:
                changes['compute.'+name]=value
    if changes:
        raise ValueError('Approval scope extension required: ' + json.dumps(changes, ensure_ascii=False))
    return approval
