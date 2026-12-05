from pathlib import Path
import sys
import zipfile

import pytest

from cira import deployment_payload


def test_payload_is_installable_source_without_workspace_or_credentials(tmp_path):
    root = tmp_path / "checkout"
    files = {
        "pyproject.toml": '[project]\nname = "fixture"\nversion = "1.0"\n',
        "src/cira/__init__.py": "",
        "src/cira/web/app/index.html": "<html></html>",
        "knowledge/seed.json": "{}",
        "workspace/provider-secrets.json": "secret",
        "knowledge/.env": "secret",
        "knowledge/keys/private": "secret",
        "src/cira/__pycache__/native.pyc": "cache",
        "src/cira/resources/private.pem": "secret",
        "src/cira/resources/server-payload.zip": "old nested payload",
    }
    for name, contents in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents)
    try:
        (root / "knowledge/leaked.json").symlink_to(root / "workspace/provider-secrets.json")
    except OSError:
        pass  # Non-developer Windows accounts may lack symlink privileges.
    payload = deployment_payload.make_server_payload(tmp_path / "server.zip", root)
    with zipfile.ZipFile(payload) as archive:
        assert set(archive.namelist()) == {
            "pyproject.toml", "src/cira/__init__.py",
            "src/cira/web/app/index.html", "knowledge/seed.json",
        }
        assert archive.testzip() is None


def test_frozen_payload_contract(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    with pytest.raises(FileNotFoundError, match="Bundled server deployment"):
        deployment_payload.payload_path()
    payload = tmp_path / "cira_seed/server-payload.zip"
    payload.parent.mkdir()
    payload.write_bytes(b"fixture")
    assert deployment_payload.payload_path() == payload


def test_source_payload_uses_requested_writable_cache(tmp_path):
    payload = deployment_payload.payload_path(tmp_path / "support/deployment")
    assert payload == tmp_path / "support/deployment/server-payload.zip"
    with zipfile.ZipFile(payload) as archive:
        assert "src/cira/cli.py" in archive.namelist()
        assert "pyproject.toml" in archive.namelist()
        assert not any("__pycache__" in name for name in archive.namelist())
