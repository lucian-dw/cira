"""First-arrival observations go to the solver, private truth to the evaluator."""
import json
from types import SimpleNamespace

import h5py
import numpy as np
import pytest

from cira.backends.staging import stage_case
from cira.data_assets import inspect_fttt
from cira.evaluation import evaluate
from cira.config import Settings
from cira.domain_flows.service import DomainFlows
from cira.experiments.service import ExperimentService
from cira.models import EvaluationProtocol


@pytest.mark.parametrize("with_truth", [True, False])
def test_fttt_case_boundary_and_evaluation(tmp_path, with_truth):
    source = tmp_path / "acquisition.h5"
    with h5py.File(source, "w") as out:
        out.attrs.update(record_type="FTTTCase", schema_version="0.1", case_id="ring",
                         metadata_json=json.dumps({"reference_sound_speed_mps": 1500,
                                                   "reference_tof_definition": "distance_over_c0",
                                                   "dataset_id": "ring", "private_phantom": "lesion"}))
        out.create_group("grid").attrs.update(shape=[8, 9], spacing_m=[.001, .001], origin_m=[0., 0.])
        positions = [[0., 0.], [.001, .001]]
        out["geometry/tx_pos_m"] = positions
        out["geometry/rx_pos_m"] = positions
        out["geometry"].attrs["type"] = "ring"
        out["measurement/delta_tof_s"] = np.zeros((2, 2))
        out["measurement/valid_mask"] = ~np.eye(2, dtype=bool)
        out["measurement"].attrs.update(domain="features", observable="first_arrival")
        out.create_group("ground_truth")
        if with_truth:
            out["ground_truth/sound_speed_mps"] = np.full((8, 9), 1511.)

    assert inspect_fttt(source)["reference_available"] == with_truth
    case = {"source": str(source), "native_case_id": "ring",
            "problem": {"modality": "fttt", "unknown": {"units": "m/s"}}}
    public = stage_case(case, tmp_path / "solver", tmp_path)
    with h5py.File(public, "r") as staged:
        assert staged.attrs["record_type"] == "FTTTCase"
        assert staged["measurement"].attrs["observable"] == "first_arrival"
        assert list(staged["ground_truth"]) == []
        metadata = json.loads(staged.attrs["metadata_json"])
        assert "private_phantom" not in metadata
        assert metadata["reference_tof_definition"] == "distance_over_c0"

    reconstruction = tmp_path / "result.h5"
    with h5py.File(reconstruction, "w") as out:
        out["sound_speed_mps"] = np.full((8, 9), 1510.)
    protocol = EvaluationProtocol(protocol_id="fttt", units="m/s", evaluator="inverse.evaluation.v2",
                                  grid=[8, 9], metric="image.rmse", data_range=200.)
    run = SimpleNamespace(inputs=case, backend="fttt", evaluation=protocol, output_dir=str(tmp_path))
    report, artifacts = evaluate(run, reconstruction, tmp_path)
    assert report["evaluation_status"] == ("valid" if with_truth else "unavailable")
    assert report["metrics"] == ({"image.rmse": 1.} if with_truth else {})
    assert np.load(artifacts["diagnostic_array"]).shape == (8, 9)

    settings = Settings(workspace=tmp_path / "harness", knowledge_root=tmp_path / "knowledge", data_root=tmp_path)
    flows = DomainFlows(ExperimentService(settings))
    flow = flows.records.put("workflow", "fttt", {"nodes": {}})
    result = {"run_id": "ring", "status": "completed", "result": {"validation": report}}
    flows._record_evaluation(flow, [result])
    node = flows.read("fttt")["nodes"]["evaluate"]
    assert node["state"] == "succeeded"
    if not with_truth:
        assert node["evaluations"][0]["reason_code"] == "no_ground_truth"
    else:
        wrong_grid = protocol.model_copy(update={"grid": [7, 9]})
        run.evaluation = wrong_grid
        invalid, _ = evaluate(run, reconstruction, tmp_path)
        result["result"]["validation"] = invalid
        flows._record_evaluation(flow, [result])
        failed = flows.read("fttt")["nodes"]["evaluate"]
        assert failed["state"] == "failed" and "grid" in failed["error"]
