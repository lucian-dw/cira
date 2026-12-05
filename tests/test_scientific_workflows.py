"""Contracts for collaboration, capability discovery and confirmed scientific plans."""

import asyncio
import json
import time
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from cira.config import Settings, write_json
from cira.desktop import create_app
from cira.experiments.service import ExperimentService
from cira.projects import Projects
from cira.personas import preference, snapshot, onboarding, REVISION
from cira.environments import Environments
from cira.libraries import Libraries, seed
from cira.domain_flows.service import DomainFlows
from cira.domain_flows.models import WorkflowDraft
from cira.scientific_store import StaleRevision
from cira.domain_flows.reuse import output_manifest


@pytest.fixture
def system(tmp_path):
    config = tmp_path / "config.json"
    write_json(
        config,
        {
            "workspace": "workspace",
            "data_root": "data",
            "knowledge_root": "knowledge",
            "execution": "local-trusted",
        },
    )
    settings = Settings.load(config)
    settings.knowledge_root.mkdir()
    projects = Projects(settings)
    project = projects.open(str(tmp_path), trusted=True)
    sid = projects.create_session(project["id"])["id"]
    return settings, projects, sid, DomainFlows(ExperimentService(settings))


def test_personas_freeze_prompts_and_do_not_change_permissions(system):
    from cira.branding import render_persona

    settings, projects, sid, _ = system
    for persona in ("guided", "researcher", "evaluator"):
        preference(settings, {"persona_id": persona})
        value = projects.create_session(projects.session(sid)["project_id"])
        assert (
            value["settings"]["persona_prompt"] == snapshot(persona)["persona_prompt"]
        )
        assert value["settings"]["permission_mode"] == "ask_me"
    before = projects.session(sid)["settings"]
    projects.set_settings(sid, {"persona_id": "guided"})
    after = projects.session(sid)["settings"]
    assert after["permission_mode"] == before["permission_mode"]
    assert after["persona_id"] == "guided" and after["persona_revision"] == REVISION
    with projects.sessions.connect() as db:
        assert (
            db.execute(
                "SELECT COUNT(*) FROM context_epochs WHERE session_id=?", (sid,)
            ).fetchone()[0]
            == 1
        )
    prompts = (
        Path(__file__).parents[1] / "src/cira/resources/prompts/assembled"
    )
    for name in ("guided", "researcher", "evaluator"):
        assert (prompts / f"system-{name}.zh.md").read_text(encoding="utf-8") == (
            render_persona(snapshot(name)["persona_prompt"])
            + "\n" + (prompts.parent / "presentation.zh.md").read_text(encoding="utf-8")
        )


def test_onboarding_and_service_identity_survive_restart(system):
    settings, _, _, _ = system
    environment = Environments(settings).current()
    onboarding(settings, {"step": 2, "status": "in_progress"})
    restored = Settings.load(settings.config_path)
    assert onboarding(restored)["step"] == 2
    assert (
        Environments(restored).current()["environment_id"]
        == environment["environment_id"]
    )
    assert (
        Environments(restored).current()["service_identity"]
        == environment["service_identity"]
    )
    onboarding(settings, {"step": 3, "status": "ready_with_pending_capabilities"})
    # Manually revisiting a completed setup must not make it auto-open on restart.
    onboarding(settings, {"step": 0, "status": "in_progress"})
    restored = Settings.load(settings.config_path)
    assert onboarding(restored)["status"] == "ready_with_pending_capabilities"


def test_offline_catalog_is_not_execution_or_memory(system):
    settings, _, _, flows = system
    libraries = Libraries(settings)
    catalog = libraries.catalog()
    assert {r["algorithm_id"] for r in catalog if r["library_id"] == "ct"} >= {
        "fbp",
        "cgls",
        "pdhg",
    }
    assert {r["variant"] for r in catalog if r["algorithm_id"] == "born"} == {
        "wkb_fixed",
        "wkb_nonlinear",
        "full_green_fixed",
        "full_green_nonlinear",
    }
    assert all(r["readiness"] == "not_configured" for r in catalog)
    assert not flows.records.list("binding")
    description = libraries.describe("usct", "straight_cgls")
    assert description["source"] == "release_index"
    assert description["detail_available"] is False
    assert "config_schema" not in description
    plan = libraries.plan("usct")
    assert plan["status"] == "awaiting_confirmation"
    assert plan["source_revision"] == seed()["libraries"]["usct"]["revision"]
    assert not list((settings.workspace / "host-jobs").glob("*/*.json"))


def test_legacy_draft_can_validate_and_edit_without_changing_region(system):
    settings, _, sid, flows = system
    old = flows.draft({'session_id': sid})
    old.pop('evaluation_region')
    old.pop('water_tolerance_mps')
    saved = flows.records.put('draft', old['id'], old)
    assert 'field_errors' in flows.validate(saved['id'])
    with TestClient(create_app(settings), base_url='http://localhost') as client:
        edited = client.patch('/api/workflow-drafts/' + saved['id'],
                              json={'objective': 'Keep the original image region'},
                              headers={'if-match': str(saved['revision']), 'origin': 'http://localhost',
                                       'x-research-client': 'desktop'})
    assert edited.status_code == 200, edited.text
    assert edited.json()['evaluation_region'] == 'full_image'
    assert edited.json()['water_tolerance_mps'] == .1


def test_kwave_plan_checks_sampling_band_and_reference_bounds(system):
    _, _, sid, flows = system
    draft = flows.draft({
        "session_id": sid,
        "dataset": {"reference_sound_speed_mps": 1800},
        "observation": {
            "strategy": "kwave", "kwave_path": "/opt/k-wave",
            "maximum_frequency_hz": 180000,
        },
    })
    assert draft["observation"]["kwave_backend"] == "cpu"
    fields = {error["field"] for error in flows.validate(draft["id"])["field_errors"]}
    assert {"observation.frequencies_hz", "observation.speed_bounds_mps"} <= fields


