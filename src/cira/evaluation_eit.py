"""Evaluate EIT predictions against the frozen acquisition and its channel mask."""
import h5py
import numpy as np

from .backends.eit_case import public_data
from .backends.io import contained, h5node, numeric


def evaluate_voltages(run, reconstruction_path, data_root, report, artifacts, destination):
    protocol = run.evaluation
    if (protocol.metric, protocol.units, protocol.region) != ("voltage.rmse", "V", "measurement_mask"):
        raise ValueError("EIT evaluation requires boundary-voltage RMSE (V) on retained channels")
    source = contained(run.inputs["source"], data_root)
    reconstruction = contained(reconstruction_path, run.output_dir)
    case = public_data(source)
    with h5py.File(reconstruction) as result:
        observed = case["voltages_V"]
        reference = case["reference_voltages_V"]
        mask = case["measurement_mask"]
        predicted = numeric(h5node(result, "predicted_voltages_V")[()], "predicted voltages")
        baseline = numeric(h5node(result, "baseline_voltages_V")[()], "baseline voltages")
        if (mask.dtype.kind != "b" or mask.ndim != 2 or not mask.any()
                or any(x.shape != mask.shape for x in (observed, reference, predicted, baseline))):
            raise ValueError("EIT evaluation requires matching voltages and a nonempty channel mask")
        sigma = numeric(h5node(result, "conductivity_S_m")[()], "mesh conductivity")
        if sigma.shape != (len(case["nodes"]),) or np.any(sigma <= 0):
            raise ValueError("Expected positive conductivity at each acquisition mesh node")
        image = numeric(h5node(result, "conductivity_image_S_m")[()], "conductivity raster")
        if image.ndim != 2:
            raise ValueError("Expected a two-dimensional conductivity raster")
    residual = predicted - observed
    difference = residual - (baseline - reference)
    metrics = {"voltage.rmse": float(np.sqrt(np.mean(residual[mask] ** 2))),
               "voltage.difference_rmse": float(np.sqrt(np.mean(difference[mask] ** 2)))}
    if not np.isfinite(list(metrics.values())).all():
        raise ValueError("Nonfinite EIT voltage residual")
    report.update(evaluation_status="valid", valid=True, metrics=metrics, units="V",
                  primary_region="measurement_mask", observation_diagnostics={
                      "status": "available", "source": "native predictions compared with frozen acquisition",
                      "domain": "boundary_voltage", "units": "V", "independently_verified": True,
                      "statistics": {**metrics, "retained_measurements": int(mask.sum())}})
    # The native raster starts at maximum y; Harness panels use increasing y.
    diagnostic = destination / "diagnostic.npy"
    np.save(diagnostic, image[::-1], allow_pickle=False)
    residuals = destination / "voltage-residuals.npz"
    np.savez_compressed(residuals, residual=residual, mask=mask)
    artifacts.update(diagnostic_array=str(diagnostic), voltage_residuals=str(residuals),
                     reconstruction=str(reconstruction))
