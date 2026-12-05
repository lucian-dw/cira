"""Backend previews reuse font metadata, not inherited desktop secrets."""
from pathlib import Path
from types import SimpleNamespace

from cira.backends.adapters import Benchlab


def test_backend_font_cache_is_scoped_to_workspace(tmp_path, monkeypatch):
    root = tmp_path / 'source'
    (root / 'src/usctbench').mkdir(parents=True)
    (root / 'src/usctbench/cli.py').touch()
    settings = SimpleNamespace(workspace=tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "must-not-be-inherited")
    monkeypatch.setenv("MPLCONFIGDIR", "/unrelated/desktop/cache")
    backend = Benchlab(root, "usct", settings=settings)
    first, second = backend.environment(), backend.environment()
    cache = tmp_path / "cache" / "matplotlib"
    assert first["MPLCONFIGDIR"] == second["MPLCONFIGDIR"] == str(cache)
    assert cache.is_dir()
    assert "OPENAI_API_KEY" not in first