def test_drafts_need_matching_revision_and_trusted_confirmation(system, monkeypatch):
    settings, projects, sid, flows = system
    d = flows.draft({"session_id": sid})
    assert not flows.validate(d["id"])["valid"]
    with pytest.raises(ValueError):
        flows.confirm(d["id"], d["revision"])
    flows.records.put(
        "binding",
        "usct",
        {
            "library_id": "usct",
            "status": "ready",
            "source_revision": "fixture",
            "python_executable": "python",
            "source_path": "fixture",
        },
    )
    monkeypatch.setattr(
        flows.libraries,
        "configuration",
        lambda *a, **k: {
            "algorithm_id": "straight_cgls", "variant": "straight_ray",
            "detail_available": True, "default_parameters": {},
            "config_schema": {"type": "object", "properties": {}},
            "required_observation_domains": ["features"],
        },
    )
    monkeypatch.setattr(flows.libraries, "freeze_binding", lambda binding: binding)
    plan = flows.confirm(d["id"], d["revision"])
    assert flows.confirm(d["id"], d["revision"])["id"] == plan["id"]
    assert plan["timeline_plan"]["steps"][0]["label"] == "准备模型与合成走时"
    # A workbench reader can discover each child as soon as create_study returns.
    create_study = flows.service.store.create_study
    def publish(spec):
        create_study(spec)
        from cira.projects import resolve_session
        assert resolve_session(settings, spec.study_id) == sid
    monkeypatch.setattr(flows.service.store, "create_study", publish)
    flows._compile_studies(plan, [{
        "source": str(settings.data_root / "prepared.h5"),
        "problem": {"modality": "usct", "unknown": {"quantity": "sound_speed", "units": "m/s"},
                    "observation": {"domain": "features"}},
    }])
    fields = {k: d[k] for k in WorkflowDraft.model_fields}
    d2 = flows.draft({**fields, "objective": "Edited task"}, d["id"], d["revision"])
    with pytest.raises(StaleRevision):
        flows.confirm(d["id"], 99)
    assert flows.read(plan["id"])["plan"]["objective"] != d2["objective"]
    with TestClient(create_app(settings), base_url="http://localhost") as client:
        assert client.post("/api/install-plans/any/confirm", json={}).status_code == 403
        assert client.get("/api/catalog/algorithms").status_code == 200


@pytest.mark.parametrize("library", ["ct", "usct", "mri", "deconvolution", "fttt", "eit"])
def test_confirm_persists_imported_timeline_for_each_library(system, monkeypatch, library):
    settings, _, sid, flows = system
    draft = flows.draft({"session_id": sid, "library_id": library,
                         "dataset": {"kind": "case" if library == "usct" else library + "_case"},
                         "observation": {"strategy": "existing"}})
    # Isolate confirmation from the six optional native library installations.
    plan = WorkflowDraft.model_validate(WorkflowDraft.saved_fields(draft)).model_dump(mode="json")
    plan.update(asset=None, binding=None, execution_profile=settings.execution)
    monkeypatch.setattr(flows, "validate", lambda *_args, **_kw: {
        "valid": True, "plan": plan, "revision": draft["revision"], "plan_ref": draft["id"]})
    row = flows.confirm(draft["id"], draft["revision"])
    fresh = DomainFlows(ExperimentService(settings))
    timeline = fresh.read(row["id"])["timeline_plan"]
    assert timeline == fresh.confirm(draft["id"], draft["revision"])["timeline_plan"]
    assert timeline["version"] == 1
    assert [step["id"] for step in timeline["steps"]] == ["data", "validate", "reconstruct", "evaluate", "report"]
    assert timeline["steps"][0] == {"id": "data", "label": "导入并校验", "mode": "execute",
                                    "node_ids": ["data", "acquisition", "observation"]}


def test_usct_data_timeline_follows_native_preparation(system):
    from cira.domain_flows.timeline import timeline_plan

    _, _, sid, flows = system
    # Pressure conversion and synthetic ToF run inside data preparation.
    for kind, strategy, label in [
        ("case", "import_pressure", "导入波形并准备观测"),
        ("synthetic", "surrogate_tof", "准备模型与合成走时"),
        ("case", "surrogate_tof", "导入并校验"),
    ]:
        plan = flows.draft({"session_id": sid, "dataset": {"kind": kind},
                            "observation": {"strategy": strategy}})
        first = timeline_plan(plan)["steps"][0]
        assert (first["label"], first["node_ids"]) == (label, ["data", "acquisition", "observation"])


def test_model_proposal_returns_configuration_boundary(system):
    from cira.agent.engine import AgentEngine
    from cira.agent.messages import Message, ModelReply, ToolCall
    from cira.agent.provider import FakeProvider
    from cira.agent.workspace_tools import workspace_registry

    settings, projects, sid, flows = system
    settings.model_context_tokens = 131072
    projects.start_task(sid, "Run one USCT baseline")
    provider = FakeProvider(
        replies=[
            ModelReply(Message("assistant", "", [ToolCall(
                "misplaced-geometry", "propose_scientific_workflow",
                {"spec": {"methods": [{"parameters": {"grid_shape": [16, 16]}}]}},
            )])),
            ModelReply(
                Message(
                    "assistant",
                    "",
                    [
                        ToolCall(
                            "draft-call",
                            "propose_scientific_workflow",
                            {"spec": {"objective": "ToF baseline"}},
                        )
                    ],
                )
            )
        ]
    )
    result = asyncio.run(
        AgentEngine(
            settings,
            projects.sessions,
            workspace_registry(flows.service, sid),
            provider,
        ).run(flows.service, None, "Run one USCT baseline", session_id=sid)
    )
    assert result.finish_reason == "waiting_for_configuration"
    assert len(flows.records.list("draft")) == 1 and not flows.records.list("workflow")
    assert not flows.service.store.jobs()
    draft = flows.records.list("draft")[0]
    updated = flows.draft({**WorkflowDraft.saved_fields(draft), "objective": "Updated baseline"},
                          draft["id"], draft["revision"])
    reader = workspace_registry(flows.service, sid).snapshot()["read_workflow"]
    current = reader.handler(draft["id"])
    assert current["revision"] == updated["revision"]
    assert current["spec"]["objective"] == "Updated baseline"


def test_completed_workflow_wakes_the_correct_result_reader(system, monkeypatch):
    from cira.session_runtime import SessionRuntime

    _, projects, sid, flows = system
    task_id = projects.start_task(sid, "Explain the USCT result")
    with projects.sessions.connect() as db:
        db.execute(
            "INSERT INTO session_inbox VALUES(?,?,?,?,?,?,0)",
            (
                "workflow-receipt",
                sid,
                task_id,
                "workflow.completed",
                json.dumps({"workflow_id": "flow-finished"}),
                time.time(),
            ),
        )
    runtime = SessionRuntime(flows.service)
    instructions = []

    async def check():
        delivered = asyncio.Event()

        def submit(_, instruction, **kwargs):
            instructions.append((instruction, kwargs))
            delivered.set()

        monkeypatch.setattr(runtime, "submit", submit)
        monitor = asyncio.create_task(runtime.monitor())
        try:
            await asyncio.wait_for(delivered.wait(), 3)
        finally:
            monitor.cancel()
            await asyncio.gather(monitor, return_exceptions=True)

    asyncio.run(check())
    assert (
        "read_workflow" in instructions[0][0] and "flow-finished" in instructions[0][0]
    )
    assert "propose_followup" in instructions[0][0]
    assert instructions[0][1]["inbox_id"] == "workflow-receipt"
    assert instructions[0][1]["origin"] == "workflow"


def test_ssh_alias_uses_existing_user_identity_without_persisting_secrets(
    tmp_path, monkeypatch
):
    from cira.remote import normalize_config

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    (tmp_path / ".ssh").mkdir()
    (tmp_path / ".ssh/config").write_text(
        "Host LabGPU\n  HostName gpu.example.edu\n  User researcher\n  Port 2222\n  IdentityFile ~/.ssh/lab\n  ProxyJump login-campus\n"
    )
    profile = normalize_config({"host": "LabGPU", "password": "do-not-save"})
    assert (profile["host"], profile["username"], profile["port"]) == (
        "gpu.example.edu",
        "researcher",
        2222,
    )
    assert (
        profile["identity_file"].endswith("/.ssh/lab")
        and profile["proxy_jump"] == "login-campus"
    )
    assert "password" not in profile


