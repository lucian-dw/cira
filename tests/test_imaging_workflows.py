"""Imaging contracts: complex values, physical scale, and isolated references."""
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from cira.backends.staging import input_paths, stage_case
from cira.config import Settings, write_json
from cira.data_assets import DataAssets
from cira.domain_flows.inputs import freeze_input
from cira.domain_flows.models import WorkflowDraft
from cira.domain_flows.reuse import case_files, output_manifest, outputs_unchanged
from cira.domain_flows.service import DomainFlows
from cira.evaluation import evaluate
from cira.experiments.service import ExperimentService
from cira.models import EvaluationProtocol
from cira.projects import Projects
from cira.resources.imaging_data import case_metadata, prepare_case, read_request


def imaging_case(root, domain="mri", reference=True):
    root.mkdir(parents=True, exist_ok=True)
    shape = (2, 8, 8) if domain == "mri" else (8, 8, 2)
    truth = np.ones(shape) * (1 + 2j if domain == "mri" else 2)
    if domain == "mri":
        arrays = dict(kspace=np.ones((2, 1, 8, 8), dtype=np.complex64) * (1 + 3j),
                      sampling_mask=np.ones((2, 1, 8, 8), dtype=bool),
                      sensitivity_maps=np.ones((2, 1, 8, 8), dtype=np.complex64))
        model = dict(axes=["batch", "coil", "y", "x"], spatial_shape=[8, 8], sampling="cartesian",
                     fft_norm="ortho", fft_centered=True)
    else:
        arrays = dict(observation=np.full(shape, 122.), psf=np.ones((3, 3)) / 9)
        model = dict(axes=["y", "x", "channel"], boundary="zero", psf_origin=[1, 1],
                     noise_model="poisson", gain=30., background=2.)
    np.savez(root / "input.npz", **arrays, reference=truth, private_extra=np.array([999.]))
    value = dict(modality=domain, algorithm="cg_sense" if domain == "mri" else "richardson_lucy",
                 inputs={name: {"path": "input.npz", "key": name} for name in arrays}, model=model)
    if reference:
        value["evaluation"] = dict(reference={"path": "input.npz", "key": "reference"},
                                   data_range=4, mode="magnitude" if domain == "mri" else "real")
    path = root / "request.json"
    write_json(path, value)
    case = {"source": str(path), "native_case_id": "imaging-case", **case_metadata(path, domain)}
    return value, case, truth


@pytest.mark.parametrize('backend,shape,axes,selection', [
    ('mri', (1, 8, 8), ['batch', 'y', 'x'], {}),
    ('mri', (2, 8, 8), ['batch', 'y', 'x'], {'batch': 1}),
    ('deconvolution', (8, 8, 2), ['y', 'x', 'channel'], {}),
    ('deconvolution', (8, 8, 3), ['y', 'x', 'channel'], {'channel': 2}),
    ('deconvolution', (5, 8, 8), ['z', 'y', 'x'], {'z': 1}),
    ('ct', (8, 8), ['y', 'x'], {}),
    ('usct', (8, 8), ['y', 'x'], {}),
])
def test_comparison_projects_scientific_arrays_without_changing_evidence(tmp_path, backend, shape, axes, selection):
    from cira.compare import render_diagnostics
    from cira.models import RunResult, RunSpec

    values = np.arange(np.prod(shape)).reshape(shape).astype(float)
    if backend == 'mri':
        values = values * (1 + 2j)
    jobs, originals = {}, {}
    for index in range(2):
        rid = f'projection-{index}'
        path = tmp_path / (rid + '.npy')
        np.save(path, values + index)
        originals[path] = path.read_bytes()
        protocol = EvaluationProtocol(protocol_id='projection', units='object', mode='magnitude' if backend == 'mri' else 'real')
        run = RunSpec(run_id=rid, study_id='display', backend=backend, algorithm='test', case_id='same',
                      parameters={}, seed=0, seconds=1, evaluation=protocol, versions={}, output_dir=str(tmp_path),
                      inputs={'output_axes': axes, 'problem': {'unknown': {'units': 'object'}}})
        result = RunResult(run_id=rid, status='completed', evaluation_status='valid',
                           metrics={'image.rmse': 0.25}, artifacts={'diagnostic_array': str(path)})
        jobs[rid] = {'study_id': 'display', 'spec': run.model_dump_json(), 'result': result.model_dump_json(), 'status': 'completed'}
    saved = json.dumps(jobs)
    store = SimpleNamespace(workspace=tmp_path, job=lambda rid: jobs[rid])
    result = render_diagnostics(store, 'display', list(jobs), selection)
    assert Path(result['comparison']).read_bytes().startswith(b'\x89PNG')
    metadata = json.loads(Path(result['display_metadata']).read_text())
    for display in metadata['display']:
        assert display['axes'] == ['y', 'x']
        assert display['representation'] == ('magnitude' if backend == 'mri' else 'real')
        assert all(display['selection'][axis] == index for axis, index in selection.items())
    assert json.dumps(jobs) == saved
    assert all(path.read_bytes() == content for path, content in originals.items())


