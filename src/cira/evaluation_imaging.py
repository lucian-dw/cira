"""Independent, scale-preserving scoring for complex MRI and real deconvolution."""
import numpy as np

from .backends.io import contained, load_reconstruction
from .resources.imaging_data import read_array, read_case

EVALUATOR = "inverse.evaluation.imaging.v1"


def reference_and_grid(run, data_root):
    path = contained(run.inputs["source"], data_root)
    request, metadata = read_case(path, run.backend)
    evaluation = request.get("evaluation")
    reference = read_array(evaluation["reference"], path.parent) if evaluation else None
    return reference, tuple(metadata["grid"]), metadata["spatial_axes"]


def representation(array, mode):
    if mode == "magnitude":
        return np.abs(array).astype(np.float64)
    if mode == "complex":
        return array.astype(np.complex128)
    if mode != "real" or np.iscomplexobj(array):
        raise ValueError("Real evaluation cannot discard complex components")
    return array.astype(np.float64)


def ssim(image, reference, spatial_axes, data_range):
    """Average valid local windows per batch/channel, never mix their axes."""
    from ._numerics import structural_similarity

    other = [i for i in range(image.ndim) if i not in spatial_axes]
    order = [*other, *spatial_axes]
    shape = tuple(image.shape[i] for i in spatial_axes)
    window = min(7, *shape)
    window -= 1 - window % 2
    if window < 3:
        return None
    images = np.transpose(image, order).reshape((-1, *shape))
    references = np.transpose(reference, order).reshape((-1, *shape))
    return float(np.mean([
        structural_similarity(y, x, data_range=data_range, win_size=window,
                              use_sample_covariance=False)
        for x, y in zip(images, references)
    ]))


def evaluate_arrays(run, reconstruction_path, data_root, report, artifacts, destination):
    protocol = run.evaluation
    if protocol.region != "full_image":
        raise ValueError("Imaging evaluation supports explicitly declared full_image only")
    modes = {"magnitude", "complex"} if run.backend == "mri" else {"real"}
    if protocol.mode not in modes:
        raise ValueError("MRI requires magnitude/complex mode; deconvolution requires real mode")
    reference, shape, spatial_axes = reference_and_grid(run, data_root)
    raw = load_reconstruction(reconstruction_path, root=run.output_dir, modality=run.backend)
    if protocol.mode == "complex" and not np.iscomplexobj(raw):
        raise ValueError("Complex evaluation requires a complex object reconstruction, not magnitude/RSS output")
    if raw.shape != shape or (protocol.grid is not None and tuple(protocol.grid) != shape):
        raise ValueError("Reconstruction/protocol grid does not match the declared case grid")
    if protocol.spatial_axes is not None and protocol.spatial_axes != spatial_axes:
        raise ValueError("Evaluation spatial axes disagree with the declared model")
    if run.inputs["problem"]["unknown"]["units"] != protocol.units:
        raise ValueError("Image/protocol units mismatch")
    path = destination / "diagnostic.npy"
    np.save(path, raw, allow_pickle=False)  # Preserve phase; display is a separate transformation.
    artifacts["diagnostic_array"] = str(path)
    report.update(grid=list(shape), spatial_axes=spatial_axes, units=protocol.units,
                  mode=protocol.mode, alignment="none", intensity_rescaling="none",
                  ssim_definition="local population moments; valid windows up to 7 per spatial axis; independent batches/channels")
    if reference is None:
        report.update(evaluation_status="unavailable", reason_code="no_ground_truth", reason="No private reference; image metrics unavailable")
        return
    if reference.shape != raw.shape:
        raise ValueError("Reconstruction and reference shapes differ")
    image, truth = representation(raw, protocol.mode), representation(reference, protocol.mode)
    difference = np.abs(image - truth)
    mse = float(np.mean(difference ** 2))
    rmse = float(np.sqrt(mse))
    metrics = {"image.rmse": rmse, "image.mse": mse, "image.mae": float(np.mean(difference))}
    special, status = {}, {}
    norm = float(np.linalg.norm(truth))
    if norm:
        metrics["image.relative_l2"] = float(np.linalg.norm(difference) / norm)
    else:
        status["image.relative_l2"] = "zero_reference_norm"
    if protocol.data_range is not None:
        if rmse == 0:
            special["image.psnr"] = "+infinity"
        else:
            metrics["image.psnr"] = float(20 * (np.log10(protocol.data_range) - np.log10(rmse)))
        if protocol.mode != "complex":
            similarity = ssim(image, truth, spatial_axes, protocol.data_range)
            if similarity is not None:
                metrics["image.ssim"] = similarity
            else:
                status["image.ssim"] = "no_complete_spatial_window"
        else:
            status["image.ssim"] = "undefined_for_complex_mode"
    else:
        status.update({"image.psnr": "data_range_not_declared", "image.ssim": "data_range_not_declared"})
    if any(not np.isfinite(value) for value in metrics.values()):
        raise ValueError("Metric arithmetic produced a non-finite value")
    report.update(metrics=metrics, metric_special_values=special, metric_status=status)
    if protocol.metric not in metrics and protocol.metric not in special:
        report.update(evaluation_status="unavailable", reason=status.get(protocol.metric, "metric_unavailable"))
    else:
        report.update(evaluation_status="valid", valid=True)