def test_reuse_freezes_completed_compatible_outputs_and_honors_regeneration(system, tmp_path):
    from cira.domain_flows.reuse import select_reuse

    settings, projects, sid, flows = system
    source = tmp_path / "prepared.h5"
    source.write_bytes(b"prepared-v1")
    draft = flows.draft({"session_id": sid})
    plan = WorkflowDraft.model_validate(WorkflowDraft.saved_fields(draft)).model_dump(mode="json")
    plan.update(binding={"source_revision": "fixture-version"}, asset=None)
    cases = [{"source": str(source), "problem": {"observation": {"domain": "features"}}}]
    parent = flows.records.put("workflow", "flow-completed", {
        "project_id": draft["project_id"], "plan": plan, "status": "completed",
        "nodes": {"data": {"state": "succeeded", "outputs": output_manifest([source]), "receipt": {"cases": cases}},
                  "acquisition": {"state": "succeeded"}, "observation": {"state": "succeeded", "outputs": output_manifest([source])}},
    })
    flows.records.put("observation", parent["id"] + "-view", {"sources": cases})
    # A newer matching record is not reusable until its outputs are complete.
    flows.records.put("workflow", "flow-incomplete", {**parent, "status": "waiting_for_job"})
    selected = select_reuse(plan, draft["project_id"], flows.records, settings.data_root)
    assert selected["source_workflow_id"] == "flow-completed"
    assert selected["stages"] == ["data", "acquisition", "observation"]
    source.write_bytes(b"prepared-v2")
    assert select_reuse(plan, draft["project_id"], flows.records, settings.data_root) is None
    source.write_bytes(b"prepared-v1")
    assert select_reuse({**plan, "regeneration": "all"}, draft["project_id"], flows.records, settings.data_root) is None
    assert select_reuse({**plan, "dataset": {**plan["dataset"], "shape": [64, 64]}}, draft["project_id"], flows.records, settings.data_root) is None
    source.unlink()
    assert select_reuse(plan, draft["project_id"], flows.records, settings.data_root) is None


def test_kwave_reuse_requires_completed_rf_and_reextracts_changed_observation(system, tmp_path):
    from cira.domain_flows.reuse import compatible_stages

    settings, _, sid, flows = system
    draft = flows.draft({"session_id": sid, "observation": {"strategy": "kwave", "kwave_path": "/kwave"}})
    plan = WorkflowDraft.model_validate(WorkflowDraft.saved_fields(draft)).model_dump(mode="json")
    plan.update(binding={"source_revision": "fixture-version"}, asset=None)
    source = tmp_path / "case.h5"
    source.touch()
    (tmp_path / "pressure.mat").touch()
    (tmp_path / "manifest.json").write_text("{}")
    cases = [{"source": str(source), "problem": {"observation": {"domain": "features"}}}]
    parent = {"id": "flow-wave", "status": "completed", "plan": plan, "nodes": {
        "data": {"state": "succeeded", "outputs": output_manifest([source]), "receipt": {"cases": cases}},
        "acquisition": {"state": "succeeded"}, "observation": {"state": "succeeded", "outputs": output_manifest([source])},
        "kwave-0-prepare": {"state": "succeeded"},
        "kwave-0-simulate": {"state": "running", "output_dir": str(tmp_path)},
    }}
    flows.records.put("observation", "flow-wave-view", {"sources": cases})
    assert compatible_stages(plan, parent, flows.records, settings.data_root)["stages"] == ["data"]
    parent["nodes"]["kwave-0-simulate"].update(state="succeeded", outputs=output_manifest([tmp_path / "pressure.mat", tmp_path / "manifest.json"]))
    changed = {**plan, "observation": {**plan["observation"], "picker": "envelope"}}
    from cira.domain_flows.timeline import timeline_plan
    selected = compatible_stages(changed, parent, flows.records, settings.data_root)
    assert selected["stages"] == ["data", "acquisition"]
    steps = timeline_plan({**changed, "reuse": selected})["steps"]
    assert [(step["id"], step["mode"]) for step in steps[:3]] == [
        ("data", "reuse"), ("acquisition", "reuse"), ("observation", "execute")]
    assert steps[1]["per_case_node_ids"] == ["kwave-{index}-prepare", "kwave-{index}-simulate"]
    assert steps[2]["per_case_node_ids"] == ["kwave-{index}-extract"]
    wave_domain = {**plan, "methods": [{"algorithm_id": "fwi_wust", "parameters": {"pml_m": .01}}]}
    assert compatible_stages(wave_domain, parent, flows.records, settings.data_root)["stages"] == ["data", "acquisition"]
    assert compatible_stages({**plan, "regeneration": "observations"}, parent, flows.records, settings.data_root)["stages"] == ["data"]


def test_submission_recovery_is_exact_revision_and_invalid_plan_has_fields(system):
    settings, _, sid, flows = system
    draft = flows.draft({"session_id": sid})
    key = flows.submission_id(draft["id"], draft["revision"])
    flows.records.put("workflow", key, {"status": "ready", "draft_revision": draft["revision"]})
    with TestClient(create_app(settings), base_url="http://localhost") as client:
        route = "/api/workflow-drafts/" + draft["id"]
        assert client.get(route + "/submission?revision=1").json()["id"] == key
        assert client.get(route + "/submission?revision=2").json() is None
        another = flows.draft({"session_id": sid})
        result = client.post("/api/workflow-drafts/" + another["id"] + "/confirm", json={"revision": 1},
                             headers={"origin": "http://localhost", "x-research-client": "desktop"})
        assert result.status_code == 400
        assert result.json()["code"] == "invalid_plan"
        assert result.json()["field_errors"]


def test_physical_input_is_frozen_and_content_changes_invalidate_reuse(tmp_path):
    from cira.domain_flows.inputs import freeze_input

    original = tmp_path / "speed.npy"
    original.write_bytes(b"speed-1500")
    dataset = {"files": []}
    asset = {"id": "same-asset", "revision": 1, "source_path": str(original)}
    first = freeze_input(asset, dataset, "usct", tmp_path / "first")
    original.write_bytes(b"speed-1600")
    second = freeze_input(asset, dataset, "usct", tmp_path / "second")
    assert first["source_identity"] != second["source_identity"]
    assert Path(first["source_path"]).read_bytes() == b"speed-1500"
    assert first["original_source_path"] == str(original)