@pytest.mark.parametrize('domain', ['mri', 'deconvolution'])
def test_raw_npz_export_enforces_declared_members_before_creating_bundle(tmp_path, domain, monkeypatch):
    from cira.bundle import _copy_case, export_bundle
    from cira.models import StudySpec

    request, case, _ = imaging_case(tmp_path / 'source', domain)
    study = StudySpec(study_id='raw', objective='Archive boundary', backend=domain,
                      algorithm=request['algorithm'], case_id='raw',
                      evaluation=EvaluationProtocol(protocol_id='raw', units='object'),
                      policy={'approved_by': 'test', 'max_runs': 1, 'total_seconds': 10, 'per_run_seconds': 10})
    settings = Settings(workspace=tmp_path / 'work', data_root=tmp_path, knowledge_root=tmp_path / 'knowledge',
                        cases={'raw': case})
    service = ExperimentService(settings)
    service.store.create_study(study)
    bundle = tmp_path / 'bundle'
    with pytest.raises(ValueError, match='input.npz.*private_extra.*normalized'):
        export_bundle(service, [study.study_id], bundle)
    assert not bundle.exists()
    source = tmp_path / 'source/input.npz'
    with np.load(source, allow_pickle=False) as archive:
        values = {name: archive[name] for name in archive.files if name != 'private_extra'}
    np.savez(source, **values)
    before = source.read_bytes()
    copies = []
    import shutil
    copy = shutil.copy2
    monkeypatch.setattr(shutil, 'copy2', lambda src, dst: copies.append(Path(src)) or copy(src, dst))
    _copy_case(settings, case, domain, bundle)
    assert copies.count(source) == 1
    assert (bundle / 'input.npz').read_bytes() == before
    assert json.loads((bundle / 'request.json').read_text()) == request


