"""Small, versioned roles; project instructions are loaded only after trust."""

from importlib.resources import files
from pathlib import Path
import hashlib

from ..branding import render_persona


def load(role="cira-core"):
    source = files("cira") / "resources" / "prompts" / (role + ".zh.md")
    return render_persona(source.read_text(encoding="utf-8"))


def project_instructions(project, path=None):
    if not project.trusted or project.executor_id != "local":
        return []
    root = Path(project.root_uri).resolve()
    target = Path(path).resolve() if path else root
    if not target.is_relative_to(root):
        raise PermissionError("Instruction scope is outside project")
    folder = target if target.is_dir() else target.parent
    directories = [
        root,
        *[p for p in reversed(folder.parents) if p != root and p.is_relative_to(root)],
    ]
    if folder not in directories:
        directories.append(folder)
    result = []
    for directory in directories:
        source = directory / "AGENTS.md"
        if source.is_file() and source.resolve().is_relative_to(root):
            content = source.read_bytes()
            result.append(
                {
                    "path": str(source.relative_to(root)),
                    "scope": str(directory.relative_to(root)),
                    "version": {"sha256": hashlib.sha256(content).hexdigest(), "bytes": len(content)},
                    "text": content.decode("utf-8")[:16000],
                }
            )
    return result
