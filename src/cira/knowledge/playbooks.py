"""Versioned research procedures, expanded through the existing tool registry."""
import json
import time
from typing import Any
from pydantic import Field
from ..models import Model
from ..events import commit_event


class PlaybookStep(Model):
    id: str
    tool: str
    arguments: dict[str,Any] = Field(default_factory=dict)
    explanation: str


class Playbook(Model):
    id: str
    version: int = Field(default=1,ge=1)
    title: str
    scope: dict[str,str]
    preconditions: dict[str,Any]
    steps: list[PlaybookStep]
    branches: list[dict] = Field(default_factory=list)
    expected_observations: list[str]
    stop_rules: list[str | dict]
    cost_profile: dict[str,float]
    evidence_refs: list[dict]
    counterexamples: list[str] = Field(default_factory=list)
    review: dict = Field(default_factory=lambda: {'status':'candidate'})


class Playbooks:
    def __init__(self,service):
        self.service,self.store=service,service.store

    def save(self,value):
        book=Playbook.model_validate(value)
        if book.review.get('status')=='reviewed':
            raise ValueError('Publish a candidate then record an explicit review event')
        with self.store.connect() as db:
            db.execute('INSERT INTO playbooks VALUES(?,?,?)',(book.id,book.version,book.model_dump_json()))
        return book.model_dump(mode='json')

    def read(self,identifier,version=None):
        with self.store.connect() as db:
            row=db.execute('SELECT body FROM playbooks WHERE playbook_id=? '+('AND version=? ' if version else '')+'ORDER BY version DESC LIMIT 1',
                           (identifier,version) if version else (identifier,)).fetchone()
        if row is None:raise KeyError(identifier)
        return Playbook.model_validate_json(row[0])

    def recall(self, query, *, max_tokens):
        from ..agent.token_meter import TokenMeter
        from ..evidence import EvidenceResolver
        from .cards import study_project
        project = query.project_id or query.conditions.get('project_id') or study_project(self.store.workspace, query.study_id)
        conditions = {**query.conditions, 'project_id':project}
        with self.store.connect() as db:
            rows = db.execute('SELECT p.body FROM playbooks p WHERE version=(SELECT MAX(version) FROM playbooks WHERE playbook_id=p.playbook_id)').fetchall()
        books = [Playbook.model_validate_json(r[0]) for r in rows]
        books.sort(key=lambda b: (-sum(t in b.title.casefold() for t in query.query.casefold().split()), b.id))
        selected, used = [], 0
        resolver = EvidenceResolver(self.service, query.study_id, project_id=project, session_id=query.session_id, allowed_classes=query.allowed_classes)
        for book in books:
            if any(v != '*' and k in conditions and conditions[k] != v for k,v in book.scope.items()):
                continue
            if any(resolver.resolve(r,limit=1)['status'] != 'resolved' for r in book.evidence_refs):
                continue
            value = {'id':book.id, 'title':book.title, 'version':book.version,
                     'scope':book.scope, 'review':book.review.get('status'),
                     'reference':{'kind':'playbook','id':book.id,'version':book.version}, 'read_tool':'read_playbook'}
            size = TokenMeter().count(value)
            if used + size <= max_tokens:
                selected.append(value)
                used += size
            if len(selected) == 2:
                break
        return selected

    def review(self,identifier,actor,*,version=None,reason):
        if not actor.strip() or not reason.strip():raise ValueError('Review requires an actor and rationale')
        book=self.read(identifier,version)
        approved=book.model_copy(deep=True)
        approved.version+=1
        approved.review={'status':'reviewed','actor':actor,'reason':reason,'source_version':book.version,'at':time.time()}
        with self.store.connect() as db:
            db.execute('INSERT INTO playbooks VALUES(?,?,?)',(approved.id,approved.version,approved.model_dump_json()))
            commit_event(db,f'playbook:{book.id}:{approved.version}','playbook.reviewed',{'playbook':approved.model_dump(mode='json')})
        return approved.model_dump(mode='json')

    @staticmethod
    def expand(value,variables):
        if isinstance(value,str) and value.startswith('${') and value.endswith('}'):
            return variables[value[2:-1]]
        if isinstance(value,dict):return {k:Playbooks.expand(v,variables) for k,v in value.items()}
        if isinstance(value,list):return [Playbooks.expand(v,variables) for v in value]
        return value

    def dry_run(self,study_id,identifier,*,version=None,variables=None):
        from .cards import conditions_for_study
        from ..agent.registry import research_registry
        from ..agent.session import SessionStore
        from ..evidence import EvidenceResolver
        book=self.read(identifier,version)
        actual=conditions_for_study(self.store.spec(study_id),self.service.settings)
        mismatch={k:{'expected':v,'actual':actual.get(k)} for k,v in {**book.scope,**book.preconditions}.items() if actual.get(k)!=v and v!='*'}
        if mismatch:raise ValueError('Playbook preconditions do not match: '+json.dumps(mismatch))
        for ref in book.evidence_refs:
            source_study=study_id
            if ref['kind']=='run':source_study=self.store.job(ref['id'])['study_id']
            EvidenceResolver(self.service,source_study).require([ref])
        from ..projects import resolve_session
        registry=research_registry(self.service,study_id,SessionStore(self.store.workspace),resolve_session(self.service.settings,study_id),read_only=False).snapshot()
        steps=[]
        for step in book.steps:
            if step.tool=='execute_playbook':raise ValueError('A Playbook expands direct tools, not nested Playbook execution')
            if step.tool not in registry:raise ValueError('Unregistered playbook tool: '+step.tool)
            arguments=self.expand(step.arguments,variables or {})
            registry[step.tool].prepare(arguments)
            steps.append({**step.model_dump(mode='json'),'arguments':arguments,'effect':registry[step.tool].effect})
        positions={step.id:index for index,step in enumerate(book.steps)}
        if len(positions)!=len(book.steps):raise ValueError('Playbook step IDs must be unique')
        for rule in [*book.branches, *(r for r in book.stop_rules if isinstance(r,dict))]:
            if rule['after_step'] not in positions:raise ValueError('Rule references an unknown step')
            if rule.get('goto') and positions.get(rule['goto'],-1)<=positions[rule['after_step']]:
                raise ValueError('Playbook branches must point forward; repeats require a new execution')
        return {'playbook_id':book.id,'version':book.version,'steps':steps,'cost':book.cost_profile,'review':book.review,
                'expected_observations':book.expected_observations,'stop_rules':book.stop_rules,'branches':book.branches}

    async def execute(self,study_id,identifier,execution_id,*,version=None,variables=None):
        from ..agent.registry import research_registry
        from ..agent.session import SessionStore
        from ..models import TERMINAL
        plan=self.dry_run(study_id,identifier,version=version,variables=variables)
        if plan['review'].get('status')!='reviewed':raise ValueError('Playbook execution requires an explicitly reviewed version')
        with self.store.connect() as db:
            db.execute('INSERT OR IGNORE INTO playbook_executions VALUES(?,?,?,?,?,?,?,?)',
                (execution_id,study_id,identifier,plan['version'],0,'running','[]',json.dumps(variables or {})))
            row=dict(db.execute('SELECT * FROM playbook_executions WHERE execution_id=?',(execution_id,)).fetchone())
        if (row['study_id'],row['playbook_id'],row['version'])!=(study_id,identifier,plan['version']) or json.loads(row['variables'])!=(variables or {}):
            raise ValueError('Execution identity already binds another procedure or inputs')
        results=json.loads(row['results'])
        if row['status'] in {'completed','stopped'}:return {**row,'results':results}
        if results and results[-1].get('run_id') and self.service.get(results[-1]['run_id'])['status'] not in TERMINAL:
            return {**row,'status':'waiting_for_experiment'}
        from ..projects import resolve_session
        from ..action_policy import ActionPolicy
        from ..agent.messages import ToolCall
        sid=resolve_session(self.service.settings,study_id)
        gate=ActionPolicy(self.service,sid,self.service.settings.model_copy(update={'active_study_id':study_id}))
        registry=research_registry(self.service,study_id,SessionStore(self.store.workspace),sid,read_only=False).snapshot()
        index=row['next_step']
        while index<len(plan['steps']):
            state=self.store.state(study_id)
            if state.paused:return {**row,'status':'paused'}
            step=plan['steps'][index]
            tool=registry[step['tool']]
            arguments=tool.prepare(step['arguments']);intent=f'playbook:{execution_id}:{index}'
            permit=await gate.authorize({'call':ToolCall(step['id'],step['tool'],arguments),'args':arguments,'spec':tool,'intent':intent},None)
            if permit['status']!='allow':
                with self.store.connect() as db:db.execute('UPDATE playbook_executions SET status=? WHERE execution_id=?',('waiting_approval' if permit['status']=='ask' else 'denied',execution_id))
                return {'execution_id':execution_id,'status':'waiting_approval' if permit['status']=='ask' else 'denied','approval_id':permit.get('approval_id'),'reason':permit.get('reason')}
            value=await tool.execute(arguments)
            gate.complete(intent,True)
            results.append(value)
            status='waiting_for_experiment' if tool.mutates_experiment and isinstance(value,dict) and value.get('job_id') and value.get('status') not in TERMINAL else 'running'
            next_step=index+1
            rules=[*plan['branches'], *(r for r in plan['stop_rules'] if isinstance(r,dict))]
            for rule in rules:
                if rule['after_step']!=step['id']:continue
                observed=value
                for key in rule['path'].split('.'):
                    observed=observed.get(key) if isinstance(observed,dict) else None
                if observed!=rule['equals']:continue
                if rule.get('goto'):
                    next_step=next(i for i,s in enumerate(plan['steps']) if s['id']==rule['goto'])
                else:status='stopped'
                break
            with self.store.connect() as db:
                db.execute('UPDATE playbook_executions SET next_step=?,status=?,results=? WHERE execution_id=?',
                           (next_step,status,json.dumps(results),execution_id))
            if status in {'waiting_for_experiment','stopped'}:return {'execution_id':execution_id,'status':status,'result':value}
            index=next_step
        with self.store.connect() as db:
            db.execute("UPDATE playbook_executions SET status='completed' WHERE execution_id=?",(execution_id,))
        return {'execution_id':execution_id,'status':'completed','results':results,'version':plan['version']}