@pytest.mark.parametrize('names,refs,error', [
    (['array.npy', 'array.npy'], ['array', 'array.npy'], 'duplicate.*array.npy'),
    (['array.npy'], ['missing', 'array'], 'reference.*missing'),
    (['array.npy'], ['array', 'array.npy'], None),
    (['array.npy.npy'], ['array.npy', 'array.npy.npy'], None),
    (['array', 'array.npy'], ['array', 'array.npy'], None),
])
def test_npz_export_resolves_physical_members_like_numpy(tmp_path, names, refs, error):
    import io
    import warnings
    import zipfile
    from cira.bundle import _imaging_files
    from cira.resources.imaging_data import read_array

    archive = tmp_path / 'data.npz'
    with zipfile.ZipFile(archive, 'w') as bundle, warnings.catch_warnings():
        warnings.simplefilter('ignore', UserWarning)  # Deliberate duplicate member.
        for index, name in enumerate(names):
            buffer = io.BytesIO()
            np.save(buffer, np.array([index + 1.]))
            bundle.writestr(name, buffer.getvalue())
    request = {'modality': 'deconvolution', 'model': {}, 'inputs': {
        field: {'path': 'data.npz', 'key': key}
        for field, key in zip(['observation', 'psf'], refs)}}
    source = tmp_path / 'request.json'
    write_json(source, request)
    original = archive.read_bytes()
    if error:
        with pytest.raises(ValueError, match=error):
            _imaging_files(source, 'deconvolution')
    else:
        assert _imaging_files(source, 'deconvolution') == {Path('data.npz'): archive}
        with np.load(archive) as data:
            for reference in request['inputs'].values():
                assert read_array(reference, tmp_path).tolist() == data[reference['key']].tolist()
    assert archive.read_bytes() == original


@pytest.mark.parametrize("domain", ["mri", "deconvolution"])
def test_staging_extracts_only_public_arrays_and_preserves_physics(tmp_path, domain):
    request, case, _ = imaging_case(tmp_path / "source", domain)
    public = stage_case(case, tmp_path / "public", tmp_path)
    staged = json.loads(public.read_text())
    assert staged["modality"] == domain and staged["model"] == request["model"]
    assert "evaluation" not in staged
    assert {path.name for path in public.parent.iterdir()} == {"request.json", *[name + ".npy" for name in request["inputs"]]}
    for name in request["inputs"]:
        with np.load(tmp_path / "source/input.npz") as original:
            np.testing.assert_array_equal(np.load(public.parent / (name + ".npy")), original[name])
    if domain == "mri":
        assert np.load(public.parent / "kspace.npy").dtype == np.complex64
    assert set(input_paths(case, tmp_path)) == {tmp_path / "source/request.json", tmp_path / "source/input.npz"}
    np.save(public.parent / "reference.npy", np.ones(1))
    with pytest.raises(ValueError, match="unrelated"):
        stage_case(case, public.parent, tmp_path)


def test_path_escape_and_private_solver_inputs_are_rejected(tmp_path):
    request, case, _ = imaging_case(tmp_path / "source")
    np.save(tmp_path / "outside.npy", np.ones(1))
    request["inputs"]["kspace"] = {"path": "../outside.npy"}
    write_json(case["source"], request)
    with pytest.raises(ValueError, match="escapes"):
        read_request(case["source"], "mri")
    request["inputs"] = {"ground_truth": {"path": "input.npz", "key": "reference"}}
    write_json(case["source"], request)
    with pytest.raises(ValueError, match="reference belongs"):
        read_request(case["source"], "mri")


def test_freeze_canonicalizes_absolute_refs_and_reuse_hashes_array_contents(tmp_path):
    request, case, _ = imaging_case(tmp_path / "source")
    request["inputs"]["kspace"]["path"] = str(tmp_path / "source/input.npz")
    write_json(case["source"], request)
    frozen = freeze_input({"source_path": case["source"]}, {"files": []}, "mri", tmp_path / "frozen")
    prepared = prepare_case(frozen["source_path"], tmp_path / "prepared", "mri")
    # Snapshot helper must retain the established identity format, not the CT/USCT framing.
    import hashlib
    members = sorted(Path(frozen["source_path"]).parent.iterdir())
    legacy = hashlib.sha256()
    for member in members:
        legacy.update(member.name.encode())
        legacy.update(member.read_bytes())
    assert frozen["source_identity"] == {"sha256": legacy.hexdigest(), "files": len(members),
                                          "bytes": sum(member.stat().st_size for member in members)}
    assert prepared["native_case_id"] == "mri-" + legacy.hexdigest()[:16]
    paths = case_files([prepared])
    assert any(path.endswith("reference.npy") for path in paths)
    manifest = output_manifest(paths)
    np.save(Path(prepared["source"]).parent / "kspace.npy", np.zeros((2, 1, 8, 8), complex))
    assert not outputs_unchanged(manifest)
    # Updating source does not alter the immutable private copy.
    np.savez(tmp_path / "source/input.npz", kspace=np.ones(1))
    assert case_metadata(frozen["source_path"], "mri")["grid"] == [2, 8, 8]


