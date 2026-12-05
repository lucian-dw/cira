"""Freeze execution identity once at submission; keep facts in SQLite and files."""
import hashlib
import json
import platform
from pathlib import Path
import time

from .artifact_store import atomic_write
from .scientific_contracts import ResearchContract, RunRecord


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def file_identity(path):
    """Only explicit execution inputs are fingerprinted, never arbitrary workspace trees."""
    path = Path(path)
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return {'path': str(path), 'bytes': path.stat().st_size, 'content_id': digest.hexdigest()}


def selected_input_identities(run):
    """The CT catalog is a selector. Its chosen arrays and case.json carry the input identity."""
    return [
        item for item in run.inputs.get('input_identities', [])
        if not (run.backend == 'ct' and item['path'] == run.inputs.get('source'))
    ]


def save_contract(store, contract):
    contract = ResearchContract.model_validate(contract)
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        existing = db.execute('SELECT body FROM research_contracts WHERE contract_id=? AND revision=?', (contract.contract_id, contract.revision)).fetchone()
        if existing:
            if ResearchContract.model_validate_json(existing[0]) != contract:
                raise ValueError('Contract revision is immutable; create a new revision')
            return contract
        db.execute('INSERT INTO research_contracts VALUES(?,?,?,?,?)', (contract.contract_id, contract.revision, contract.study_id, contract.model_dump_json(), time.time()))
        spec = json.loads(db.execute('SELECT spec FROM studies WHERE study_id=?', (contract.study_id,)).fetchone()[0])
        spec.update(contract_id=contract.contract_id, contract_revision=contract.revision, research_intent=contract.research_intent)
        db.execute('UPDATE studies SET spec=? WHERE study_id=?', (json.dumps(spec), contract.study_id))
    return contract


def read_contract(store, study_id):
    spec = store.spec(study_id)
    if not spec.contract_id:
        return {'status': 'legacy_unknown', 'study_id': study_id}
    with store.connect() as db:
        row = db.execute('SELECT body FROM research_contracts WHERE contract_id=? AND revision=? AND study_id=?',
                         (spec.contract_id, spec.contract_revision, study_id)).fetchone()
    if row is None:
        raise ValueError('Study references a missing contract revision')
    return json.loads(row[0])


def manifest_for(settings, run):
    # Frozen workflow bindings take precedence over mutable global deployment.
    binding = run.inputs.get("backend_binding") or {}
    backend = Path(binding["source_path"]) if binding.get("source_path") else settings.backend_roots.get(run.backend)
    version = (backend / 'UPSTREAM_VERSION').read_text(encoding='utf-8').strip() if backend and (backend / 'UPSTREAM_VERSION').exists() else run.versions.get(run.backend)
    version = binding.get('source_revision', version)
    source = run.inputs.get('source')
    data = next((item for item in run.inputs.get('input_identities', []) if item['path'] == source), None)
    if data is None:
        data = file_identity(source) if source and Path(source).is_file() else {
            'case_id': run.case_id, 'identity': 'fake-phantom-v1',
        }
    candidate=None
    if run.candidate_code_revision and ':' in run.candidate_code_revision:
        identifier,revision=run.candidate_code_revision.rsplit(':',1)
        path=settings.workspace/'candidates'/identifier/f'revision-{int(revision)}'/'candidate-manifest.json'
        candidate=json.loads(path.read_text(encoding='utf-8'))
    return {'schema_version': 'irh.manifest.v1', 'run_id': run.run_id, 'attempt_id': run.run_id + ':1',
            'contract_id': run.contract_id, 'contract_revision': run.contract_revision,
            'backend_revision': version, 'backend_source_manifest': binding.get('source_manifest'),
            'candidate_revision': run.candidate_code_revision,
            'candidate_manifest':candidate,
            'data': data, 'native_config': run.native_config, 'parameters': run.parameters,
            'input_identities': run.inputs.get('input_identities', []),
            'parameter_resolution': run.inputs.get('parameter_resolution', {}),
            'evaluation': run.evaluation.model_dump(mode='json'), 'seed': run.seed,
            'environment': {'harness_python': platform.python_version(), 'python': platform.python_version(),
                            'solver_python_executable': binding.get('python_executable'),
                            'solver_python_version': binding.get('python_version'),
                            'platform': platform.platform()},
            'device': run.inputs.get('device', 'cpu'), 'dtype': run.parameters.get('dtype', 'backend_default'),
            'cpu_threads': run.inputs.get('cpu_threads', 1), 'resources': run.resources.model_dump() if run.resources else None}


def freeze_manifest(db, settings, run):
    body = manifest_for(settings, run)
    run.manifest_id = 'manifest-' + run.run_id
    body['manifest_id'] = run.manifest_id
    path = Path(run.output_dir) / 'manifest.json'
    atomic_write(path, [json.dumps(body, ensure_ascii=False, indent=2)])
    db.execute('INSERT INTO manifests VALUES(?,?,?,?)', (run.manifest_id, run.run_id, json.dumps(body), time.time()))
    return body


def run_record(job):
    spec, result = json.loads(job['spec']), json.loads(job['result'] or '{}')
    return RunRecord(run_id=job['run_id'], attempt_id=job['run_id']+':1', decision_id=spec.get('decision_id'),
        contract_revision=spec.get('contract_revision'), manifest_id=spec.get('manifest_id'),
        execution_status=job['status'], evaluation_status=result.get('evaluation_status', 'not_evaluated'),
        scientific_stop_reason=result.get('stop_reason'), executor=spec['backend'],
        timestamps={'submitted':job['created'], 'started':job['started']},
        process_receipt={'pid':job['pid'], 'process_started':job['process_started'], 'host':job.get('process_host')},
        resource_usage={'elapsed_seconds':result.get('elapsed_seconds')}, artifact_refs=result.get('artifacts', {}),
        legacy=not bool(spec.get('manifest_id'))).model_dump(mode='json')
