"""Scientific discovery stays bounded without changing native catalog facts."""

import pytest

from cira.agent.registry import ToolRegistry
from cira.agent.context import Artifacts
from cira.libraries import seed
from cira.scientific_tools import register
from cira.sessions_tools import register_studies
from scientific_fixtures import scientific_workspace, serialized_bytes


@pytest.fixture
def system(tmp_path):
    return scientific_workspace(tmp_path)


def identity(row):
    return row["library_id"], row["algorithm_id"], row["variant"]


def test_default_index_is_small_and_derived_from_catalog(system, monkeypatch):
    libraries, _, _ = system
    monkeypatch.setattr(libraries, "binding", lambda *_: pytest.fail("Index must not inspect native bindings"))
    result = libraries.discover()
    domains = {row["library_id"]: row for row in result["domains"]}
    assert set(domains) == {"ct", "usct", "mri", "deconvolution", "fttt", "eit"}
    assert "algorithms" not in result
    for domain, summary in domains.items():
        rows = [row for row in seed()["algorithms"] if row["library_id"] == domain]
        assert summary["algorithm_count"] == len({row["algorithm_id"] for row in rows})
        assert summary["variant_count"] == len(rows)
        assert summary["task_types"] == sorted({task for row in rows for task in row.get("task_types", [])})
    assert domains["usct"]["task_types"] == []  # The source does not declare task labels.
    assert serialized_bytes(result) < 1500
    assert libraries.records.list("binding") == []
    assert libraries.records.list("draft") == []


@pytest.mark.parametrize("domain", ["ct", "usct", "mri", "deconvolution", "fttt", "eit"])
def test_domain_pages_preserve_every_variant_and_native_metadata(system, domain):
    libraries, _, _ = system
    expected = {identity(row): row for row in seed()["algorithms"] if row["library_id"] == domain}
    found, offset = [], 0
    while offset is not None:
        page = libraries.discover(library_id=domain, limit=3, offset=offset)
        assert page["total"] == len(expected)
        assert len(page["algorithms"]) <= 3
        for item in page["algorithms"]:
            original = expected[identity(item)]
            for key in ("family", "task_types", "outputs", "required_observation_domains", "required_inputs"):
                assert item.get(key) == original.get(key)
            assert item["source"] == "release_index"
            assert item["detail_available"] is False
            assert item["readiness"] == "not_configured"
            assert "library_not_configured" in item["blockers"]
            assert not {"config_schema", "default_parameters", "controls", "repository"} & item.keys()
        found.extend(map(identity, page["algorithms"]))
        offset = page["next_offset"]
    assert found == sorted(expected)
    assert len(found) == len(set(found))


def test_task_and_word_filters_do_not_invent_recommendations(system):
    libraries, _, _ = system
    calibration = libraries.discover(library_id="mri", task_type="calibration")
    assert [row["algorithm_id"] for row in calibration["algorithms"]] == ["espirit"]
    assert libraries.discover(query="MRI ESPIRiT calibration")["algorithms"] == calibration["algorithms"]
    # GRAPPA also mentions calibration in its requirements, but is not a calibration task.
    assert "grappa" in {row["algorithm_id"] for row in libraries.discover(query="MRI calibration")["algorithms"]}
    blind = libraries.discover(task_type="blind_deconvolution")
    assert {row["algorithm_id"] for row in blind["algorithms"]} == {"blind_dcp", "blind_l0"}
    assert all(row["library_id"] == "deconvolution" for row in blind["algorithms"])
    assert libraries.discover(library_id="usct", task_type="reconstruction")["total"] == 0
    assert libraries.discover(query="recommend the fastest algorithm")["algorithms"] == []
    assert "domains" in libraries.discover(query="  ")


def test_status_is_variant_specific_and_not_execution_approval(system):
    libraries, _, _ = system
    libraries.records.put("binding", "ct", {
        "library_id": "ct", "revision": "fixture", "checked_at": "fixture-time",
        "algorithms": [{"algorithm_id": "cg_sense", "modality": "mri", "variants": ["cartesian"],
                        "implemented": True, "dependency_installed": False, "runnable": False}],
    })
    page = libraries.discover(library_id="mri", query="cg_sense")
    rows = {row["variant"]: row for row in page["algorithms"]}
    assert set(rows) == {"cartesian", "noncartesian"}
    assert rows["cartesian"]["verification_level"] == "discovered"
    assert rows["cartesian"]["readiness"] == "requires_runtime"
    assert "native_dependency_missing" in rows["cartesian"]["blockers"]
    assert "numerical_runtime_not_verified" in rows["cartesian"]["blockers"]
    assert rows["noncartesian"]["verification_level"] == "catalog"
    assert "native_variant_not_discovered" in rows["noncartesian"]["blockers"]
    assert libraries.records.list("workflow") == []


