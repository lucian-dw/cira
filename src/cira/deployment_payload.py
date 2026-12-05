"""Small, credential-free source payload used to provision a remote server."""
from pathlib import Path
import os
import sys
import tempfile
import tomllib
import zipfile


def distributable(path: Path, root: Path) -> bool:
    """Allow source files, never local state, credentials, or symlink targets."""
    relative = path.relative_to(root)
    forbidden = {"__pycache__", "workspace", "data", "keys", "credentials", "node_modules"}
    if any(part.startswith(".") or part.lower() in forbidden for part in relative.parts):
        return False
    if any(part.endswith(".egg-info") for part in relative.parts):
        return False
    if path.suffix.lower() in {".pyc", ".pyo", ".pem", ".key", ".p12", ".pfx"}:
        return False
    if path.name.lower() in {"id_rsa", "id_ed25519", "provider-secrets.json"}:
        return False
    return path.is_file() and not any(item.is_symlink() for item in [path, *path.parents])


def _source_root() -> Path:
    root = Path(__file__).resolve().parents[2]
    if not (root / "pyproject.toml").is_file() or not (root / "knowledge").is_dir():
        raise FileNotFoundError(
            "The server deployment payload is missing. Use the CIRA native app or "
            "the complete source launch package; an ordinary pip installation does not "
            "include repository knowledge seeds."
        )
    return root


def payload_files(root: Path) -> list[Path]:
    root = root.resolve()
    metadata = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    paths = [root / "pyproject.toml"]
    for key in ("readme", "license"):
        value = metadata.get("project", {}).get(key)
        name = value if isinstance(value, str) and key == "readme" else (
            value.get("file") if isinstance(value, dict) else None)
        if name:
            path = (root / name).resolve()
            if not path.is_relative_to(root) or not distributable(path, root):
                raise ValueError(f"Unsafe or missing project {key} file: {name}")
            paths.append(path)
    for directory in (root / "src" / "cira", root / "knowledge"):
        if not directory.is_dir():
            raise FileNotFoundError(f"Required deployment source directory is missing: {directory}")
        paths.extend(path for path in directory.rglob("*") if distributable(path, root))
    # Never recursively embed an older payload placed in resources by a wheel builder.
    return sorted(set(path for path in paths if path.name != "server-payload.zip"))


def make_server_payload(output: Path, source_root: Path | None = None) -> Path:
    root = source_root.resolve() if source_root else _source_root()
    output = Path(output).expanduser().resolve()
    files = payload_files(root)
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=output.parent, suffix=".zip", delete=False) as handle:
            temporary = Path(handle.name)
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
            for path in files:
                archive.write(path, path.relative_to(root).as_posix())
        os.replace(temporary, output)
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)
    return output


def payload_path(cache_dir: Path | None = None) -> Path:
    if getattr(sys, "frozen", False):
        payload = Path(sys._MEIPASS) / "cira_seed" / "server-payload.zip"
        if not payload.is_file():
            raise FileNotFoundError(f"Bundled server deployment payload is missing: {payload}")
        return payload
    bundled = os.environ.get("CIRA_BUNDLED_PAYLOAD")
    if bundled:
        payload = Path(bundled)
        if not payload.is_file():
            raise FileNotFoundError(f"Bundled server deployment payload is missing: {payload}")
        return payload
    packaged = Path(__file__).parent / "resources" / "server-payload.zip"
    if packaged.is_file():
        return packaged
    root = _source_root()
    return make_server_payload((cache_dir or root / "build" / "desktop") / "server-payload.zip", root)