def evaluate_fixture(tmp_path, domain="mri", *, mode="magnitude", reference=True, transform=lambda x: x):
    _, case, truth = imaging_case(tmp_path / "source", domain, reference)
    output = tmp_path / "output"
    output.mkdir()
    reconstruction = transform(truth)
    np.save(output / "image.npy", reconstruction)
    protocol = EvaluationProtocol(protocol_id="imaging", evaluator="inverse.evaluation.imaging.v1",
                                  units=case["problem"]["unknown"]["units"], data_range=4,
                                  mode=mode, spatial_axes=case["spatial_axes"])
    run = SimpleNamespace(backend=domain, inputs=case, output_dir=str(output), evaluation=protocol)
    report, artifacts = evaluate(run, output / "image.npy", tmp_path)
    return run, report, artifacts


def test_mri_complex_vs_magnitude_never_discards_phase(tmp_path):
    for mode, expected in (("magnitude", 0), ("complex", 2 * np.sqrt(5))):
        run, report, artifacts = evaluate_fixture(tmp_path / mode, mode=mode, transform=lambda x: -x)
        assert report["valid"], report
        assert report["metrics"]["image.rmse"] == pytest.approx(expected)
        assert np.iscomplexobj(np.load(artifacts["diagnostic_array"]))
        if mode == "complex":
            assert "image.ssim" not in report["metrics"]
        else:
            assert report["metric_special_values"]["image.psnr"] == "+infinity"
            assert report["metrics"]["image.ssim"] == pytest.approx(1)


def test_complex_evaluation_rejects_magnitude_only_output(tmp_path):
    _, report, _ = evaluate_fixture(tmp_path, mode="complex", transform=np.abs)
    assert report["evaluation_status"] == "invalid"
    assert "magnitude/RSS" in report["reason"]
    assert report["metrics"] == {}


def test_deconvolution_keeps_object_units_and_missing_reference_is_unavailable(tmp_path):
    _, report, _ = evaluate_fixture(tmp_path / "counts", "deconvolution", mode="real",
                                    transform=lambda x: x + 1)
    assert report["valid"] and report["metrics"]["image.rmse"] == pytest.approx(1)
    assert report["spatial_axes"] == [0, 1]
    _, report, artifacts = evaluate_fixture(tmp_path / "no-reference", reference=False)
    assert report["evaluation_status"] == "unavailable" and report["metrics"] == {}
    assert Path(artifacts["diagnostic_array"]).exists()


def test_workflow_defaults_registered_inputs_and_complex_ssim_guard(tmp_path, monkeypatch):
    settings = Settings(workspace=tmp_path / "state", data_root=tmp_path / "data",
                        knowledge_root=tmp_path / "knowledge", project_roots=[tmp_path])
    projects = Projects(settings)
    project = projects.open(str(tmp_path), trusted=True)
    sid = projects.create_session(project["id"])["id"]
    flows = DomainFlows(ExperimentService(settings))
    for domain, observation in (("mri", "kspace"), ("deconvolution", "image")):
        _, case, _ = imaging_case(tmp_path / domain, domain)
        asset = DataAssets(settings).register(source_path=case["source"], kind=domain + "_case",
                                              library_id=domain, project_id=project["id"])
        draft = flows.draft({"session_id": sid, "library_id": domain,
                             "dataset": {"asset_id": asset["id"]}})
        assert draft["dataset"]["kind"] == domain + "_case"
        assert draft["observation"]["strategy"] == "existing"
        assert draft["observation"]["domain"] == observation
        assert draft["data_range"] == 4
        assert draft["evaluation_mode"] == ("magnitude" if domain == "mri" else "real")
        inspection = DataAssets(settings).inspect(asset["id"])["inspection"]
        assert inspection["reference_status"] == "available"
        assert not any(array["name"] == "reference" for array in inspection["arrays"])
    bad = flows.draft({"session_id": sid, "library_id": "mri", "evaluation_mode": "complex", "metric": "image.ssim"})
    monkeypatch.setattr(flows.libraries, "configuration", lambda *args: {"variant": "native", "config_schema": {}, "task_types": ["reconstruction"]})
    assert any(error["field"] == "metric" for error in flows.validate(bad["id"])["field_errors"])


