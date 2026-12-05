"""Installation receipts and source/runtime reuse at the product boundary."""

import json
import subprocess
import sys
import time

import pytest
from starlette.testclient import TestClient

from cira import libraries as module, library_installer
from cira.config import Settings, write_json
from cira.desktop import create_app
from cira.host_jobs import HostJobs
from cira.libraries import Libraries


@pytest.fixture
def libraries(tmp_path):
    write_json(
        tmp_path / "config.json",
        {"workspace": "workspace", "knowledge_root": "knowledge", "data_root": "data"},
    )
    return Libraries(Settings.load(tmp_path / "config.json"))


def test_source_updates_reuse_existing_runtime_without_dependency_install(
    libraries, monkeypatch
):
    libraries.records.put(
        "binding",
        "ct",
        {
            "library_id": "ct",
            "source_path": "/sources/ct-old",
            "source_checkout": "/checkout/ct",
            "python_executable": "/envs/ct/bin/python",
            "status": "ready",
            "profile": "base",
        },
    )
    first = libraries.plan("ct")
    catalog = module.seed()
    catalog["libraries"]["ct"]["revision"] = "next-source-version"
    monkeypatch.setattr(module, "seed", lambda: catalog)
    updated = libraries.plan("ct")
    assert first["source_path"] != updated["source_path"]
    assert first["environment_path"] == updated["environment_path"] == "/envs/ct"
    assert updated["environment_mode"] == "reuse"
    assert "install_dependencies" not in updated["operations"]
    new = libraries.plan("ct", environment_mode="new", python_version="3.11")
    assert new["environment_path"] != updated["environment_path"]
    assert "next-source-version" not in new["environment_path"]
    assert (
        "install_dependencies" in new["operations"] and new["python_version"] == "3.11"
    )
    assert libraries.binding("ct")["python_executable"] == "/envs/ct/bin/python"


def test_receipts_survive_reopen_and_retry_keeps_the_failed_attempt(
    libraries, monkeypatch
):
    output = "Installing packages\nERROR: Could not find a version that satisfies the requirement sample==2\n"
    result = {
        "status": "running",
        "output": output,
        "log_bytes": len(output),
        "finished_at": time.time(),
    }
    monkeypatch.setattr(HostJobs, "run", lambda *a, **k: result)
    monkeypatch.setattr(HostJobs, "status", lambda *a, **k: result.copy())
    plan = libraries.plan(
        "ct", mode="attach", source_path="/source", python_executable=sys.executable
    )
    libraries.confirm(plan["id"])
    write_json(
        libraries.settings.workspace
        / "install-plans"
        / (plan["id"] + ".progress.json"),
        {"phase": "install_dependencies", "started_at": time.time() - 160},
    )
    assert libraries.status(plan["id"])["phase"] == "install_dependencies"
    result["status"] = "failed"
    with TestClient(
        create_app(libraries.settings), base_url="http://127.0.0.1"
    ) as client:
        state = client.get("/api/environments/local/capabilities").json()
        failed = state["install_jobs"][0]
        assert (
            failed["status"] == "failed" and failed["phase"] == "install_dependencies"
        )
        assert "sample==2" in failed["error"]
    assert Libraries(libraries.settings).latest_jobs()[0]["error"] == failed["error"]
    result["status"] = "running"
    retry = libraries.retry(plan["id"])
    assert retry["id"] != plan["id"] and retry["status"] == "running"
    assert retry["python_executable"] == plan["python_executable"]
    assert libraries.records.get("install_plan", plan["id"])["status"] == "failed"
    write_json(
        libraries.settings.workspace
        / "install-plans"
        / (retry["id"] + ".binding.json"),
        {
            "library_id": "ct",
            "source_path": "/frozen/ct",
            "source_checkout": "/source",
            "source_revision": "version-a",
            "upstream_revision": "release-a",
            "python_executable": sys.executable,
            "checked_at": time.time(),
            "runtime": {"python_version": "3.12.0", "packages": {}},
        },
    )
    result["status"] = "completed"
    with TestClient(
        create_app(libraries.settings), base_url="http://127.0.0.1"
    ) as client:
        state = client.get("/api/environments/local/capabilities").json()
    assert state["install_jobs"][0]["status"] == "completed"
    assert state["bindings"][0]["status"] == "ready"
    assert state["runtimes"][0]["python_executable"] == sys.executable
    assert state["sources"][0]["source_path"] == "/frozen/ct"


def test_reuse_reports_dependency_conflict_without_mutating_environment(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nrequires-python = ">=3.11"\ndependencies = ["numpy>=9999"]\n'
    )
    with pytest.raises(ValueError, match="numpy.*9999"):
        library_installer.runtime_info(sys.executable, tmp_path, "base")