def test_reuse_respects_required_derived_domains_and_external_grid_identity(system, tmp_path):
    from cira.domain_flows.reuse import compatible_stages

    settings, _, sid, flows = system
    draft = flows.draft({"session_id": sid})
    plan = WorkflowDraft.model_validate(WorkflowDraft.saved_fields(draft)).model_dump(mode="json")
    plan.update(binding={"source_revision": "fixture-version"}, asset=None)
    source = tmp_path / "pressure.h5"
    source.touch()
    parent = {"id": "frequency-only", "status": "completed", "plan": plan,
              "nodes": {"data": {"state": "succeeded", "outputs": output_manifest([source]), "receipt": {"cases": [
                  {"source": str(source), "problem": {"observation": {"domain": "frequency"}}}
              ]}}}}
    assert compatible_stages(plan, parent, flows.records, settings.data_root) == {}
    parent["nodes"]["data"]["receipt"]["cases"][0]["views"] = {"features": str(source)}
    assert compatible_stages(plan, parent, flows.records, settings.data_root)["stages"] == ["data"]
    changed = {**plan, "input_files": {"grid_file": {"source_identity": {"sha256": "different-grid"}}}}
    assert compatible_stages(changed, parent, flows.records, settings.data_root) == {}


def test_confirmed_child_has_one_workflow_controller(system, monkeypatch):
    from cira.domain_flows.research import ResearchController
    from cira.models import StudySpec

    _, _, _, flows = system
    spec = StudySpec.model_validate_json((Path(__file__).parents[1] / "examples/fake-study.json").read_text())
    flows.service.store.create_study(spec)
    state = flows.service.store.state(spec.study_id)
    state.workflow_id = "flow-owner"
    flows.service.store.save_state(state)
    calls = []
    monkeypatch.setattr(DomainFlows, "advance", lambda self, key: calls.append(key) or {"id": key})
    assert ResearchController(flows.service).advance(spec.study_id) == {"id": "flow-owner"}
    assert calls == ["flow-owner"]
    assert not flows.service.store.jobs()


def test_followup_from_actual_checkout_version_still_opens_a_draft(system):
    from cira.domain_flows.reports import recommend, accept

    _, _, sid, flows = system
    draft = flows.draft({"session_id": sid})
    plan = WorkflowDraft.model_validate(WorkflowDraft.saved_fields(draft)).model_dump(mode="json")
    plan.update(binding={"source_revision": "actual-unpublished-source", "revision": 2}, plan_ref="parent-plan")
    parent = flows.records.put("workflow", "flow-followup", {
        "plan": plan, "status": "completed", "project_id": draft["project_id"], "run_ids": ["run-parent"]})
    flows.records.put("binding", "usct", {"source_revision": "installed-source", "revision": 1})
    suggestion = recommend(flows, parent["id"], {"data_range": 120}, "Re-evaluate with corrected scale")
    child = accept(flows, suggestion["id"])
    assert child["parent_workflow_id"] == parent["id"]
    assert child["data_range"] == 120
    assert len(flows.records.list("workflow")) == 1


@pytest.mark.parametrize('qc', [None, {'passed': False, 'simulation_ppw': 4}])
def test_kwave_qc_blocks_inversion_but_keeps_evidence(system, qc):
    settings, _, sid, flows = system
    draft = flows.draft({'session_id': sid, 'observation': {'strategy': 'kwave', 'kwave_path': '/kwave'}})
    plan = WorkflowDraft.model_validate(WorkflowDraft.saved_fields(draft)).model_dump(mode='json')
    plan.update(binding={'source_path': '/unused', 'python_executable': '/unused'}, asset=None)
    case = {'source': 'retained-case.h5', 'simulation_qc': qc}
    root = settings.data_root / 'workflows/flow-qc/kwave-0'
    root.mkdir(parents=True)
    write_json(root / 'receipt.json', {'cases': [case]})
    row = flows.records.put('workflow', 'flow-qc', {
        'plan': plan, 'status': 'ready', 'paused': False, 'started': time.time(),
        'session_id': sid, 'project_id': draft['project_id'], 'study_ids': [], 'run_ids': [],
        'nodes': {'data': {'state': 'succeeded', 'receipt': {'cases': [case]}},
                  **{f'kwave-0-{phase}': {'state': 'succeeded'} for phase in ('prepare', 'simulate', 'extract')}},
    })
    value = flows.advance(row['id'])
    assert value['status'] == 'failed'
    assert value['nodes']['observation']['simulation_qc'] == [qc]
    assert 'QC' in value['error']
    assert not flows.service.store.jobs()
    assert (root / 'receipt.json').exists()


def test_model_draft_contract_keeps_nested_fields_and_omissions():
    from cira.scientific_tools import DraftArgs
    schema = DraftArgs.model_json_schema()
    assert schema['$defs']['DatasetPlan']['properties']['kind']['enum'] == [
        'synthetic', 'case', 'openbreastus', 'nbpslice2d', 'property_map', 'ct_case',
        'eit_case', 'fttt_case', 'mri_case', 'deconvolution_case']
    supplied = {'dataset': {'kind': 'nbpslice2d', 'asset_id': 'uploaded'},
                'methods': [{'algorithm_id': 'bent_ray_gn', 'run_controls': {'max_iterations': 2}}]}
    assert DraftArgs(spec=supplied).model_dump(mode='json')['spec'] == supplied
    with pytest.raises(ValueError, match='task_mode'):
        DraftArgs(spec={'task_mode': 'inversion'})


def test_draft_inherits_linked_wave_runtime_without_changing_the_asset(system):
    settings, _, sid, flows = system
    runtime = {'runtime_root': '/wust', 'kwave_path': '/kwave', 'matlab_executable': '/matlab/bin/matlab'}
    flows.records.put('binding', 'usct', {'library_id': 'usct', 'external_runtime': runtime})
    draft = flows.draft({'session_id': sid, 'dataset': {'kind': 'nbpslice2d', 'asset_id': 'uploaded'},
                        'observation': {'strategy': 'kwave', 'domain': 'frequency'},
                        'methods': [{'algorithm_id': 'fwi_wust'}]})
    assert draft['dataset']['asset_id'] == 'uploaded'
    assert draft['observation']['kwave_path'] == '/kwave'
    assert draft['methods'][0]['runtime_root'] == '/wust'
    assert Environments(settings).current()['scientific_runtime']['matlab_executable'] == '/matlab/bin/matlab'


@pytest.mark.parametrize('value,valid', [(0.01, True), (None, True), ('wrong', False)])
def test_nullable_parameter_uses_its_own_schema(system, monkeypatch, value, valid):
    _, _, sid, flows = system
    monkeypatch.setattr(flows.libraries, 'configuration', lambda *args, **kwargs: {
        'detail_available': True, 'variant': 'cgls', 'config_schema': {'type': 'object', 'properties': {
            'tolerance': {'anyOf': [{'type': 'number'}, {'type': 'null'}], 'exposure': 'agent'}}}})
    draft = flows.draft({'session_id': sid, 'methods': [{'parameters': {'tolerance': value}}]})
    errors = flows.validate(draft['id'])['field_errors']
    assert (not any(e['field'].startswith('methods.') for e in errors)) is valid


@pytest.mark.parametrize("selected,allowed", [("cpu", "cuda"), ("cuda", "cpu")])
def test_method_device_matches_native_contract(system, monkeypatch, selected, allowed):
    _, _, sid, flows = system
    monkeypatch.setattr(flows.libraries, "configuration", lambda *args, **kwargs: {"supported_devices": [allowed]})
    draft = flows.draft({"session_id": sid, "methods": [{"device": selected}]})
    errors = flows.validate(draft["id"])["field_errors"]
    assert any(e["field"] == "methods.0.device" and allowed.upper() in e["message"] for e in errors)