def test_confirmation_checks_shared_binding_and_preserves_task_type(tmp_path, monkeypatch):
    settings = Settings(workspace=tmp_path / "state", data_root=tmp_path / "data",
                        knowledge_root=tmp_path / "knowledge", project_roots=[tmp_path],
                        execution="local-trusted")
    projects = Projects(settings)
    project = projects.open(str(tmp_path), trusted=True)
    sid = projects.create_session(project["id"])["id"]
    flows = DomainFlows(ExperimentService(settings))
    _, case, _ = imaging_case(tmp_path / "source", "deconvolution")
    asset = DataAssets(settings).register(source_path=case["source"], kind="deconvolution_case",
                                          library_id="deconvolution", project_id=project["id"])
    flows.records.put("binding", "ct", {"library_id": "ct", "status": "ready", "source_revision": "fixture"})
    monkeypatch.setattr(flows.libraries, "freeze_binding", lambda binding: binding)
    monkeypatch.setattr(flows.libraries, "configuration", lambda *args, **kwargs: {
        "variant": "zero", "config_schema": {}, "task_types": ["reconstruction"],
        "required_observation_domains": ["image"]})
    draft = flows.draft({"session_id": sid, "library_id": "deconvolution",
                         "dataset": {"asset_id": asset["id"]}})
    confirmed = flows.confirm(draft["id"], draft["revision"])
    assert confirmed["plan"]["binding"]["library_id"] == "ct"
    assert confirmed["plan"]["methods"][0]["variant"] == "zero"
    assert confirmed["status"] == "ready" and not flows.service.store.jobs()
    monkeypatch.setattr(flows.libraries, "configuration", lambda *args, **kwargs: {
        "variant": "zero", "config_schema": {}, "task_types": ["blind_deconvolution"]})
    errors = flows.validate(draft["id"])["field_errors"]
    assert any("task_type" in item["message"] for item in errors)


@pytest.mark.parametrize("domain", ["mri", "deconvolution"])
def test_uploaded_imaging_request_and_arrays_register_through_agent_tool(tmp_path, domain):
    import asyncio
    from cira.agent.attachments import AttachmentStore
    from cira.agent.workspace_tools import workspace_registry

    settings = Settings(workspace=tmp_path / "state", data_root=tmp_path / "data",
                        knowledge_root=tmp_path / "knowledge", project_roots=[tmp_path])
    projects = Projects(settings)
    project = projects.open(str(tmp_path), trusted=True)
    sid = projects.create_session(project["id"])["id"]
    request, case, truth = imaging_case(tmp_path / "source", domain)
    store = AttachmentStore(settings.workspace, sid)
    async def upload(name, contents):
        async def chunks():
            yield contents
        return await store.upload(name, chunks())
    request_id = asyncio.run(upload("request.json", Path(case["source"]).read_bytes()))["attachment_id"]
    array_id = asyncio.run(upload("input.npz", (tmp_path / "source/input.npz").read_bytes()))["attachment_id"]
    tool = workspace_registry(ExperimentService(settings), sid).snapshot()["register_attachment_dataset"]
    args = dict(attachment_id=request_id, kind=domain + "_case", array_attachments={"input.npz": array_id})
    result = tool.handler(**args)
    assert tool.handler(**args)["id"] == result["id"]
    asset = DataAssets(settings).records.get("dataset", result["id"])
    assert asset["library_id"] == domain and asset["project_id"] == project["id"]
    assert asset["visibility"] == project["data_class"]
    assert case_metadata(asset["source_path"], domain)["grid"] == list(truth.shape)
    assert not list((settings.workspace / "host-jobs").glob("*/*.json"))
    other = projects.create_session(project["id"])["id"]
    with pytest.raises(ValueError, match="published"):
        DataAssets(settings).from_attachment(other, request_id, domain + "_case", {"input.npz": array_id})
    with pytest.raises(ValueError, match="traversal"):
        tool.handler(**{**args, "array_attachments": {"../input.npz": array_id}})