def test_runtime_mounts_preserve_base_python_alias(tmp_path, monkeypatch):
    capture = library_installer.capture

    def with_alias(argv, **kwargs):
        script = "import sys; sys._base_executable='/runtime/python-current/bin/python3'\n"
        return capture([*argv[:2], script + argv[2]], **kwargs)

    monkeypatch.setattr(library_installer, 'capture', with_alias)
    runtime = library_installer.runtime_info(sys.executable, tmp_path, 'base')
    assert '/runtime/python-current' in runtime['runtime_roots']
    assert sys.base_prefix in runtime['runtime_roots']


def test_gpu_failure_keeps_the_real_stage_and_error(tmp_path, monkeypatch):
    source = tmp_path / "source"
    (source / "inv_framework").mkdir(parents=True)
    (source / "inv_framework/__init__.py").write_text("")
    plan = {
        "mode": "attach",
        "environment_mode": "reuse",
        "python_executable": sys.executable,
        "source_path": str(source),
        "environment_path": str(tmp_path / "env"),
        "library_id": "ct",
        "profile": "base",
        "target_device": "cuda",
    }
    path = tmp_path / "plan.json"
    write_json(path, plan)
    monkeypatch.setattr(sys, "argv", ["installer", str(path)])
    monkeypatch.setattr(
        library_installer, "runtime_info", lambda *args: {"runtime_roots": []}
    )
    monkeypatch.setattr(
        library_installer,
        "run",
        lambda *a, **k: pytest.fail("Reuse must never install dependencies"),
    )

    def capture(argv, **options):
        if "list-solvers" in argv:
            return '[{"name":"fbp"}]'
        raise subprocess.CalledProcessError(
            1, argv, output="RuntimeError: CUDA driver version is insufficient"
        )

    monkeypatch.setattr(library_installer, "capture", capture)
    with pytest.raises(subprocess.CalledProcessError):
        library_installer.main()
    receipt = json.loads(path.with_suffix(".progress.json").read_text())
    assert receipt["phase"] == "check_device"
    assert receipt["error"] == "RuntimeError: CUDA driver version is insufficient"
    assert not path.with_suffix(".binding.json").exists()


def test_usct_install_includes_wust_and_reuses_linked_runtime(libraries):
    first = libraries.plan('usct')
    assert first['install_wust'] and 'install_wust' in first['operations']
    libraries.records.put('binding', 'usct', {
        'library_id': 'usct', 'status': 'ready', 'source_path': '/source',
        'python_executable': '/env/bin/python', 'external_runtime': {
            'runtime_root': '/existing/wust', 'matlab_executable': '/matlab/bin/matlab'}})
    reuse = libraries.plan('usct')
    assert not reuse['install_wust'] and 'install_dependencies' not in reuse['operations']
    assert reuse['external_runtime']['runtime_root'] == '/existing/wust'


def test_fttt_install_includes_neural_runtime_and_dataset_priors(libraries, tmp_path):
    plan = libraries.plan("fttt")
    assert plan["profile"] == "neural"
    assert "install_dependencies" in plan["operations"]
    methods = libraries.discover(library_id="fttt")["algorithms"]
    assert {row["algorithm_id"] for row in methods} == {"dip", "inr", "dps"}

    source = tmp_path / "benchlab"
    (source / "diffusion/weights/example").mkdir(parents=True)
    weights = source / "src/ftttbench/_assets/weights/example"
    weights.mkdir(parents=True)
    (weights / "manifest.json").write_text('{"checkpoint":"prior.pt"}')
    (weights / "prior.pt").write_bytes(b"fixture")
    export, _, _ = library_installer.export_source(source, tmp_path / "exports", "fttt")
    assert not (export / "diffusion").exists()
    frozen = export / weights.relative_to(source)
    assert (frozen / "prior.pt").read_bytes() == b"fixture"
    assert json.loads((frozen / "manifest.json").read_text())["checkpoint"] == "prior.pt"


def test_wave_runtime_checks_protocol_and_reports_missing_paths(tmp_path):
    runtime = tmp_path / 'wust/Runtime/python/wust_runtime.py'
    runtime.parent.mkdir(parents=True)
    runtime.write_text('import json; print(json.dumps({"schema_version":2,"runtime_version":"test-v2"}))')
    plan = {'external_runtime': {'runtime_root': str(runtime.parents[2])}}
    value = library_installer.prepare_wave_runtime(plan, sys.executable, lambda _: None)
    assert value['wust_version'] == 'test-v2'
    plan['external_runtime']['kwave_path'] = str(tmp_path / 'missing')
    with pytest.raises(ValueError, match='kWaveGrid.m'):
        library_installer.prepare_wave_runtime(plan, sys.executable, lambda _: None)
