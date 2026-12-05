"""Collaboration preferences never grant execution permissions."""

from pathlib import Path


REVISION = "persona-v2-answer-20261107"
ONBOARDING_COMPLETE = {"ready", "ready_with_pending_capabilities"}
PERSONAS = [
    {
        "id": "guided",
        "name": "科学计算探索者",
        "short": "学习",
        "description": "理解问题，跑通一个可靠基线",
    },
    {
        "id": "researcher",
        "name": "反问题研究者",
        "short": "研究",
        "description": "复现实验、诊断与方法开发",
    },
    {
        "id": "evaluator",
        "name": "应用与选型评估者",
        "short": "选型",
        "description": "比较质量、速度和适用范围",
    },
]


def snapshot(persona_id):
    if persona_id not in {p["id"] for p in PERSONAS}:
        raise ValueError("Unknown collaboration persona")
    root = Path(__file__).parent / "resources/prompts"
    text = (
        (root / "persona-core.zh.md").read_text(encoding="utf-8")
        + "\n\n"
        + (root / f"persona-{persona_id}.zh.md").read_text(encoding="utf-8")
    )
    return {
        "persona_id": persona_id,
        "persona_revision": REVISION,
        "persona_prompt": text,
    }


def preference(settings, changes=None):
    from .scientific_store import Records
    records = Records(settings)
    current = records.get("preferences", "default") or {
        "persona_id": "researcher",
        "language": "zh",
        "primary_environment_id": "local",
    }
    if changes is not None:
        snapshot(changes.get("persona_id", current["persona_id"]))
        current = records.put(
            "preferences",
            "default",
            {
                **current,
                **{
                    k: v
                    for k, v in changes.items()
                    if k in {"persona_id", "language", "primary_environment_id"}
                },
            },
        )
    return {**current, "personas": PERSONAS, "prompt_revision": REVISION}


def onboarding(settings, changes=None):
    from .scientific_store import Records
    records = Records(settings)
    value = records.get("onboarding", "default") or {
        "step": 0,
        "status": "not_started",
        "version": 1,
    }
    if changes is not None:
        if value["status"] in ONBOARDING_COMPLETE and changes.get("status") in {"not_started", "in_progress"}:
            # Revisiting settings does not restart first-run onboarding.
            changes = {**changes, "status": value["status"]}
        if changes.get("status") in ONBOARDING_COMPLETE:
            from .connections import resolve_api_key

            settings.refresh_api()
            ready = (
                bool(records.list("binding"))
                and settings.api_enabled
                and bool(resolve_api_key(settings))
            )
            changes = {
                **changes,
                "status": "ready" if ready else "ready_with_pending_capabilities",
            }
        value = records.put(
            "onboarding",
            "default",
            {**value, **{k: v for k, v in changes.items() if k in {"step", "status"}}},
        )
    return value