def test_project_dataset_tool_is_root_scoped_and_wls_weights_are_public(tmp_path):
    from cira.agent.workspace_tools import workspace_registry
    root = tmp_path / "project"
    root.mkdir()
    settings = Settings(workspace=tmp_path / "state", data_root=tmp_path / "data",
                        knowledge_root=tmp_path / "knowledge")
    projects = Projects(settings)
    project = projects.open(str(root), trusted=True)
    sid = projects.create_session(project["id"])["id"]
    request, case, _ = imaging_case(root / "source", "deconvolution")
    weights = np.full((8, 8, 2), 2.5)
    np.save(root / "source/weights.npy", weights)
    request["inputs"]["data_weights"] = {"path": "weights.npy"}
    request["fidelity"] = "wls"
    write_json(case["source"], request)
    tool = workspace_registry(ExperimentService(settings), sid).snapshot()["register_project_dataset"]
    registered = tool.handler(path="source/request.json", kind="deconvolution_case")
    assert registered["workflow_dataset"]["kind"] == "deconvolution_case"
    public = stage_case(case, tmp_path / "public", tmp_path)
    np.testing.assert_array_equal(np.load(public.parent / "data_weights.npy"), weights)
    with pytest.raises(PermissionError, match="outside"):
        tool.handler(path="../outside.json", kind="deconvolution_case")
    np.save(root / "source/weights.npy", -weights)
    with pytest.raises(ValueError, match="nonnegative"):
        DataAssets(settings).register(source_path=case["source"], kind="deconvolution_case",
                                      library_id="deconvolution", project_id=project["id"])


def test_report_uses_executed_parameters_without_rewriting_requested_values():
    from cira.domain_flows.reports import parameter_resolution
    run = {"inputs": {"parameter_resolution": {"requested": {"nonnegative": None},
           "effective": {"nonnegative": None, "max_iter": 20},
           "origin_by_field": {"nonnegative": "user_override", "max_iter": "run_control"}}}}
    result = {"validation": {"effective_native_parameters": {"nonnegative": True, "max_iter": 20},
              "native_diagnostics": {"parameter_overrides": {"nonnegative": {"source": "problem_constraints"}}}}}
    actual = parameter_resolution(run, result)
    assert actual["effective"]["nonnegative"] is True
    assert actual["requested"]["nonnegative"] is None
    assert actual["origin_by_field"] == {"nonnegative": "problem_constraints", "max_iter": "run_control"}
    assert run["inputs"]["parameter_resolution"]["effective"]["nonnegative"] is None


@pytest.fixture
def imaging_workspace(tmp_path):
    settings = Settings(workspace=tmp_path / "state", data_root=tmp_path / "data",
                        knowledge_root=tmp_path / "knowledge", project_roots=[tmp_path])
    projects = Projects(settings)
    project = projects.open(str(tmp_path), trusted=True)
    sid = projects.create_session(project["id"])["id"]
    return settings, project, sid, DomainFlows(ExperimentService(settings))


