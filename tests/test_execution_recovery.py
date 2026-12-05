"""Durable submission, evidence, resources and artifact recovery."""
import json
from pathlib import Path
import pytest
from cira.config import Settings
from cira.experiments.service import ExperimentService
from cira.experiments.resources import Resources
from cira.models import StudySpec, RunProposal, RunResult, ResourceRequest
from cira.artifact_store import ArtifactStore
from cira.evidence import EvidenceResolver


def service_at(tmp_path):
    service = ExperimentService(Settings(workspace=tmp_path/'work',data_root=tmp_path/'data',knowledge_root=tmp_path/'knowledge',resource_cpu_threads=1,resource_ram_mb=4096))
    service.store.create_study(StudySpec.model_validate_json(Path('examples/fake-study.json').read_text()))
    return service


def test_submission_evidence_outbox_and_resource_recovery(tmp_path):
    service=service_at(tmp_path)
    proposal=RunProposal(run_id='once',seconds=10,parameters={'noise':0.1})
    original=service.submit('fake-demo',proposal)
    assert service.submit('fake-demo',proposal)['job_id']==original['job_id']
    with pytest.raises(ValueError,match='immutable'):
        service.submit('fake-demo',proposal.model_copy(update={'parameters':{}}))
    run=service.resolve(service.store.spec('fake-demo'),proposal)
    pool=Resources(service.store,service.settings)
    with service.store.connect() as db:
        assert pool.acquire(db,run)==[]
        assert pool.acquire(db,run.model_copy(update={'run_id':'waiting'})) is None
        db.execute("UPDATE jobs SET status='unknown' WHERE run_id='once'")
    pool.reconcile()
    assert pool.snapshot()[0]['status']=='active'  # A lease timeout is not exit evidence.
    result=RunResult(run_id='once',status='completed',evaluation_status='valid',simulated=True,metrics={'image.rmse':1})
    assert service.store.finish_job('once',result)
    assert not service.store.finish_job('once',result)
    with service.store.connect() as db:
        assert db.execute('SELECT count(*) FROM outbox').fetchone()[0]==1
    assert pool.snapshot()[0]['status']=='released'
    resolver=EvidenceResolver(service,'fake-demo')
    assert resolver.resolve({'kind':'run','id':'once'})['status']=='resolved'
    assert resolver.resolve({'kind':'run','id':'once','manifest_id':'wrong'})['status']=='stale'
    assert EvidenceResolver(service,'another').resolve({'kind':'run','id':'once'})['status']=='restricted'
    service.submit('fake-demo',RunProposal(run_id='queued-cancel',seconds=1))
    service.cancel('queued-cancel')
    service.cancel('queued-cancel')
    with service.store.connect() as db:
        assert db.execute("SELECT count(*) FROM lifecycle_events WHERE event_id='evaluation:queued-cancel'").fetchone()[0]==1
        assert db.execute("SELECT count(*) FROM outbox WHERE source_event_id='evaluation:queued-cancel'").fetchone()[0]==1


def test_stream_large_artifact_and_recover_reference(tmp_path):
    service=service_at(tmp_path); artifacts=ArtifactStore(service.store)
    identifier=artifacts.write('fake-demo',(b'x'*1024*1024 for _ in range(50)))
    read=ArtifactStore(service.store).read(identifier,'fake-demo',limit=128)
    assert read['bytes']==50*1024*1024 and len(read['content'])==128 and read['has_more']
    secret=artifacts.write('fake-demo',[b'heldout'],data_class='private_test')
    assert EvidenceResolver(service,'fake-demo').resolve({'kind':'artifact','id':secret})['status']=='restricted'
    orphan=artifacts.root/'orphan'; orphan.write_text('unregistered interrupted write')
    assert str(orphan) in artifacts.collect_orphans(grace_seconds=0)
    assert artifacts.read(identifier,'fake-demo',limit=1)['content']=='x'
