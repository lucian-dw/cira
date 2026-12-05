"""Research workbench projections; presentation mode never changes authority."""
import json
from .knowledge.cards import Knowledge, conditions_for_study
from .knowledge.outbox import Outbox
from .knowledge.playbooks import Playbooks
from .provenance import read_contract
from .research_scheduler import experiment_tree


def snapshot(service,study_id):
    from .projects import resolve_session
    study=service.store.spec(study_id); state=service.store.state(study_id)
    knowledge=Knowledge(service.store,service.settings)
    conditions=conditions_for_study(study,service.settings)
    cards=knowledge.recall(study.objective,conditions,10)
    with service.store.connect() as db:
        books=[json.loads(r[0]) for r in db.execute('SELECT p.body FROM playbooks p WHERE p.version=(SELECT MAX(x.version) FROM playbooks x WHERE x.playbook_id=p.playbook_id)')]
    books=[book for book in books if all(value=='*' or conditions.get(key)==value for key,value in book['scope'].items())]
    from .events import read_events
    from .agent.session import SessionStore
    from .agent.usage import report
    from .compare import compare_records
    jobs=service.store.jobs(study_id)
    by_id={job['run_id']:job for job in jobs}
    tree=experiment_tree(service.store,study_id,jobs=jobs)
    baseline=state.baseline_run_id
    comparable=[job['run_id'] for job in jobs if baseline in by_id and compare_records([by_id[baseline],job])['compatible']]
    best=compare_records([by_id[rid] for rid in comparable])['best_run_id'] if comparable else None
    return {'study_id':study_id,'contract':read_contract(service.store,study_id),'understanding':state.understanding,
        'objective':study.objective,'stage':state.stage,'state':state.model_dump(mode='json'),'metric':study.evaluation.model_dump(mode='json'),
        'comparison':{'baseline':baseline,'best':best,'comparable':comparable},
        'budget':service.store.budget_snapshot(study_id),'costs':report(SessionStore(service.settings.workspace),resolve_session(service.settings,study_id)),
        'decisions':state.decisions,'tree':tree,'memory':cards,'playbooks':books,
        'projection':Outbox(service).snapshot(),'events':read_events(service.store,study_id),
        'authority':'Both reading modes use the same study approval and experiment admission.'}


def mutate(service,study_id,body):
    from .evidence import EvidenceResolver
    action=body['action']
    if action=='memory.review':
        EvidenceResolver(service,study_id).require([{'kind':'memory','id':body['id']}])
        return Knowledge(service.store,service.settings).review(body['id'],body['actor'],body['reason'])
    if action=='memory.invalidate':
        return Knowledge(service.store,service.settings).revise(body['id'],{'status':'invalidated'},body['reason'],body['version'])
    if action=='outbox.replay':return Outbox(service).replay(body['id'])
    books=Playbooks(service)
    if action=='playbook.review':return books.review(body['id'],body['actor'],version=body['version'],reason=body['reason'])
    if action=='playbook.dry-run':return books.dry_run(study_id,body['id'],version=body['version'],variables=body.get('variables',{}))
    if action=='playbook.execute':
        import asyncio
        return asyncio.run(books.execute(study_id,body['id'],body['execution_id'],version=body['version'],variables=body.get('variables',{})))
    raise ValueError('Unknown research action')