@pytest.mark.parametrize("domain", ["mri", "deconvolution"])
def test_selecting_and_switching_assets_refreshes_only_untouched_evaluation_defaults(imaging_workspace, tmp_path, domain):
    settings, project, sid, flows = imaging_workspace
    draft = flows.draft({"session_id": sid, "library_id": domain})
    assert draft["evaluation_overrides"] == []
    for index, scale in enumerate((4, 8)):
        request, case, _ = imaging_case(tmp_path / str(index), domain)
        mode = "complex" if domain == "mri" else "real"
        request["evaluation"].update(data_range=scale, mode=mode)
        write_json(case["source"], request)
        asset = DataAssets(settings).register(source_path=case["source"], kind=domain + "_case",
                                              library_id=domain, project_id=project["id"])
        edited = WorkflowDraft.saved_fields(draft)
        edited["dataset"] = {**edited["dataset"], "asset_id": asset["id"]}
        draft = flows.draft(edited, draft["id"], draft["revision"])
        assert draft["data_range"] == scale
        assert draft["evaluation_mode"] == mode
        assert draft["evaluation_overrides"] == []


def test_workflow_checks_native_scalar_axes_before_submission(imaging_workspace, tmp_path, monkeypatch):
    settings, project, sid, flows = imaging_workspace
    _, case, _ = imaging_case(tmp_path / 'source', 'deconvolution')
    asset = DataAssets(settings).register(source_path=case['source'], kind='deconvolution_case',
        library_id='deconvolution', project_id=project['id'])
    monkeypatch.setattr(flows.libraries, 'configuration', lambda *args, **kwargs: {
        'variant': 'zero', 'config_schema': {}, 'task_types': ['reconstruction'],
        'spatial_dimensions': [2], 'input_specs': [{'name': 'observation', 'axes': 'y,x'}]})
    draft = flows.draft({'session_id': sid, 'library_id': 'deconvolution',
        'dataset': {'asset_id': asset['id']}, 'methods': [{'algorithm_id': 'cg'}]})
    errors = flows.validate(draft['id'])['field_errors']
    assert any('requires observation axes y,x; received y,x,channel' in e['message'] for e in errors)
    assert not flows.service.store.jobs()


@pytest.mark.parametrize("overrides", [
    {"data_range": 1.0}, {"evaluation_mode": "magnitude"},
    {"data_range": 1.0, "evaluation_mode": "magnitude"},
])
def test_explicit_evaluation_choices_equal_to_fallback_defaults_survive_asset_selection(imaging_workspace, tmp_path, overrides):
    settings, project, sid, flows = imaging_workspace
    draft = flows.draft({"session_id": sid, "library_id": "mri", **overrides})
    request, case, _ = imaging_case(tmp_path / "source")
    request["evaluation"]["mode"] = "complex"
    write_json(case["source"], request)
    asset = DataAssets(settings).register(source_path=case["source"], kind="mri_case",
                                          library_id="mri", project_id=project["id"])
    edited = WorkflowDraft.saved_fields(draft)
    edited["dataset"] = {**edited["dataset"], "asset_id": asset["id"]}
    result = flows.draft(edited, draft["id"], draft["revision"])
    assert result["data_range"] == overrides.get("data_range", 4)
    assert result["evaluation_mode"] == overrides.get("evaluation_mode", "complex")
    assert result["evaluation_overrides"] == sorted(overrides)


def test_legacy_drafts_preserve_evaluation_values_when_origin_is_unknown(imaging_workspace, tmp_path):
    settings, project, sid, flows = imaging_workspace
    draft = flows.draft({"session_id": sid, "library_id": "mri"})
    draft.pop("evaluation_overrides")
    draft = flows.records.put("draft", draft["id"], draft)
    request, case, _ = imaging_case(tmp_path / "source")
    request["evaluation"]["mode"] = "complex"
    write_json(case["source"], request)
    asset = DataAssets(settings).register(source_path=case["source"], kind="mri_case",
                                          library_id="mri", project_id=project["id"])
    edited = WorkflowDraft.saved_fields(draft)
    edited["dataset"] = {**edited["dataset"], "asset_id": asset["id"]}
    result = flows.draft(edited, draft["id"], draft["revision"])
    assert (result["data_range"], result["evaluation_mode"]) == (1.0, "magnitude")
    assert result["evaluation_overrides"] == ["data_range", "evaluation_mode"]


