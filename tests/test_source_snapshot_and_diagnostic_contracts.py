"""Offline regressions for immutable code and honest scientific metadata."""

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from cira.config import Settings, write_json
from cira.library_installer import export_source
from cira.libraries import Libraries, verify_binding_source


def source_tree(tmp_path):
    source = tmp_path / "checkout"
    (source / "inv_framework").mkdir(parents=True)
    (source / "inv_framework/solver.py").write_text("VERSION=1\n", encoding="utf-8")
    (source / "inv_framework/removed.py").write_text("OLD=True\n", encoding="utf-8")
    (source / "scripts").mkdir()
    (source / "scripts/simulate_kwave.py").write_text("# frozen utility\n", encoding="utf-8")
    (source / "pyproject.toml").write_text("# dependency contract\n", encoding="utf-8")
    return source


def test_export_is_content_addressed_and_does_not_rewrite_history(tmp_path):
    source = source_tree(tmp_path)
    destination = tmp_path / "exports"
    old, revision, manifest = export_source(source, destination, "ct")
    original = (old / "inv_framework/solver.py").read_bytes()
    # Nonsemantic timestamp changes do not create new identities.
    os.utime(source / "inv_framework/solver.py", (100, 100))
    same, same_revision, _ = export_source(source, destination, "ct")
    assert (same, same_revision) == (old, revision)
    (source / "inv_framework/solver.py").write_text("VERSION=2\n", encoding="utf-8")
    (source / "inv_framework/removed.py").unlink()
    new, new_revision, _ = export_source(source, destination, "ct")
    assert new != old and new_revision != revision
    assert (old / "inv_framework/solver.py").read_bytes() == original
    assert (old / "inv_framework/removed.py").exists()
    assert not (new / "inv_framework/removed.py").exists()
    assert (new / "scripts/simulate_kwave.py").is_file()
    assert {r["path"] for r in manifest["files"]} >= {"inv_framework/solver.py", "pyproject.toml"}
    assert not list(destination.glob(".snapshot-*"))


def test_snapshot_tampering_is_rejected_not_overwritten(tmp_path):
    source = source_tree(tmp_path)
    old, _, _ = export_source(source, tmp_path / "exports", "ct")
    (old / "inv_framework/solver.py").write_text("tampered\n", encoding="utf-8")
    with pytest.raises(ValueError, match="integrity"):
        export_source(source, tmp_path / "exports", "ct")
    assert (old / "inv_framework/solver.py").read_text(encoding="utf-8") == "tampered\n"


def test_binding_identity_verification_detects_missing_or_changed_content(tmp_path):
    source = source_tree(tmp_path)
    export, revision, manifest = export_source(source, tmp_path / "exports", "ct")
    binding = {"source_path": str(export), "source_revision": revision,
               "source_manifest": {"path": str(export / "source-manifest.json"), "sha256": manifest["sha256"]}}
    assert verify_binding_source(binding)["sha256"] == manifest["sha256"]
    assert verify_binding_source({"source_path": "legacy"}) is None
    with pytest.raises(ValueError, match="identity"):
        verify_binding_source({**binding, "source_revision": "unrelated"})
    (export / "scripts/simulate_kwave.py").unlink()
    with pytest.raises(ValueError, match="integrity"):
        verify_binding_source(binding)


def test_snapshot_rejects_external_symlink(tmp_path):
    source = source_tree(tmp_path)
    outside = tmp_path / "unapproved.py"
    outside.write_text("outside=True", encoding="utf-8")
    (source / "inv_framework/external.py").symlink_to(outside)
    with pytest.raises(ValueError, match="unsafe symlink"):
        export_source(source, tmp_path / "exports", "ct")