def test_ct_preparation_keeps_bounds_independent_of_evaluation_range(tmp_path, monkeypatch):
    from cira.resources.scientific_data import main
    import sys
    source = tmp_path / 'input'
    (source / 'case').mkdir(parents=True)
    write_json(source / 'case/case.json', {'public_image_bounds': [0, .06],
        'ground_truth': {'quantity': 'voxel_line_attenuation', 'unit': 'dimensionless_per_pixel'}})
    write_json(source / 'catalog.json', {'cases': [{'case_id': 'clinical', 'path': 'case'}]})
    bounds = []
    for data_range in (.06, .12):
        output = tmp_path / str(data_range)
        request = tmp_path / 'request.json'
        write_json(request, {'source_path': str(source / 'catalog.json'), 'output': str(output),
            'plan': {'library_id': 'ct', 'binding': {'source_path': str(tmp_path)},
                     'dataset': {'kind': 'ct_case'}, 'observation': {'strategy': 'existing'},
                     'data_range': data_range}})
        monkeypatch.setattr(sys, 'argv', ['scientific_data', str(request)])
        main()
        case = json.loads((output / 'receipt.json').read_text())['cases'][0]
        bounds.append(case['public_image_bounds'])
        assert case['problem']['unknown']['units'] == 'dimensionless_per_pixel'
        assert case['public_data_range'] == data_range
    assert bounds == [[0, .06], [0, .06]]


def test_historical_device_label_does_not_break_reuse():
    from cira.domain_flows.models import MethodPlan
    with pytest.raises(ValueError, match='device'):
        MethodPlan(device='gpu')
    old = {'seeds': [0], 'methods': [{'algorithm_id': 'fwi_wust', 'device': 'gpu'}], 'data_range': 100}
    new = {**old, 'methods': [{'algorithm_id': 'fwi_wust', 'device': 'cuda'}], 'data_range': 200}
    assert not DomainFlows._evaluation_only(new, old)


def test_result_summary_keeps_config_on_demand_and_raw_precision(system):
    from cira.agent.workspace_tools import workspace_registry
    from cira.domain_flows.presentation import report_markdown
    settings, projects, sid, flows = system
    result = {"run_id": "run-a", "algorithm": "fwi_wust", "variant": "wust",
              "status": "completed", "evaluation_status": "valid", "stop_reason": "schedule_complete",
              "metrics": {"image.rmse": 30.1540128687}, "elapsed_seconds": 21.7978,
              "protocol": {"region": "foreground", "units": "m/s"},
              "regional_metrics": {"foreground": {"pixels": 1584, "metrics": {
                  "image.rmse": 30.1540128687, "image.psnr": 18.6118, "image.ssim": .345761}}}}
    row = {"project_id": projects.session(sid)["project_id"], "visibility": "approved_external",
           "status": "completed", "nodes": {}, "plan": {"objective": "NBP 重建", "library_id": "usct",
           "dataset": {"kind": "nbpslice2d"}, "observation": {"strategy": "kwave"},
           "methods": [{"parameters": {"cuda_visible_devices": "1", "sound_speed_bounds_mps": [1300, 1700]}}]},
           "report": {"results": [result]}}
    flows.records.put("workflow", "flow-summary", row)
    reader = workspace_registry(flows.service, sid).snapshot()["read_workflow"]
    summary = reader.handler("flow-summary")
    assert summary["results"][0]["metrics"] == {"RMSE": 30.1540128687, "PSNR": 18.6118, "SSIM": .345761}
    assert summary["results"][0]["metric_display"]["SSIM"] == "0.3458"
    assert "parameters" not in json.dumps(summary) and "pixels" not in json.dumps(summary)
    assert reader.handler("flow-summary", view="configuration")["methods"][0]["parameters"]["cuda_visible_devices"] == "1"
    assert flows.read("flow-summary")["report"]["results"][0]["metrics"]["image.rmse"] == 30.1540128687
    report = report_markdown({**row, "id": "flow-summary"}, [result])
    assert "30.15" in report and "18.61" in report and "evidence:run/run-a" in report
    assert "cuda_visible" not in report and "像素" not in report

    with TestClient(create_app(settings), base_url="http://localhost") as client:
        response = client.get("/api/workflows/flow-summary/report")
        assert response.status_code == 200 and "30.15" in response.text
        assert response.headers["content-type"].startswith("text/markdown")
    assert flows.read("flow-summary")["report"]["results"][0]["metrics"]["image.rmse"] == 30.1540128687


def test_failed_kwave_command_marks_specific_node(system, monkeypatch):
    settings, _, sid, flows = system
    draft = flows.draft({"session_id": sid, "observation": {"strategy": "kwave", "kwave_path": "/kwave"}})
    plan = WorkflowDraft.saved_fields(draft)
    plan["binding"] = {"python_executable": "/unused", "source_path": "/unused"}
    row = flows.records.put("workflow", "simulation-error", {
        "plan": plan, "status": "ready", "paused": False, "started": time.time(),
        "study_ids": [], "run_ids": [],
        "nodes": {"data": {"state": "succeeded", "receipt": {"cases": [{"source": "case.h5"}]}},
                  "kwave-0-prepare": {"state": "succeeded"}},
    })

    def launch(*args, **kwargs):
        raise OSError("simulation process could not start")

    monkeypatch.setattr("cira.domain_flows.service.HostJobs.run", launch)
    flows.tick()
    failed = flows.read(row["id"])
    assert failed["nodes"]["kwave-0-simulate"]["state"] == "failed"
    assert failed["nodes"]["kwave-0-simulate"]["error"] == "simulation process could not start"
    assert "reconstruct" not in failed["nodes"]
    assert not flows.service.store.jobs()


def test_evaluator_process_failure_after_completed_solver(system, monkeypatch, tmp_path):
    _, _, sid, flows = system
    plan = WorkflowDraft.saved_fields(flows.draft({"session_id": sid}))
    plan["binding"] = {}
    row = flows.records.put("workflow", "failed-eval", {
        "session_id": sid, "plan": plan, "started": time.time(), "status": "waiting_for_job",
        "paused": False, "study_ids": ["study"], "run_ids": ["run"], "proposals": {"run": {"run_id": "run", "seconds": 3}},
        "nodes": {"data": {"state": "succeeded", "receipt": {"cases": []}},
                  **{key: {"state": "succeeded"} for key in ("acquisition", "observation", "validate")},
                  "reconstruct": {"state": "running"}},
    })
    write_json(tmp_path / "progress.json", {"phase": "private_evaluation"})
    monkeypatch.setattr(flows.service, "_prepare_batch", lambda *_: {})
    monkeypatch.setattr(flows.service, "submit", lambda *_, **kwargs: {})
    monkeypatch.setattr(flows.service, "get", lambda _: {
        "run_id": "run", "spec_path": str(tmp_path / "spec.json"), "status": "failed",
        "result": {"error": "evaluation write failed", "stop_reason": "execution_error", "validation": {}},
    })
    monkeypatch.setattr("cira.domain_flows.reports.finish", lambda service, flow, results: flow)
    nodes = flows.advance(row["id"])["nodes"]
    assert nodes["reconstruct"]["state"] == "succeeded"
    assert nodes["evaluate"]["state"] == "failed"
    assert nodes["evaluate"]["error"] == "evaluation write failed"


