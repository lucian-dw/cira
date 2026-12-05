"""The EIT score measures acquisition fit on the retained electrode channels."""
from types import SimpleNamespace

import h5py
import numpy as np
import pytest

from cira.backends.eit_case import PUBLIC_FIELDS, inspect_case, stage
from cira.evaluation import EIT_EVALUATOR, evaluate
from cira.models import EvaluationProtocol


@pytest.mark.parametrize("suffix", [".npz", ".h5"])
def test_public_eit_case_and_masked_voltage_evaluation(tmp_path, suffix):
    fields = dict.fromkeys(PUBLIC_FIELDS, 1)
    fields.update(case_id="tank", nodes=[[0., 0.], [1., 0.], [0., 1.]], triangles=[[0, 1, 2]],
                  voltages_V=[[2., 1.], [4., 20.]], reference_voltages_V=np.ones((2, 2)),
                  measurement_mask=[[True, False], [True, False]], private_photo=[123])
    source = tmp_path / ("tank" + suffix)
    if suffix == ".h5":
        with h5py.File(source, "w") as case:
            for key, value in fields.items():
                case[key] = value
    else:
        np.savez(source, **fields)
    assert inspect_case(source)["valid_measurements"] == 2
    public = stage(source, tmp_path / "solver")
    with np.load(public, allow_pickle=False) as case:
        assert set(case.files) == set(PUBLIC_FIELDS)
    reconstruction = tmp_path / "result.h5"
    with h5py.File(reconstruction, "w") as result:
        result["predicted_voltages_V"] = [[3., 90.], [3., 50.]]
        result["baseline_voltages_V"] = np.full((2, 2), 2.)
        result["conductivity_S_m"] = np.ones(3)
        result["conductivity_image_S_m"] = [[2., 2.], [1., 1.]]
    run = SimpleNamespace(backend="eit", inputs={"source": str(source)}, output_dir=str(tmp_path),
                          evaluation=EvaluationProtocol(protocol_id="eit", units="V", evaluator=EIT_EVALUATOR,
                                                        metric="voltage.rmse", region="measurement_mask"))
    report, artifacts = evaluate(run, reconstruction, tmp_path)
    assert report["metrics"] == {"voltage.rmse": 1., "voltage.difference_rmse": pytest.approx(np.sqrt(2))}
    assert report["evaluation_status"] == "valid"
    assert artifacts["reconstruction"] == str(reconstruction)
    assert np.load(artifacts["diagnostic_array"]).tolist() == [[1., 1.], [2., 2.]]
