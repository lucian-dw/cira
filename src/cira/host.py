"""Public hosts for the project's owned Python agent runtime."""
import asyncio

from pydantic import Field

from .errors import ModelRequestError
from .agent.engine import AgentEngine
from .agent.provider import FakeProvider, create_provider
from .agent.registry import ToolRegistry, research_registry
from .agent.session import SessionStore
from .models import Model


class ResearchPlan(Model):
    plan: list[str] = Field(min_length=1, max_length=12)
    candidates: list[dict] = Field(default_factory=list, max_length=20)


class OwnedHost:
    mode = 'owned-api'

    def __init__(self, settings, *, read_only=True, provider=None, ssh_commands=False):
        self.settings, self.read_only, self.provider = settings, read_only, provider
        self.ssh_commands = ssh_commands
        self.last_result = None

    def prepare_engine(self, service, study_id, **kwargs):
        """Validate data egress and assemble the scoped provider + tool registry for one turn."""
        from .projects import Projects, resolve_session
        sessions = SessionStore(self.settings.workspace)
        sid = resolve_session(self.settings, study_id, kwargs.get('session_id'))
        projects = Projects(self.settings)
        session = projects.session(sid)
        if not kwargs.get('frozen_settings'):
            from .agent.provider_capabilities import session_settings
            self.settings, _, _ = session_settings(self.settings, session)
        self.settings.active_study_id = study_id
        provider = self.provider or create_provider(self.settings)
        if provider.provider not in {'simulated', 'external'}:
            if projects.project(session['project_id']).data_class not in self.settings.model_external_classes:
                raise PermissionError('Project data is not approved for this model endpoint')
        if provider.provider not in {'simulated', 'external'} and study_id:
            from .provenance import read_contract
            if read_contract(service.store, study_id).get('data_class', 'synthetic_public') not in self.settings.model_external_classes:
                raise PermissionError('Study data is not approved for this model endpoint')
        provider.session_id = sid
        provider.request_role = kwargs.get('request_role', 'main')
        provider.output_schema = kwargs.get('output_schema')
        provider.extra_system = kwargs.get('extra_system', '')
        provider.context_start_seq = kwargs.get('context_start_seq', 0)
        from .agent.workspace_tools import workspace_registry
        registry = workspace_registry(service, sid, task_id=kwargs.get('task_id'), study_id=study_id)
        if self.read_only:
            registry = ToolRegistry(tool for tool in registry.snapshot().values()
                                    if tool.read_only and not study_id)
        if study_id:
            research = research_registry(service, study_id, sessions, sid, read_only=self.read_only,
                                         ssh_commands=self.ssh_commands)
            from .policy import current_approval
            approval = current_approval(service.store, study_id)
            for tool in research.snapshot().values():
                if (
                    not approval or not approval.allowed_tools or tool.name in approval.allowed_tools
                ):
                    registry.register(tool)
        if kwargs.get('read_tools_only'):
            analysis_pack = {'describe_algorithm', 'compare_experiments', 'read_evidence', 'inspect_diagnostics', 'read_context_artifact'}
            registry = ToolRegistry((tool for tool in registry.snapshot().values() if tool.read_only and tool.name in analysis_pack), progressive=False)
        if kwargs.get('tool_names') is not None:
            names = set(kwargs['tool_names'])
            registry = ToolRegistry((tool for tool in registry.snapshot().values() if tool.name in names), progressive=False)
        engine = AgentEngine(self.settings, sessions, registry, provider)
        return sessions, sid, engine

    async def aturn(self, service, study_id, instruction, **kwargs):
        _, sid, engine = self.prepare_engine(service, study_id, **kwargs)
        self.last_result = await engine.run(service, study_id, instruction, session_id=sid, on_text=kwargs.get('on_text'), on_event=kwargs.get('on_event'), on_turn_start=kwargs.get('on_turn_start'), resume=kwargs.get('resume', False), inbox_id=kwargs.get('inbox_id'), images=kwargs.get('images'))
        return self.last_result.text

    def turn(self, service, study_id, instruction, **kwargs):
        async def run():
            from .agent.client_pool import ClientPool
            try:
                return await self.aturn(service, study_id, instruction, **kwargs)
            finally:
                await ClientPool.close()
        return asyncio.run(run())

    def plan(self, service, study_id):
        response = self.turn(service, study_id, 'Inspect case, algorithm, and relevant evidence with research tools. Return only JSON with keys "plan" (short string list) and "candidates" (parameter dictionaries within approved space). Do not submit experiments. Ask for clarification when required facts are missing.')
        if self.last_result.finish_reason != 'completed':
            if self.last_result.error:
                raise ModelRequestError(self.last_result.error)
            raise RuntimeError(f'Owned turn ended with {self.last_result.finish_reason}: {response}')
        return ResearchPlan.model_validate_json(response).model_dump()


class FakeHost(OwnedHost):
    mode = 'fake-model'

    def __init__(self, settings=None, *, read_only=True):
        self.settings, self.read_only, self.provider, self.last_result = settings, read_only, None, None
        self.ssh_commands = False

    async def aturn(self, service, study_id, instruction, **kwargs):
        self.settings = self.settings or service.settings
        self.provider = FakeProvider(service.store.spec(study_id).candidates)
        return await super().aturn(service, study_id, instruction, **kwargs)