def test_dataset_overview_projects_real_cases_and_checks_scope(system):
    from cira.data_assets import DataAssets

    settings, projects, sid, flows = system
    project_id = projects.session(sid)["project_id"]
    source = settings.config_path.parent / "catalog.json"
    (source.parent / "case").mkdir()
    write_json(source, {"cases": [
        {"case_id": f"scan-{index}", "path": "case", "dimension": 2,
         "geometry_type": "parallel_2d", "split": "test"}
        for index in range(104)
    ]})
    asset = DataAssets(settings).register(
        source_path=source, kind="ct_case", library_id="ct", project_id=project_id,
    )
    route = f"/api/data-assets/{asset['id']}/overview"
    with TestClient(create_app(settings), base_url="http://localhost") as client:
        response = client.get(route, params={"project_id": project_id})
        assert response.status_code == 200
        overview = response.json()
        assert overview["kind"] == "cases" and overview["case_count"] == 104
        assert len(overview["rows"]) == 100 and overview["truncated"]
        assert overview["rows"][0] == {"case_id": "scan-0", "dimension": 2,
                                       "geometry_type": "parallel_2d", "split": "test"}
        assert client.get(route, params={"project_id": "other"}).status_code == 400
    assert flows.records.get("dataset", asset["id"]) == asset


def test_dataset_overview_reads_array_structure_without_returning_values(system):
    import numpy as np

    settings, projects, sid, flows = system
    project_id = projects.session(sid)["project_id"]
    source = settings.config_path.parent / "array.npz"
    np.savez_compressed(source, kspace=np.ones((4, 12, 16), dtype=np.complex64),
                        mask=np.ones((12, 16), dtype=bool))
    asset = flows.records.put("dataset", "dataset-array", {
        "project_id": project_id, "kind": "mri_image", "source_path": str(source),
    })
    with TestClient(create_app(settings), base_url="http://localhost") as client:
        response = client.get(f"/api/data-assets/{asset['id']}/overview",
                              params={"project_id": project_id})
        assert response.status_code == 200
        overview = response.json()
        assert overview["kind"] == "arrays" and overview["file_format"] == "NPZ"
        assert overview["file_bytes"] == source.stat().st_size
        assert overview["rows"] == [
            {"name": "kspace", "shape": [4, 12, 16], "dtype": "complex64"},
            {"name": "mask", "shape": [12, 16], "dtype": "bool"},
        ]


def test_public_datasets_catalog_covers_all_six_domains(system):
    settings, *_ = system
    with TestClient(create_app(settings), base_url="http://localhost") as client:
        response = client.get("/api/catalog/public-datasets")
        assert response.status_code == 200
        payload = response.json()
    domain_ids = {item["id"] for item in payload["domains"]}
    assert domain_ids == {"usct", "ct", "mri", "deconvolution", "fttt", "eit"}
    datasets = payload["datasets"]
    assert len(datasets) >= 9
    covered = {item["domain"] for item in datasets}
    assert covered == domain_ids
    for entry in datasets:
        assert entry["id"] and entry["name"] and entry["summary"] and entry["mount_guide"]
        assert entry["access_mode"] in {"open_download", "request_access", "builtin_script"}
        assert len(entry["highlights"]) == 3
        for item in entry["highlights"]:
            assert item["label"] and item["emphasis"]
        assert entry["links"]
        for link in entry["links"]:
            assert link["label"] and link["url"].startswith("https://")


def test_dataset_overview_deep_reads_fttt_eit_and_protects_ground_truth(system):
    import h5py
    import numpy as np
    from cira.data_assets import DataAssets

    settings, projects, sid, _ = system
    project_id = projects.session(sid)["project_id"]

    # 1. FTTT HDF5 with distinctive GT sentinel (must never leak in overview JSON)
    fttt_path = settings.config_path.parent / "ring12.h5"
    with h5py.File(fttt_path, "w") as handle:
        handle.attrs["record_type"] = "FTTTCase"
        handle.attrs["case_id"] = "ring12_demo"
        handle.attrs["metadata_json"] = json.dumps(
            {"reference_sound_speed_mps": 1500.0, "measurement_provenance": "synthetic"}
        )
        grid = handle.create_group("grid")
        grid.attrs["shape"] = [16, 16]
        grid.attrs["spacing_m"] = [0.001, 0.001]
        geom = handle.create_group("geometry")
        geom.attrs["radius_m"] = 0.0068
        geom.create_dataset("tx_pos_m", data=np.zeros((12, 2), dtype=np.float32))
        geom.create_dataset("rx_pos_m", data=np.zeros((12, 2), dtype=np.float32))
        meas = handle.create_group("measurement")
        meas.attrs["domain"] = "features"
        meas.attrs["observable"] = "first_arrival"
        meas.create_dataset("tof_s", data=np.full((12, 12), 0.009, dtype=np.float32))
        meas.create_dataset("valid_mask", data=~np.eye(12, dtype=bool))
        gt = handle.create_group("ground_truth")
        gt.create_dataset("sound_speed_mps", data=np.full((16, 16), 1987.654, dtype=np.float32))

    fttt_asset = DataAssets(settings).register(
        source_path=fttt_path, kind="fttt_case", library_id="fttt", project_id=project_id,
    )

    # 2. EIT NPZ with extra non-public conductivity truth sentinel
    eit_path = settings.config_path.parent / "kit4_demo.npz"
    mask = np.ones((4, 8), dtype=bool)
    mask[0, 0] = False
    np.savez_compressed(
        eit_path,
        case_id=np.array("kit4_case_1"),
        data_kind=np.array("measured_water_tank"),
        nodes=np.zeros((32, 2), dtype=np.float32),
        triangles=np.zeros((48, 3), dtype=np.int32),
        boundary_edges=np.zeros((16, 2), dtype=np.int32),
        electrode_ids=np.arange(16, dtype=np.int32),
        currents_A=np.ones((4, 16), dtype=np.float32) * 0.002,
        measurement_matrix=np.ones((4, 8), dtype=np.float32),
        voltages_V=np.linspace(0.1, 1.5, 32, dtype=np.float32).reshape(4, 8),
        reference_voltages_V=np.linspace(0.1, 1.4, 32, dtype=np.float32).reshape(4, 8),
        measurement_mask=mask,
        thickness_m=np.array(0.07),
        contact_impedance_ohm_m2=np.array(0.005),
        background_conductivity_S_m=np.array(0.13),
        true_conductivity=np.full((48,), 7654.321, dtype=np.float32),
    )
    eit_asset = DataAssets(settings).register(
        source_path=eit_path, kind="eit_case", library_id="eit", project_id=project_id,
    )

    with TestClient(create_app(settings), base_url="http://localhost") as client:
        r_fttt = client.get(
            f"/api/data-assets/{fttt_asset['id']}/overview",
            params={"project_id": project_id},
        )
        assert r_fttt.status_code == 200
        fttt_ov = r_fttt.json()
        assert "1987" not in r_fttt.text
        assert fttt_ov["reference_status"] == "available"
        assert any(h["label"] == "换能器阵列" and "12 发射" in h["value"] for h in fttt_ov["highlights"])
        gt_detail = next(d for d in fttt_ov["array_details"] if d["name"] == "ground_truth/sound_speed_mps")
        assert gt_detail["protected"] is True and gt_detail["role"] == "truth"
        # One-click draft preset works directly with POST /api/workflow-drafts
        preset = fttt_ov["compatibility"]["draft_preset"]
        r_draft = client.post(
            "/api/workflow-drafts",
            headers={"x-research-client": "desktop"},
            json={"session_id": sid, **preset},
        )
        assert r_draft.status_code == 200
        assert r_draft.json()["dataset"]["asset_id"] == fttt_asset["id"]

        r_eit = client.get(
            f"/api/data-assets/{eit_asset['id']}/overview",
            params={"project_id": project_id},
        )
        assert r_eit.status_code == 200
        eit_ov = r_eit.json()
        assert "7654" not in r_eit.text
        assert eit_ov["data_role"] == "measured_observation"
        assert any(h["label"] == "有限元网格" and "32 节点" in h["value"] for h in eit_ov["highlights"])
        eit_gt = next(d for d in eit_ov["array_details"] if d["name"] == "true_conductivity")
        assert eit_gt["protected"] is True


