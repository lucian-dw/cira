"""A discussion opts into a real Study; drafting never grants research authority."""

from .agent.registry import ToolSpec, Empty
from .models import Model, StudySpec


class DraftArgs(Model):
    spec: StudySpec


def register_studies(service, workspace, registry):
    from .backends.registry import registry as backends
    from .benchmarks import study_contract
    from .provenance import save_contract

    def catalog():
        from .libraries import Libraries
        return {
            "backends": backends.describe(service.settings),
            "algorithm_domains": Libraries(service.settings).discover()["domains"],
            "algorithm_discovery_tool": "discover_algorithms",
            "cases": [
                {
                    "case_id": key,
                    "problem": v.get("problem"),
                    "evaluation": v.get("evaluation"),
                }
                for key, v in service.settings.cases.items()
            ],
        }

    registry.register(
        ToolSpec(
            "list_capabilities",
            "Read installed scientific backends and configured case metadata.",
            Empty.model_json_schema,
            catalog,
            input_model=Empty,
            deferred=True,
            group="studies",
        )
    )

    def draft(spec):
        spec = StudySpec.model_validate(spec)
        backends.get(spec.backend)
        spec.policy.enabled = False
        spec.policy.approved_by = "pending user review"
        service.store.create_study(spec)
        save_contract(
            service.store,
            study_contract(
                spec,
                service.settings,
                "draft; user approval required",
                spec.research_intent,
            ),
        )
        workspace.projects.bind_study(
            workspace.sid,
            spec.study_id,
            workspace.task_id,
        )
        return {
            "study_id": spec.study_id,
            "status": "awaiting_study_approval",
            "policy": spec.policy.model_dump(mode="json"),
        }

    registry.register(
        ToolSpec(
            "draft_study",
            "Save an unapproved scientific study draft for user review; never submits a run.",
            DraftArgs.model_json_schema,
            draft,
            False,
            False,
            DraftArgs,
            action=lambda _: {"risk": "R1"},
            deferred=True,
            group="studies",
        )
    )
