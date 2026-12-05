"""Scientific tools expose catalog provenance without guessing missing schemas."""

import json

import pytest

from cira.agent.context import Artifacts
from cira.agent.registry import ToolRegistry
from cira.libraries import Libraries
from cira.scientific_tools import register
from scientific_fixtures import scientific_workspace, serialized_bytes


@pytest.fixture
def system(tmp_path):
    libraries, service, workspace = scientific_workspace(tmp_path)
    registry = ToolRegistry()
    register(service, workspace, registry)
    return registry.snapshot(), libraries, workspace


@pytest.mark.parametrize("available", [True, False])
def test_detail_preserves_catalog_provenance_and_full_reference(system, monkeypatch, available):
    tools, _, workspace = system
    description = {
        "library_id": "mri", "provider_id": "ct", "algorithm_id": "fixture",
        "variant": "cartesian", "environment_id": "fixture-host", "source": "native",
        "detail_available": available,
        "detail_message": "" if available else "Install or attach imaging-lab on this host.",
        "catalog_status": "ready" if available else "not_configured",
        "catalog_revision": "fixture-catalog", "catalog_snapshot_id": "snapshot-1",
        "source_revision": "sha256-fixture", "documentation": "Full native documentation",
    }
    if available:
        description.update(config_schema={"type": "object", "properties": {}}, default_parameters={})
    monkeypatch.setattr(Libraries, "describe", lambda *args, **kwargs: description)

    tool = tools["describe_catalog_algorithm"]
    result = tool.handler(**tool.prepare({"library_id": "mri", "algorithm_id": "fixture"}))
    assert tool.deferred and tool.read_only
    for key, value in description.items():
        if key != "documentation":
            assert result[key] == value
    assert "documentation" not in result
    if not available:
        assert "config_schema" not in result and "default_parameters" not in result
    reference = result["full_reference"]
    assert "preview" not in reference
    saved = Artifacts(workspace.projects.sessions, workspace.sid, None).read(reference["artifact_id"])
    assert json.loads(saved["text"]) == description


@pytest.mark.parametrize("description", [
    {}, {"config_schema": None},
    {"detail_available": False, "config_schema": {"type": "object"}},
    {"detail_available": False, "detail_message": "Install or attach imaging-lab on this host."},
])
def test_draft_missing_schema_gives_guidance_without_saving(system, monkeypatch, description):
    tools, libraries, _ = system
    monkeypatch.setattr(Libraries, "configuration", lambda *args: description)
    tool = tools["propose_scientific_workflow"]

    with pytest.raises(ValueError, match="Install or attach"):
        tool.handler(spec={"library_id": "mri", "methods": [{"algorithm_id": "fixture"}]})

    assert libraries.records.list("draft") == []
    assert libraries.records.list("workflow") == []


@pytest.mark.parametrize("update", [False, True])
def test_draft_configuration_uses_selected_or_saved_environment(system, monkeypatch, update):
    tools, libraries, workspace = system
    captured = []

    def configuration(self, *args):
        captured.append(args)
        return {"detail_available": False, "detail_message": "Install or attach the library."}

    monkeypatch.setattr(Libraries, "configuration", configuration)
    arguments = {"spec": {"methods": [{"algorithm_id": "fixture", "parameters": {"alpha": 0.1}}]}}
    if update:
        libraries.records.put("draft", "saved", {
            "session_id": workspace.sid, "library_id": "mri", "environment_id": "chosen-host",
        })
        arguments.update(draft_id="saved", revision=1)
    else:
        arguments["spec"].update(library_id="mri", environment_id="chosen-host")

    with pytest.raises(ValueError, match="Install or attach"):
        tools["propose_scientific_workflow"].handler(**arguments)

    assert captured == [("mri", "fixture", None, {"alpha": 0.1}, "chosen-host")]
    assert len(libraries.records.list("draft")) == int(update)


def test_discovery_stays_bounded_and_does_not_load_details(system, monkeypatch):
    tools, _, workspace = system
    calls = []

    def discover(self, **args):
        calls.append(args)
        return {"environment_id": args["environment_id"], "catalog_revision": "fixture",
                "catalog_status": "ready", "catalog_snapshot_id": "snapshot-1",
                "algorithms": [{"library_id": "mri", "algorithm_id": "fixture", "variant": "cartesian"}],
                "total": 1, "offset": args["offset"], "next_offset": None}

    monkeypatch.setattr(Libraries, "discover", discover)
    monkeypatch.setattr(Libraries, "describe", lambda *args, **kwargs: pytest.fail("Discovery must not describe"))
    tool = tools["discover_algorithms"]
    result = tool.handler(**tool.prepare({"library_id": "mri", "query": "fixture", "limit": 1}))

    assert [name for name, spec in tools.items() if not spec.deferred] == ["discover_algorithms"]
    assert tool.read_only
    assert calls[0]["limit"] == 1 and calls[0]["offset"] == 0
    assert result["catalog_snapshot_id"] == "snapshot-1"
    assert "load_tools" in result["next_step"]
    assert Artifacts(workspace.projects.sessions, workspace.sid, None).spill(result) is result
    for arguments in ({"limit": 0}, {"limit": 31}, {"offset": -1}, {"query": "x" * 201}):
        with pytest.raises(ValueError):
            tool.prepare(arguments)


def test_release_index_discovery_explains_missing_native_schema(system):
    tools, libraries, _ = system
    discovery, describe = tools["discover_algorithms"], tools["describe_catalog_algorithm"]
    page = discovery.handler(**discovery.prepare({"library_id": "mri", "task_type": "calibration"}))
    row, = page["algorithms"]
    arguments = {key: row[key] for key in ("library_id", "algorithm_id", "variant")}
    detail = describe.handler(**describe.prepare(arguments))

    assert detail["detail_available"] is libraries.describe(**arguments)["detail_available"] is False
    assert detail["catalog_status"] == "index_only"
    assert detail["catalog_revision"] == page["catalog_revision"]
    assert "config_schema" not in detail and "default_parameters" not in detail
    assert "Install or attach" in detail["detail_message"]
    assert detail["task_types"] == ["calibration"]
    assert detail["full_reference"]
    assert serialized_bytes(discovery.handler()) < serialized_bytes(libraries.summary()) / 4
    with pytest.raises(ValueError, match="Install or attach"):
        tools["propose_scientific_workflow"].handler(spec={
            "library_id": "mri", "methods": [{
                "algorithm_id": row["algorithm_id"], "variant": row["variant"],
            }],
        })
    assert libraries.records.list("binding") == []
    assert libraries.records.list("draft") == []


def test_read_completed_eit_configuration_uses_only_voltage_evaluation(system):
    tools, libraries, workspace = system
    case = {"kind": "eit_case", "asset_id": "tank"}
    libraries.records.put("workflow", "tank-run", {
        "status": "completed", "project_id": workspace.project.id, "visibility": "synthetic_public",
        "nodes": {}, "plan": {
            "library_id": "eit", "dataset": case, "metric": "voltage.rmse",
            "observation": {"strategy": "existing", "domain": "boundary_voltage"},
            "methods": [{"algorithm_id": "lbfgsb_tv", "variant": "cem"}],
        },
    })
    tool = tools["read_workflow"]
    result = tool.handler(**tool.prepare({"workflow_id": "tank-run", "view": "configuration"}))
    assert result["evaluation"] == {"metric": "voltage.rmse", "evaluation_region": "measurement_mask", "units": "V"}
    assert result["methods"][0]["variant"] == "cem"