def test_installer_discovers_snapshot_not_mutable_checkout(tmp_path, monkeypatch):
    from cira import library_installer, capability_catalog

    source = source_tree(tmp_path)
    dependencies = tmp_path / 'approved-dependencies'
    dependencies.mkdir()
    monkeypatch.setenv('PYTHONPATH', str(dependencies))
    monkeypatch.setenv('OPENAI_API_KEY', 'fixture-must-not-reach-numerical-discovery')
    plan = {"mode": "attach", "python_executable": sys.executable,
            "source_path": str(source), "environment_path": str(tmp_path / "envs/ct/base"),
            "library_id": "ct", "repository_url": "fixture://offline",
            "adapter_id": "fixture", "profile": "base"}
    path = tmp_path / "install.json"
    write_json(path, plan)
    calls = []

    def output(argv, **kwargs):
        if "list-solvers" in argv:
            calls.append(kwargs)
            return '[{"name":"fbp","geometry_types":["parallel_2d"]}]'
        if "importlib.metadata" in str(argv):
            return json.dumps({"python_version": "3.12.0", "runtime_roots": [sys.prefix, sys.base_prefix], "packages": {}})
        return json.dumps([sys.prefix, sys.base_prefix])

    def generate(binding, **kwargs):
        assert Path(binding["source_path"]) != source
        assert Path(binding["source_path"], "inv_framework/solver.py").read_text() == "VERSION=1\n"
        return {"id": capability_catalog.snapshot_id(binding), "provider_id": "ct",
                "source_revision": binding["source_revision"], "adapter_version": capability_catalog.ADAPTER_VERSION,
                "algorithms": [{"library_id": "ct", "algorithm_id": "fbp", "variant": "parallel_2d",
                                "config_schema": {"type": "object"}, "default_parameters": {}}]}

    monkeypatch.setattr(capability_catalog, "generate", generate)
    monkeypatch.setattr(sys, "argv", ["fixture", str(path)])
    monkeypatch.setattr(library_installer.subprocess, "check_output", output)
    monkeypatch.setattr(library_installer.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=1, stderr="CUDA not probed"))
    library_installer.main()
    binding = json.loads(path.with_suffix(".binding.json").read_text(encoding="utf-8"))
    assert binding["source_revision"].startswith("sha256-")
    assert binding["upstream_revision"] == "local-source"
    assert binding["source_manifest"]["sha256"] == binding["source_revision"][7:]
    assert calls[0]["env"]["PYTHONPATH"].split(os.pathsep) == [binding["source_path"], str(dependencies)]
    assert "OPENAI_API_KEY" not in calls[0]["env"]
    assert str(calls[0]["cwd"]) == binding["source_path"]


def test_catalog_matches_native_variant_without_claiming_runtime_acceptance(tmp_path):
    path = tmp_path / "config.json"
    write_json(path, {"workspace": "state", "data_root": "data", "knowledge_root": "knowledge"})
    libraries = Libraries(Settings.load(path))
    libraries.records.put("binding", "ct", {
        "library_id": "ct", "source_path": "fixture", "python_executable": sys.executable,
        "status": "ready", "checked_at": 123,
        "algorithms": [{"algorithm_id": "fbp", "geometry_types": ["other_variant"]},
                       {"algorithm_id": "sirt", "geometry_types": ["parallel_2d"]}]})
    rows = {r["algorithm_id"]: r for r in libraries.catalog(library_id="ct")
            if r["variant"] == "parallel_2d"}
    assert rows["fbp"]["native_algorithm_found"]
    assert not rows["fbp"]["native_variant_found"]
    assert rows["fbp"]["readiness"] == "configured_unverified"
    assert rows["fbp"]["verification_level"] == "catalog"
    assert rows["sirt"]["native_variant_found"]
    assert rows["sirt"]["verification_level"] == "discovered"
    assert rows["sirt"]["readiness"] != "ready"
    assert rows["sirt"]["checked_at"] == 123
    assert "numerical_runtime_not_verified" in rows["sirt"]["blockers"]
    assert not rows["cgls"]["native_algorithm_found"]
    assert rows["cgls"]["source"] == "release_index"


