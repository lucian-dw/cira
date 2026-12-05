"""One tool catalog for direct execution and the MCP export layer."""
import asyncio
import inspect
import json
from dataclasses import dataclass
from functools import cached_property
from typing import Any, Callable

from pydantic import Field

from ..models import Clarification, Model, RunProposal
from ..research_contracts import EvidenceRef
from .context import Artifacts


class Empty(Model):
    pass


class ProposalArgs(Model):
    proposal: RunProposal


class RunArgs(Model):
    run_id: str


class RunsArgs(Model):
    run_ids: list[str] = Field(min_length=1, max_length=20)


class DiagnosticArgs(RunsArgs):
    selection: dict[str, int] = Field(default_factory=dict)


class ReadArgs(RunArgs):
    name: str
    limit: int = Field(default=8000, ge=1, le=16000)
    offset: int = Field(default=0, ge=0)


class ArtifactArgs(Model):
    artifact_id: str
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=4000, ge=1, le=16000)


class EvidenceArgs(Model):
    reference: EvidenceRef
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=4000, ge=1, le=16000)


class HistoryArgs(Model):
    start_seq: int = Field(default=0, ge=0)
    limit: int = Field(default=10, ge=1, le=30)


class SearchArgs(Model):
    query: str = ''
    conditions: dict[str, str] | None = None


class ClarifyArgs(Model):
    questions: list[Clarification] = Field(min_length=1, max_length=3)


class MemoryReadArgs(Model):
    card_id: str
    version: int | None = Field(default=None, ge=1)


class SourceReadArgs(Model):
    source_id: str
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=4000, ge=1, le=16000)


class AttachmentReadArgs(Model):
    attachment_id: str
    dataset: str | None = Field(default=None, description="HDF5/MAT v7.3 variable for a bounded array preview; omit to list variables.")
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=4000, ge=1, le=16000)


class ContextHistoryArgs(Model):
    seq: int = Field(ge=1)
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=4000, ge=1, le=16000)


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict | Callable[[], dict]
    handler: Callable
    read_only: bool = True
    mutates_experiment: bool = False
    input_model: type[Model] | None = None
    admission: Callable | None = None
    action: Callable | None = None
    deferred: bool = False
    group: str = 'general'
    allow_early_read: bool = True

    @cached_property
    def schema(self):
        """Materialize a native schema only when a caller needs the contract."""
        return self.parameters() if callable(self.parameters) else self.parameters

    @property
    def effect(self):
        return 'read' if self.read_only else 'experiment' if self.mutates_experiment else 'state'

    def wire(self):
        return {'type': 'function', 'function': {'name': self.name, 'description': self.description, 'parameters': self.schema}}

    def prepare(self, arguments):
        value = json.loads(arguments) if isinstance(arguments, str) else arguments
        if not isinstance(value, dict):
            raise ValueError('Tool arguments must be a JSON object')
        if self.input_model:
            value = self.input_model.model_validate(value).model_dump(mode='json')
        else:
            from jsonschema import validate
            validate(value, self.schema)
        return value

    async def execute(self, value, *, on_outcome=None):
        # Admission uses normalized final parameters and live service policy.
        if self.admission:
            self.admission(value)
        if inspect.iscoroutinefunction(self.handler):
            return await self.handler(**value)
        def invoke():
            try:
                result = self.handler(**value)
            except Exception as exc:
                if on_outcome:
                    on_outcome(None, exc)
                raise
            if on_outcome:
                on_outcome(result, None)
            return result
        return await asyncio.to_thread(invoke)


class DiscoverToolsArgs(Model):
    group: str | None = Field(default=None, description="Omit for capability groups; use a returned group to list tools.")
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=12, ge=1, le=20)


class LoadToolsArgs(Model):
    names: list[str] = Field(min_length=1, max_length=20, description="Exact tool names from discover_tools. Their schemas become available on the next model request.")