def test_deployment_blockers_remain_visible_before_loading_details(system):
    libraries, _, _ = system
    row, = libraries.discover(library_id="mri", query="varnet")["algorithms"]
    assert row["implemented"] is True
    assert row["runnable"] is False
    assert row["deployment_blockers"]
    assert "deployment_unsupported" in row["blockers"]


def test_conditional_mri_dependency_reaches_discovery_and_agent(system):
    libraries, service, workspace = system
    python = '/numerical/mri/bin/python'
    libraries.records.put('binding', 'ct', {
        'library_id': 'ct', 'python_executable': python, 'revision': 'fixture',
        'algorithms': [{'algorithm_id': 'cg_sense', 'modality': 'mri',
                        'variants': ['cartesian', 'noncartesian'], 'dependency_installed': True,
                        'runnable': None, 'dependencies': {
                            'required': {'numpy': True}, 'conditional': [
                                {'module': 'torchkbnufft', 'condition': 'model.sampling=noncartesian', 'installed': False}]}}]})
    registry = ToolRegistry()
    register(service, workspace, registry)
    discover = registry.snapshot()['discover_algorithms'].handler
    rows = {r['variant']: r for r in discover(library_id='mri', query='cg_sense')['algorithms']}
    assert rows['cartesian']['availability'] == 'catalog_unavailable'
    assert 'missing_dependencies' not in rows['cartesian']
    missing = rows['noncartesian']
    assert missing['availability'] == 'dependency_missing' and missing['runnable'] is False
    assert missing['dependency_installed'] is False and missing['runtime_status']['state'] == 'unavailable'
    assert missing['missing_dependencies'] == ['torchkbnufft']
    assert missing['python_executable'] == python
    assert missing['dependency_install_command'] == python + ' -m pip install torchkbnufft'
    assert 'reattach' in missing['next_step']
    # A fresh native receipt clears the known missing state; task validation remains separate.
    binding = libraries.records.get('binding', 'ct')
    binding['algorithms'][0]['dependencies']['conditional'][0]['installed'] = True
    libraries.records.put('binding', 'ct', binding)
    refreshed = libraries.discover(library_id='mri', query='cg_sense noncartesian')['algorithms'][0]
    assert 'missing_dependencies' not in refreshed and refreshed['availability'] != 'dependency_missing'


def test_discovery_validates_domain_host_and_empty_pages(system):
    libraries, _, _ = system
    with pytest.raises(ValueError, match="Unknown algorithm domain"):
        libraries.discover(library_id="unknown")
    with pytest.raises(ValueError, match="selected remote workspace"):
        libraries.discover(environment_id="unconnected-host")
    page = libraries.discover(library_id="mri", offset=1000)
    assert page["algorithms"] == [] and page["next_offset"] is None


@pytest.mark.parametrize("domain", ["ct", "usct", "mri", "deconvolution", "fttt", "eit"])
def test_default_pages_and_task_filters_stay_inline(system, domain):
    libraries, service, workspace = system
    registry = ToolRegistry()
    register(service, workspace, registry)
    discover = registry.snapshot()["discover_algorithms"]
    artifacts = Artifacts(workspace.projects.sessions, workspace.sid, None)
    domain_index = next(row for row in libraries.discover()["domains"] if row["library_id"] == domain)
    for task_type in [None, *domain_index["task_types"]]:
        offset = 0
        while offset is not None:
            page = discover.handler(**discover.prepare({"library_id": domain, "task_type": task_type, "offset": offset}))
            assert len(page["algorithms"]) <= 6
            assert artifacts.spill(page) is page
            offset = page["next_offset"]


def test_general_capabilities_do_not_repeat_algorithm_list(system):
    _, service, workspace = system
    registry = ToolRegistry()
    register_studies(service, workspace, registry)
    summary = registry.snapshot()["list_capabilities"].handler()
    assert "algorithms" not in summary
    assert summary["algorithm_discovery_tool"] == "discover_algorithms"
    assert {row["library_id"] for row in summary["algorithm_domains"]} == {
        "ct", "usct", "mri", "deconvolution", "fttt", "eit"
    }