def test_dataset_overview_reads_mri_ct_case_detail_and_directory(system):
    import h5py
    import numpy as np
    from cira.data_assets import DataAssets

    settings, projects, sid, _ = system
    project_id = projects.session(sid)["project_id"]

    # 1. MRI request JSON with sampling_mask (25% -> 4x acceleration) and protected reference
    mri_dir = settings.config_path.parent / "mri_case_demo"
    mri_dir.mkdir()
    np.save(mri_dir / "kspace.npy", np.ones((1, 4, 16, 16), dtype=np.complex64))
    sampling = np.zeros((1, 4, 16, 16), dtype=np.uint8)
    sampling[:, :, ::4, :] = 1
    np.save(mri_dir / "mask.npy", sampling)
    np.save(mri_dir / "ref.npy", np.full((1, 16, 16), 4321.987, dtype=np.float32))
    mri_req = mri_dir / "request.json"
    write_json(mri_req, {
        "modality": "mri",
        "task_type": "reconstruction",
        "inputs": {
            "kspace": {"path": "kspace.npy"},
            "sampling_mask": {"path": "mask.npy"},
        },
        "model": {
            "axes": ["batch", "coil", "y", "x"],
            "spatial_shape": [16, 16],
            "sampling": "cartesian",
            "fft_centered": True,
            "fft_norm": "ortho",
        },
        "evaluation": {"reference": {"path": "ref.npy"}, "data_range": 1.0, "mode": "magnitude"},
    })
    mri_asset = DataAssets(settings).register(
        source_path=mri_req, kind="mri_case", library_id="mri", project_id=project_id,
    )

    # 2. CT catalog with real case.json & arrays.h5 for case_id drill-down
    ct_dir = settings.config_path.parent / "ct_demo"
    case_b = ct_dir / "case_b"
    case_b.mkdir(parents=True)
    write_json(case_b / "case.json", {
        "case_id": "scan-b",
        "dimension": 2,
        "modality": "xray_ct",
        "geometry": {
            "type": "parallel_2d",
            "domain_shape": [64, 64],
            "range_shape": [30, 96],
            "angles_rad": [0.0] * 30,
            "detector_count": 96,
        },
        "measurement": {"kind": "line_integral", "observation_model": "radon", "noise_model": "poisson"},
        "ground_truth": {"quantity": "attenuation", "unit": "1/cm", "data_range": 1.0},
    })
    with h5py.File(case_b / "arrays.h5", "w") as handle:
        handle.create_dataset("measurement/y_observed", data=np.zeros((1, 30, 96), dtype=np.float32))
        handle.create_dataset("truth/x", data=np.full((1, 64, 64), 9876.543, dtype=np.float32))
    ct_catalog = ct_dir / "catalog.json"
    write_json(ct_catalog, {
        "cases": [
            {"case_id": "scan-b", "path": "case_b", "dimension": 2, "geometry_type": "parallel_2d", "split": "val"}
        ]
    })
    ct_asset = DataAssets(settings).register(
        source_path=ct_catalog, kind="ct_case", library_id="ct", project_id=project_id,
    )

    # 3. Directory-based dataset (e.g. openbreastus folder)
    ob_dir = settings.config_path.parent / "openbreastus_demo"
    ob_dir.mkdir()
    np.save(ob_dir / "slice_001.npy", np.full((32, 32), 1500.0, dtype=np.float32))
    ob_asset = DataAssets(settings).register(
        source_path=ob_dir, kind="openbreastus", library_id="usct", project_id=project_id,
    )

    with TestClient(create_app(settings), base_url="http://localhost") as client:
        r_mri = client.get(
            f"/api/data-assets/{mri_asset['id']}/overview",
            params={"project_id": project_id},
        )
        assert r_mri.status_code == 200
        assert "4321" not in r_mri.text
        mri_ov = r_mri.json()
        assert mri_ov["kind"] == "arrays"
        assert mri_ov["reference_status"] == "available"
        assert any(h["label"] == "欠采样率" and "25.0%" in h["value"] for h in mri_ov["highlights"])

        r_ct = client.get(
            f"/api/data-assets/{ct_asset['id']}/overview",
            params={"project_id": project_id, "case_id": "scan-b"},
        )
        assert r_ct.status_code == 200
        assert "9876" not in r_ct.text
        ct_ov = r_ct.json()
        assert ct_ov["case_detail"]["case_id"] == "scan-b"
        assert any(g["label"] == "投影角数" and "30" in g["value"] for g in ct_ov["case_detail"]["geometry_summary"])
        truth_arr = next(a for a in ct_ov["case_detail"]["arrays"] if a["name"] == "truth/x")
        assert truth_arr["protected"] is True
        assert client.get(
            f"/api/data-assets/{ct_asset['id']}/overview",
            params={"project_id": project_id, "case_id": "missing-case"},
        ).status_code == 400

        r_dir = client.get(
            f"/api/data-assets/{ob_asset['id']}/overview",
            params={"project_id": project_id},
        )
        assert r_dir.status_code == 200
        dir_ov = r_dir.json()
        assert dir_ov["kind"] == "files" and dir_ov["file_format"] == "DIR"
        assert dir_ov["file_count"] == 1
        assert any(h["label"] == "首文件数组结构" for h in dir_ov["highlights"])