@pytest.mark.parametrize("entry", ["api", "tool"])
def test_partial_edits_record_explicit_values_even_when_unchanged(imaging_workspace, entry):
    settings, _, sid, flows = imaging_workspace
    draft = flows.draft({"session_id": sid, "library_id": "mri"})
    if entry == "api":
        from starlette.testclient import TestClient
        from cira.desktop import create_app
        with TestClient(create_app(settings), base_url="http://localhost") as client:
            response = client.patch("/api/workflow-drafts/" + draft["id"], json={"data_range": 1.0},
                                    headers={"if-match": str(draft["revision"]), "origin": "http://localhost",
                                             "x-research-client": "desktop"})
        assert response.status_code == 200, response.text
    else:
        from cira.agent.workspace_tools import workspace_registry
        tool = workspace_registry(flows.service, sid).snapshot()["propose_scientific_workflow"]
        tool.handler(spec={"data_range": 1.0}, draft_id=draft["id"], revision=draft["revision"])
    result = flows.records.get("draft", draft["id"])
    assert result["evaluation_overrides"] == ["data_range"]


@pytest.mark.parametrize("overrides", [True, 42, [1, "data_range"], {}, "data_range", ["unknown"], [None], [["data_range"]]])
@pytest.mark.parametrize("method", ["POST", "PATCH"])
def test_invalid_evaluation_overrides_are_rejected_before_normalization(imaging_workspace, overrides, method):
    from starlette.testclient import TestClient
    from cira.desktop import create_app
    settings, _, sid, flows = imaging_workspace
    draft = flows.draft({"session_id": sid, "library_id": "mri"})
    route = "/api/workflow-drafts"
    body = {"session_id": sid, "library_id": "mri", "evaluation_overrides": overrides}
    headers = {"origin": "http://localhost", "x-research-client": "desktop"}
    if method == "PATCH":
        route += "/" + draft["id"]
        headers["if-match"] = str(draft["revision"])
    with TestClient(create_app(settings), base_url="http://localhost") as client:
        response = client.request(method, route, json=body, headers=headers)
    assert response.status_code == 400, response.text
    assert "validation error" in response.json()["error"]
    assert flows.records.get("draft", draft["id"]) == draft
    assert len(flows.records.list("draft")) == 1


def test_imaging_request_is_not_reparsed_per_method(imaging_workspace, tmp_path, monkeypatch):
    from cira.resources import imaging_data
    settings, project, sid, flows = imaging_workspace
    _, case, _ = imaging_case(tmp_path / "source")
    asset = DataAssets(settings).register(source_path=case["source"], kind="mri_case",
                                          library_id="mri", project_id=project["id"])
    draft = flows.draft({"session_id": sid, "library_id": "mri", "dataset": {"asset_id": asset["id"]},
                         "methods": [{"algorithm_id": "cg_sense"}] * 3})
    monkeypatch.setattr(flows.libraries, "configuration", lambda *args, **kwargs: {
        "variant": "cartesian", "config_schema": {}, "task_types": ["reconstruction"]})
    original = imaging_data.read_request
    calls = []
    def read(path, domain):
        calls.append(path)
        return original(path, domain)
    monkeypatch.setattr(imaging_data, "read_request", read)
    flows.validate(draft["id"])
    assert len(calls) == 2  # Source validation and one local request context, independent of method count.
    calls.clear()
    DataAssets(settings).inspect(asset["id"])
    assert len(calls) == 1
