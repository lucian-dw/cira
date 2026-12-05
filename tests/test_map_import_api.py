import asyncio
import io
from pathlib import Path
import sys
import os

import numpy as np
import pytest
from starlette.requests import Request
from starlette.testclient import TestClient

from cira.config import Settings, write_json
from cira.data_assets import DataAssets
from cira.desktop import create_app
from cira.environments import Environments
from cira.domain_flows.service import DomainFlows, InvalidPlan
from cira.experiments.service import ExperimentService
from cira.libraries import Libraries
from cira.projects import Projects


@pytest.fixture
def maps(tmp_path):
    config = tmp_path / "config.json"
    write_json(config, {"workspace": "workspace", "data_root": "data", "knowledge_root": "knowledge",
                       "execution": "local-trusted"})
    settings = Settings.load(config)
    settings.backend_roots["usct"] = Path(os.environ.get('CIRA_TEST_USCT_SOURCE', Path(__file__).parents[2] / "benchlab"))
    settings.backend_python = os.environ.get('CIRA_TEST_BACKEND_PYTHON',sys.executable)
    project = Projects(settings).open(str(tmp_path), trusted=True)
    env = Environments(settings).current()
    return settings, project, env


def test_upload_inspect_preview_on_bound_host(maps):
    settings, project, env = maps
    if not (settings.backend_roots['usct']/'src/usctbench/cli.py').is_file():
        if os.environ.get('CIRA_TEST_USCT_SOURCE') or os.environ.get('CIRA_TEST_BACKEND_PYTHON'):
            pytest.fail('Configured CIRA_TEST_USCT_SOURCE has no USCT CLI')
        pytest.skip('Set CIRA_TEST_USCT_SOURCE and CIRA_TEST_BACKEND_PYTHON for the native map-inspection integration')
    from cira.backends.adapters import Benchlab
    from cira.backends.command import CommandFailed
    backend=Benchlab(settings.backend_roots['usct'],'usct',settings=settings)
    try:
        backend.command_runner([backend.interpreter(),'-m',backend.module,'data','preview-map','--help'],
            cwd=backend.root,env=backend.environment(),timeout_s=30)
    except CommandFailed:
        if os.environ.get('CIRA_TEST_USCT_SOURCE') or os.environ.get('CIRA_TEST_BACKEND_PYTHON'):
            raise
        pytest.skip('The selected USCT revision does not provide property_map/preview-map; this integration requires that native capability')
    content = io.BytesIO()
    np.save(content, np.full((8, 12), 1500.))
    client = TestClient(create_app(settings), base_url="http://127.0.0.1")
    params = {"filename": "speed.npy", "kind": "property_map", "project_id": project["id"],
              "environment_id": env["environment_id"]}
    response = client.post("/api/data-assets/upload", params=params, content=content.getvalue(),
                           headers={"X-Research-Client": "desktop"})
    assert response.status_code == 200, response.text
    asset = response.json()
    assert Path(asset["source_path"]).read_bytes() == content.getvalue()
    assert asset["environment_id"] == env["environment_id"]
    headers = {"X-Research-Client": "desktop"}
    inspected = client.post(f"/api/data-assets/{asset['id']}/inspect", json={}, headers=headers)
    assert inspected.status_code == 200, inspected.text
    assert inspected.json()["inspection"]["shape"] == [8, 12]
    preview = client.post(f"/api/data-assets/{asset['id']}/preview", json={
        "shape": [4, 6], "source_spacing_m": [.001, .001]}, headers=headers)
    assert preview.status_code == 200, preview.text
    assert preview.json()["preview"]["field_of_view_m"] == [.008, .012]
    image = client.get(f"/api/data-assets/{asset['id']}/preview")
    assert image.status_code == 200 and image.content.startswith(b"\x89PNG")
    params["environment_id"] = "another-host"
    rejected = client.post("/api/data-assets/upload", params=params, content=content.getvalue(), headers=headers)
    assert rejected.status_code == 400


def test_interrupted_upload_never_registers_partial(maps):
    settings, project, env = maps
    sent = False
    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": b"partial", "more_body": True}
        return {"type": "http.disconnect"}
    request = Request({"type": "http", "method": "POST", "headers": [],
        "query_string": f"filename=a.npy&kind=property_map&environment_id={env['environment_id']}&project_id={project['id']}".encode()}, receive)
    from starlette.requests import ClientDisconnect
    with pytest.raises(ClientDisconnect):
        asyncio.run(DataAssets(settings).upload(request))
    assert not DataAssets(settings).records.list("dataset")
    assert not list((settings.data_root / "uploads").rglob("*.part"))


def test_older_bound_cli_explains_missing_map_support_before_submission(maps, tmp_path, monkeypatch):
    settings, project, _ = maps
    source = tmp_path / "older-benchlab"
    cli = source / "src/usctbench/cli.py"
    cli.parent.mkdir(parents=True)
    cli.with_name("__init__.py").touch()
    cli.write_text(
        "import argparse\n"
        "cli = argparse.ArgumentParser()\n"
        "commands = cli.add_subparsers()\n"
        "inspect = commands.add_parser('inspect')\n"
        "prepare = commands.add_parser('data').add_subparsers().add_parser('prepare')\n"
        "for parser in (inspect, prepare):\n"
        "    parser.add_argument('--dataset', choices=['nbpslice2d'])\n"
        "cli.parse_args()\n", encoding="utf-8",
    )
    settings.backend_roots["usct"] = source
    assets = DataAssets(settings)
    binding = Libraries(settings).binding("usct")
    assets.records.put("binding", "usct", {**binding, "status": "ready"})
    path = tmp_path / "speed.npy"
    np.save(path, np.full((8, 12), 1500.))
    asset = assets.register(source_path=path, project_id=project["id"], kind="property_map")
    for operation in (lambda: assets.inspect(asset["id"]), lambda: assets.preview(asset["id"], {})):
        with pytest.raises(ValueError, match="BenchLab 源码目录和对应的 Python 解释器"):
            operation()

    flows = DomainFlows(ExperimentService(settings))
    monkeypatch.setattr(flows.libraries, "configuration", lambda *args, **kwargs: {})
    sid = Projects(settings).create_session(project["id"])["id"]
    draft = flows.draft({"session_id": sid, "dataset": {
        "kind": "property_map", "asset_id": asset["id"], "source_spacing_m": [.001, .001]}})
    with pytest.raises(InvalidPlan) as error:
        flows.confirm(draft["id"], draft["revision"])
    assert any(e["field"] == "dataset.kind" and "data prepare --dataset property_map" in e["message"]
               for e in error.value.field_errors)
    assert not flows.records.list("workflow")
