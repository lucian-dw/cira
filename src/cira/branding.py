"""Display branding shared by the web, desktop and agent prompts."""

from importlib.resources import files
import json


DISPLAY_NAME = json.loads(
    files("cira").joinpath("resources", "brand.json").read_text(encoding="utf-8")
)["displayName"]


def render_persona(prompt: str) -> str:
    """Resolve the display name, including snapshots saved before it was configurable."""
    legacy_opening = "你是 Inverse，面向科学计算、反问题与成像研究的协作伙伴。"
    if prompt.startswith(legacy_opening):
        prompt = prompt.replace(legacy_opening, "你是 {{agent_name}}，面向科学计算、反问题与成像研究的协作伙伴。", 1)
    return prompt.replace("{{agent_name}}", DISPLAY_NAME)