def test_ct_panels_do_not_fabricate_metres_or_seconds(tmp_path):
    from cira.diagnostics.panels import panels
    from cira.diagnostics.service import diagnostic_geometry

    run = SimpleNamespace(backend="ct", evaluation=SimpleNamespace(units="dB"),
                          inputs={"problem": {"unknown": {"units": "normalized"},
                                              "observation": {"domain": "line_integral"}}})
    geometry = diagnostic_geometry(run, SimpleNamespace())
    result = panels(np.arange(64).reshape(8, 8), output=tmp_path, **geometry)
    meta = json.loads(Path(result["panels"]).read_text(encoding="utf-8"))
    assert meta["spatial"]["units"] == "normalized"  # Not the metric's dB.
    assert meta["spatial"]["coordinate_units"] == "pixel"
    assert "spacing_m" not in meta["spatial"] and "x_m" not in meta["profile"]
    assert meta["spectrum"]["units"] == "cycles/pixel"
    assert meta["residual"]["units"] == "dimensionless"
    assert meta["residual"]["axes"] == ["angle", "detector"]


def test_usct_declared_grid_is_preserved_for_non_ray_images(tmp_path):
    import h5py
    from cira.diagnostics.service import diagnostic_geometry

    with h5py.File(tmp_path / "case.h5", "w") as handle:
        grid = handle.create_group("grid")
        grid.attrs["spacing_m"] = [.002, .003]
        grid.attrs["origin_m"] = [-.1, -.2]
    run = SimpleNamespace(backend="usct", evaluation=SimpleNamespace(units="dB"),
                          inputs={"source": "case.h5", "problem": {
                              "unknown": {"units": "m/s"}, "observation": {"domain": "frequency"}}})
    geometry = diagnostic_geometry(run, SimpleNamespace(data_root=tmp_path))
    assert geometry["units"] == "m/s"
    assert geometry["spacing"] == (.002, .003)
    assert geometry["coordinate_units"] == "m"
    assert geometry["residual_units"] == "unknown"


def test_numeric_view_uses_descriptor_units_and_legacy_is_readable(tmp_path, monkeypatch):
    from cira.diagnostics import views

    metadata = {"protocol": {"region": "full_image"}, "schema_version": "irh.panels.v2", "spatial": {
        "spacing": [1, 1], "origin": [0, 0], "coordinate_units": "pixel", "units": "normalized"},
        "residual": {"units": "dimensionless"}}
    monkeypatch.setattr(views, "arrays", lambda *a: ({"image": np.ones((4, 4)), "residual": np.ones((4, 4))}, metadata))
    service = SimpleNamespace(store=SimpleNamespace(spec=lambda *a: SimpleNamespace(
        evaluation=SimpleNamespace(model_dump=lambda **kw: {}))))
    result = views.view(service, "study", {"run_id": "run"})
    assert result["coordinate_units"] == "pixel" and result["units"] == "normalized"
    residual = views.view(service, "study", {"run_id": "run", "field": "residual"})
    assert residual["coordinate_units"] == "channel" and residual["units"] == "dimensionless"
    metadata["spatial"] = {"spacing_m": [.1, .1], "origin_m": [0, 0], "units": "m/s"}
    assert views.view(service, "study", {"run_id": "run"})["coordinate_units"] == "m"


def test_profile_accepts_physical_pixel_centers_with_roundoff(monkeypatch):
    from cira.diagnostics import views

    origin, spacing = -.1127109375, .0025046875
    image = np.tile(np.arange(90, dtype=float), (90, 1))
    metadata = {"spatial": {"origin": [origin, origin], "spacing": [spacing, spacing], "units": "m/s"}}
    monkeypatch.setattr(views, "arrays", lambda *args: ({"image": image}, metadata))
    spec = {"run_id": "run", "start": [origin + .5 * spacing, 0],
            "end": [origin + 89.5 * spacing, 0], "samples": 90}
    result = views.view(None, "study", spec)
    np.testing.assert_allclose(result["values"], np.arange(90), atol=1e-10)
    with pytest.raises(ValueError, match="outside pixel-center bounds"):
        views.view(None, "study", {**spec, "start": [origin, 0]})