class ToolRegistry:
    def __init__(self, specs=(), *, progressive=True):
        self.progressive = progressive
        self._specs = {spec.name: spec for spec in specs}

    def register(self, spec):
        self._specs[spec.name] = spec

    def snapshot(self):
        """Complete scoped bindings for direct execution and standard MCP clients."""
        return dict(self._specs)

    def provider_snapshot(self, sessions, session_id):
        """Expose a stable core, then append explicitly loaded schemas in order.

        Disclosure is not authorization: the owning registry and each tool's live
        admission/action policy still determine which operations may execute.
        """
        specs = self.snapshot()
        if not self.progressive or not any(spec.deferred for spec in specs.values()):
            return {name: specs[name] for name in sorted(specs)}
        if {'discover_tools', 'load_tools'} & specs.keys():
            raise ValueError('discover_tools and load_tools are reserved discovery tools')

        def discover(group=None, offset=0, limit=12):
            groups = sorted({spec.group for spec in specs.values()})
            if group is None:
                descriptions = {
                    'science': 'Native algorithm contracts, dataset registration, experiment cards and workflow results.',
                    'workspace': 'Project files, commands, SSH jobs and candidate code.',
                    'studies': 'Create, authorize and inspect research studies.',
                    'research': 'Execute, evaluate and compare runs in the current study.',
                    'knowledge': 'Project memory, research agreements, conversation history, sources and playbooks.',
                }
                return {'groups': [{'group': value, 'count': sum(spec.group == value for spec in specs.values()),
                                    'description': descriptions.get(value, value)}
                                   for value in groups],
                        'next': 'Select the relevant group, then batch load_tools with the names needed for this task.'}
            if group not in groups:
                raise ValueError(f'Unknown tool group {group!r}. Available: {", ".join(groups)}')
            names = sorted(name for name, spec in specs.items() if spec.group == group)
            page = names[offset:offset + limit]
            loaded = set(sessions.loaded_tools(session_id))
            return {'group': group, 'tools': [
                {'name': name, 'description': specs[name].description,
                 'effect': specs[name].effect, 'loaded': not specs[name].deferred or name in loaded}
                for name in page],
                'next_offset': offset + len(page) if offset + len(page) < len(names) else None}

        def load(names):
            names = sorted(set(names))
            missing = set(names) - specs.keys()
            if missing:
                raise ValueError('Tools are unavailable in this scope: ' + ', '.join(sorted(missing)))
            sessions.load_tools(session_id, [name for name in names if specs[name].deferred])
            return {'loaded': names, 'next': 'The requested schemas are available on the next model request. Loading grants no execution permission.'}

        active = {name: specs[name] for name in sorted(specs) if not specs[name].deferred}
        active['discover_tools'] = ToolSpec(
            'discover_tools', 'Browse capability groups, then compact tool descriptions. No full schemas are returned. Use load_tools to expose selected contracts.',
            DiscoverToolsArgs.model_json_schema, discover, input_model=DiscoverToolsArgs,
        )
        active['load_tools'] = ToolSpec(
            'load_tools', 'Load exact tool schemas for subsequent model requests. Does not execute tools or grant permission; available names come from discover_tools.',
            LoadToolsArgs.model_json_schema, load, read_only=False, input_model=LoadToolsArgs,
            action=lambda _: {'risk': 'R0'},  # Persist only after a validated response, without approval.
        )
        for name in sessions.loaded_tools(session_id):
            if name in specs and specs[name].deferred:
                active[name] = specs[name]
        return active