def test_dataset_overview_hardening_guards_and_deconvolution(system):
    import h5py
    import numpy as np
    from cira.data_assets import DataAssets

    settings, projects, sid, flows = system
    project_id = projects.session(sid)["project_id"]

    # 1. Missing library_id must never silently fabricate a USCT draft preset
    orphan_npz = settings.config_path.parent / "orphan.npz"
    np.savez_compressed(orphan_npz, signal=np.ones((4, 4), dtype=np.float32))
    orphan_asset = flows.records.put("dataset", "dataset-orphan", {
        "project_id": project_id, "kind": "custom_kind", "source_path": str(orphan_npz),
    })

    # 2. private_test asset must forbid interactive draft creation
    priv_dir = settings.config_path.parent / "priv_ob"
    priv_dir.mkdir()
    np.save(priv_dir / "s.npy", np.ones((8, 8), dtype=np.float32))
    priv_asset = DataAssets(settings).register(
        source_path=priv_dir, kind="openbreastus", library_id="usct",
        project_id=project_id, visibility="private_test",
    )

    # 3. HDF5 with reference/ group prefix + NaN in public observation
    h5_path = settings.config_path.parent / "ref_guard.h5"
    with h5py.File(h5_path, "w") as handle:
        meas = handle.create_group("measurement")
        meas.attrs["domain"] = "features"
        arr = np.ones((4, 4), dtype=np.float32)
        arr[0, 0] = np.nan
        meas.create_dataset("tof_s", data=arr)
        ref = handle.create_group("reference")
        ref.create_dataset("mask", data=np.full((4, 4), 5432.1, dtype=np.float32))
    h5_asset = DataAssets(settings).register(
        source_path=h5_path, kind="case", library_id="usct", project_id=project_id,
    )

    # 4. Deconvolution request JSON
    dec_dir = settings.config_path.parent / "dec_demo"
    dec_dir.mkdir()
    np.save(dec_dir / "obs.npy", np.ones((16, 16), dtype=np.float32))
    np.save(dec_dir / "psf.npy", np.ones((5, 5), dtype=np.float32) / 25.0)
    dec_req = dec_dir / "request.json"
    write_json(dec_req, {
        "modality": "deconvolution",
        "task_type": "reconstruction",
        "inputs": {"observation": {"path": "obs.npy"}, "psf": {"path": "psf.npy"}},
        "model": {"axes": ["y", "x"], "psf_origin": [2, 2], "boundary": "periodic", "noise_model": "gaussian"},
    })
    dec_asset = DataAssets(settings).register(
        source_path=dec_req, kind="deconvolution_case", library_id="deconvolution", project_id=project_id,
    )

    # 5. Empty case_id query param should not trigger 400 on CT catalog
    ct_dir = settings.config_path.parent / "ct_empty_param"
    (ct_dir / "c1").mkdir(parents=True)
    ct_cat = ct_dir / "catalog.json"
    write_json(ct_cat, {"cases": [{"case_id": "c1", "path": "c1", "dimension": 2, "geometry_type": "parallel_2d"}]})
    ct_asset = DataAssets(settings).register(
        source_path=ct_cat, kind="ct_case", library_id="ct", project_id=project_id,
    )

    with TestClient(create_app(settings), base_url="http://localhost") as client:
        r_orphan = client.get(f"/api/data-assets/{orphan_asset['id']}/overview", params={"project_id": project_id})
        assert r_orphan.status_code == 200
        assert r_orphan.json()["compatibility"]["can_create_draft"] is False
        assert r_orphan.json()["compatibility"]["draft_preset"] is None

        r_priv = client.get(f"/api/data-assets/{priv_asset['id']}/overview", params={"project_id": project_id})
        assert r_priv.status_code == 200
        assert r_priv.json()["compatibility"]["can_create_draft"] is False

        r_h5 = client.get(f"/api/data-assets/{h5_asset['id']}/overview", params={"project_id": project_id})
        assert r_h5.status_code == 200
        assert "5432" not in r_h5.text
        h5_ov = r_h5.json()
        ref_detail = next(d for d in h5_ov["array_details"] if d["name"] == "reference/mask")
        assert ref_detail["protected"] is True
        assert any("NaN" in w for w in h5_ov["warnings"])

        r_dec = client.get(f"/api/data-assets/{dec_asset['id']}/overview", params={"project_id": project_id})
        assert r_dec.status_code == 200
        dec_ov = r_dec.json()
        assert any(h["label"] == "PSF 核尺寸" and "5 × 5" in h["value"] for h in dec_ov["highlights"])
        assert any(h["label"] == "边界条件" and h["value"] == "periodic" for h in dec_ov["highlights"])

        r_ct = client.get(f"/api/data-assets/{ct_asset['id']}/overview", params={"project_id": project_id, "case_id": ""})
        assert r_ct.status_code == 200


def test_dataset_rename_archive_restore_preserves_files_and_workflow_references(system):
    from cira.data_assets import DataAssets

    settings, projects, sid, flows = system
    project_id = projects.session(sid)["project_id"]
    directory = settings.config_path.parent / "synthetic-ct"
    (directory / "scan").mkdir(parents=True)
    catalog = directory / "catalog.json"
    write_json(catalog, {"cases": [{"case_id": "scan", "path": "scan"}]})
    original = catalog.read_bytes()
    asset = DataAssets(settings).register(
        source_path=catalog, kind="ct_case", library_id="ct", project_id=project_id,
    )
    assert asset["name"] == "synthetic-ct"
    dataset = {"asset_id": asset["id"]}
    flows.records.put("draft", "draft-reference", {"project_id": project_id, "dataset": dataset})
    flows.records.put("workflow", "workflow-reference", {
        "project_id": project_id, "plan": {"dataset": dataset},
    })
    path = f"/api/data-assets/{asset['id']}"
    scope = {"project_id": project_id}
    headers = {"X-Research-Client": "desktop"}
    with TestClient(create_app(settings), base_url="http://localhost") as client:
        assert client.get(path + "/references", params=scope).json() == {"drafts": 1, "workflows": 1}
        def patch(body, params=scope):
            return client.patch(path, params=params, headers=headers, json=body)
        change = {"name": "  CT 对照案例  ", "revision": asset["revision"]}
        assert patch(change, {"project_id": "other-project"}).status_code == 400
        assert patch({"source_path": "elsewhere", "revision": asset["revision"]}).status_code == 400
        renamed = patch(change).json()
        assert renamed["name"] == "CT 对照案例"
        assert patch(change).status_code == 409
        archived = patch({"archived": True, "revision": renamed["revision"]}).json()
        assert archived["archived"] is True
        assert client.get(path + "/overview", params=scope).json()["case_count"] == 1
        restored = patch({"archived": False, "revision": archived["revision"]}).json()
        assert restored["archived"] is False and restored["id"] == asset["id"]
        assert restored["source_path"] == asset["source_path"]
    assert catalog.read_bytes() == original
    assert flows.records.get("draft", "draft-reference")["dataset"] == dataset
    assert flows.records.get("workflow", "workflow-reference")["plan"]["dataset"] == dataset