def research_registry(service, study_id, sessions, session_id, *, read_only=True, ssh_commands=False):
    from ..compare import compare, render_diagnostics
    from ..context import build_context
    from ..knowledge.cards import Knowledge
    from ..domain_flows.research import ResearchController

    artifacts = Artifacts(sessions, session_id, study_id)
    registry = ToolRegistry()

    def own(run_id):
        if service.store.job(run_id)['study_id'] != study_id:
            raise ValueError('Run belongs to another study')

    def admit(_):
        spec, state = service.store.spec(study_id), service.store.state(study_id)
        if not spec.policy.enabled:
            raise ValueError('Study permission has been revoked')
        if state.paused:
            raise ValueError('Research is paused')
        if state.plan_stale:
            raise ValueError('Plan is stale; revise and approve before submitting')
        if not state.goal_authorized:
            raise ValueError('Goal execution has not been authorized')

    def add(name, description, model, handler, *, read=True, experiment=False, deferred=True):
        def gate(arguments):
            from ..policy import current_approval
            approval = current_approval(service.store,study_id)
            if approval and approval.allowed_tools and name not in approval.allowed_tools:
                raise ValueError('Tool is outside the study approval: '+name)
            if experiment:
                import time
                if approval and (approval.contract_revision!=service.store.spec(study_id).contract_revision
                                 or approval.expires_at is not None and approval.expires_at<time.time()):
                    raise ValueError('Research approval is stale or expired')
                admit(arguments)
        registry.register(ToolSpec(name, description, model.model_json_schema, handler, read, experiment, model, gate, deferred=deferred, group='research'))

    def get_experiment(run_id):
        own(run_id)
        return service.get(run_id)

    def compare_runs(run_ids):
        for run_id in run_ids:
            own(run_id)
        return compare(service.store, run_ids)

    def render_runs(run_ids, selection=None):
        for run_id in run_ids:
            own(run_id)
        return render_diagnostics(service.store, study_id, run_ids, selection)

    def history(start_seq=0, limit=10):
        from .messages import Message
        with sessions.connect() as db:
            rows = db.execute('SELECT seq,group_id,message FROM agent_messages WHERE session_id=? AND seq>=? ORDER BY seq LIMIT ?', (session_id, start_seq, limit)).fetchall()
        return {'session_id': session_id, 'messages': [{'seq': r['seq'], 'group_id': r['group_id'], 'message': Message.from_dict(json.loads(r['message'])).as_dict()} for r in rows], 'next_seq': rows[-1]['seq']+1 if rows else None}

    async def search(query='', conditions=None):
        from ..knowledge.cards import conditions_for_study
        from ..knowledge.providers import recall, MemoryQuery
        spec = service.store.spec(study_id)
        required = conditions_for_study(spec, service.settings)
        result = await recall(service, MemoryQuery(query=query, study_id=study_id,
            conditions={**(conditions or {}), **required}, max_tokens=service.settings.context_memory_tokens))
        return result['cards']

    def context_history(seq, offset=0, limit=4000):
        from .messages import Message
        with sessions.connect() as db:
            row = db.execute('SELECT message FROM agent_messages WHERE session_id=? AND seq=?', (session_id, seq)).fetchone()
        if row is None:
            raise ValueError('History reference does not belong to this session')
        text = json.dumps(Message.from_dict(json.loads(row[0])).as_dict(), ensure_ascii=False)
        return {'reference': {'kind': 'history', 'id': f'{session_id}:{seq}'}, 'text': text[offset:offset+limit],
                'offset': offset, 'next_offset': min(len(text), offset+limit), 'has_more': offset+limit < len(text)}

    add('inspect_case', 'Inspect public scientific case metadata.', Empty, lambda: service.inspect_case(study_id), deferred=False)
    def describe_algorithm():
        full=service.describe_algorithm(study_id)
        if service.store.spec(study_id).backend=='fake':return full
        names=service.store.spec(study_id).policy.parameters
        result={key:full[key] for key in ('algorithm_id','family','variant','mathematical_model','required_observation_domains','limitations','iteration_unit') if key in full}
        result['parameters']=full.get('approved_parameters', {key:value for key,value in full.get('config_schema',{}).get('properties',{}).items() if key in names})
        result['run_controls']=service.settings.cases[service.store.spec(study_id).case_id].get('run_controls',{})
        result['full_reference']=artifacts.spill(full,threshold=0)
        return result
    add('describe_algorithm', 'Read approved parameters, method scope and fixed run controls; full schema is referenced.', Empty, describe_algorithm, deferred=False)
    add('get_study', 'Read a bounded snapshot of current authoritative study facts.', Empty, lambda: json.loads(build_context(service, study_id)), deferred=False)
    add('validate_experiment', 'Validate a proposed run without submitting it.', ProposalArgs, lambda proposal: service.validate(study_id, RunProposal.model_validate(proposal)))
    add('get_experiment', 'Read one study-owned run and its evaluation evidence.', RunArgs, get_experiment)
    from ..evidence import EvidenceResolver
    add('read_evidence', 'Resolve a versioned source, evaluation revision or approved benchmark arm; includes source status.', EvidenceArgs,
        lambda reference,offset,limit:EvidenceResolver(service,study_id,allowed_classes=service.settings.model_external_classes).resolve(reference,offset=offset,limit=limit))
    from ..diagnostics.service import read_panels
    add('inspect_diagnostics', 'Read five-dimensional scientific observations, metadata and trace samples; unavailable fields stay explicit.', RunArgs,
        lambda run_id:read_panels(service,study_id,run_id))
    add('compare_experiments', 'Compare study runs under the fixed evaluation protocol.', RunsArgs, compare_runs)
    add('read_artifact', 'Read a byte range from a published run artifact, up to 16000 bytes.', ReadArgs, lambda run_id, name, limit, offset: service.read_artifact(study_id, run_id, name, limit, offset))
    add('read_context_artifact', 'Read a character range from a spilled tool output.', ArtifactArgs, lambda **args: artifacts.read(**args, allowed_classes=service.settings.model_external_classes), deferred=False)
    add('read_session_history', 'Read source transcript by sequence after context compaction.', HistoryArgs, history)
    add('read_context_history', 'Read a character range from one source history message.', ContextHistoryArgs, context_history, deferred=False)
    add('search_experience', 'Read condition-matched, source-linked experience cards.', SearchArgs, search)
    def read_memory(card_id,version=None):
        from ..knowledge.cards import study_project
        memory=Knowledge(service.store,service.settings);current=memory.read(card_id);card=memory.read(card_id,version)
        if current['status'] not in {'candidate','reviewed'}:raise ValueError('Memory is inactive; read its revision history as evidence, not current guidance')
        if not memory.allowed_in_project(current,study_project(service.settings.workspace,study_id)):raise PermissionError('Memory is no longer published to this project')
        if card['data_class'] not in service.settings.model_external_classes or not memory.allowed_in_project(card,study_project(service.settings.workspace,study_id)):
            raise PermissionError('Memory is outside this project or model data scope')
        return {**card,'current_version':current['version'],'source_status':'current' if card['version']==current['version'] else 'historical'}
    add('read_memory', 'Read a complete versioned experience card and its provenance.', MemoryReadArgs, read_memory)
    from ..knowledge.sources import SourceLibrary
    from .attachments import AttachmentStore, read_session_attachment
    def read_source(source_id,offset=0,limit=4000):
        result=EvidenceResolver(service,study_id,allowed_classes=service.settings.model_external_classes).resolve({'kind':'source','id':source_id},offset=offset,limit=limit)
        if result['status']!='resolved':raise PermissionError('Source is unavailable: '+str(result.get('reason')))
        return result['value']
    add('read_source', 'Read a bounded range of a registered scientific source document.', SourceReadArgs, read_source)
    add('read_attachment', 'Read document text or inspect NPY/MAT/HDF5 array variables and bounded values. Offsets are characters for text, elements for arrays; use next_offset.', AttachmentReadArgs, lambda **args: read_session_attachment(service.settings, session_id, **args))
    add('request_clarification', 'Save up to three questions for the researcher. Ends this model turn.', ClarifyArgs, lambda questions: ResearchController(service).clarify(study_id, [Clarification.model_validate(q) for q in questions]), read=False)
    if not read_only:
        add('render_diagnostics', 'Compare study images on a shared scale. MRI uses magnitude; optionally select batch/channel/z indices.', DiagnosticArgs, render_runs, read=False)
        def submit(proposal):
            with sessions.connect() as db:
                turn = db.execute('SELECT active_turn FROM agent_sessions WHERE session_id=?', (session_id,)).fetchone()
            return service.submit(study_id, RunProposal.model_validate(proposal), session_id=session_id, turn_id=turn[0] if turn else None)
        add('submit_experiment', 'Submit a stable run_id within the approved plan and current budgets; returns immediately.', ProposalArgs, submit, read=False, experiment=True)
        def cancel(run_id):
            own(run_id)
            return service.cancel(run_id)
        add('cancel_experiment', 'Request cancellation; only process termination evidence establishes the terminal status.', RunArgs, cancel, read=False)
        add('advance_study', 'Advance one authorized research phase; no waiting for numerical jobs.', Empty, lambda: ResearchController(service).advance(study_id), read=False, experiment=True)
    from .research_tools import register
    register(service,study_id,add,read_only=read_only)
    from ..ssh_jobs import register as register_ssh
    register_ssh(service, study_id, session_id, add, read_only=read_only and not ssh_commands)
    return registry
