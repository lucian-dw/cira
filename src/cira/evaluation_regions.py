"""Evaluation-only regions, matching BenchLab's boundary-connected water rule.

These masks are derived from reference data after reconstruction. They are never
passed to the numerical solver or used for stopping. The evaluator has no runtime
dependency on the algorithm library or its reported image scores.
"""
import numpy as np


def foreground_mask(truth, background_value, tolerance):
    from ._numerics import binary_propagation

    if truth.ndim != 2:
        raise ValueError('Foreground evaluation requires a 2D reference image')
    background = np.abs(truth - background_value) <= tolerance
    seeds = np.zeros(truth.shape, dtype=bool)
    seeds[[0, -1], :] = background[[0, -1], :]
    seeds[:, [0, -1]] = background[:, [0, -1]]
    return ~binary_propagation(seeds, mask=background)


def region_scores(image, truth, mask, data_range):
    """Use complete SSIM windows, never fill background into the region score."""
    result = {'pixels': int(mask.sum()), 'metrics': {}, 'metric_special_values': {},
              'metric_status': {}}
    if not mask.any():
        result.update(status='unavailable', reason='empty_region')
        return result
    rmse = float(np.sqrt(np.mean((image[mask] - truth[mask]) ** 2)))
    if not np.isfinite(rmse):
        raise ValueError('Metric arithmetic produced a non-finite value')
    result['metrics']['image.rmse'] = rmse
    result['metric_status']['image.rmse'] = 'available'
    if data_range is None:
        result['metric_status'].update({'image.psnr': 'data_range_not_declared',
                                       'image.ssim': 'data_range_not_declared'})
    else:
        if rmse == 0:
            result['metric_special_values']['image.psnr'] = '+infinity'
        else:
            result['metrics']['image.psnr'] = float(20 * (np.log10(data_range) - np.log10(rmse)))
        result['metric_status']['image.psnr'] = 'available'
        ssim = None
        if truth.ndim == 2:
            from ._numerics import binary_erosion_box, structural_similarity

            rows, cols = np.where(mask)
            crop = (slice(rows.min(), rows.max() + 1), slice(cols.min(), cols.max() + 1))
            window = min(7, *truth[crop].shape)
            window -= 1 - window % 2
            if window >= 3:
                interior = binary_erosion_box(mask[crop], window)
                if interior.any():
                    fill = float(np.median(truth[mask]))
                    _, similarity = structural_similarity(
                        np.where(mask[crop], truth[crop], fill),
                        np.where(mask[crop], image[crop], fill), data_range=data_range,
                        win_size=window, full=True)
                    ssim = float(similarity[interior].mean())
        if ssim is not None:
            result['metrics']['image.ssim'] = ssim
        result['metric_status']['image.ssim'] = (
            'available' if ssim is not None else 'unavailable_no_complete_window')
    result['status'] = 'available'
    return result


def regional_evaluation(image, truth, protocol):
    regions = {'full_image': region_scores(image, truth, np.ones(truth.shape, dtype=bool),
                                           protocol.data_range)}
    mask = None
    if protocol.background_value is not None and truth.ndim == 2:
        mask = foreground_mask(truth, protocol.background_value, protocol.background_tolerance)
        regions['foreground'] = region_scores(image, truth, mask, protocol.data_range)
        regions['foreground'].update(
            definition='BenchLab tissue_external_water_v1',
            mask_source='reference_boundary_connected_background_evaluation_only',
            background_value=protocol.background_value,
            background_tolerance=protocol.background_tolerance,
            connectivity=4, used_for_reconstruction_or_stopping=False)
        if mask.any():
            baseline = float(np.sqrt(np.mean((truth[mask] - protocol.background_value) ** 2)))
            error = regions['foreground']['metrics']['image.rmse']
            regions['foreground']['background_initialization'] = {
                'baseline_rmse': baseline, 'absolute_rmse_improvement': baseline - error,
                'relative_rmse_improvement': (baseline - error) / baseline if baseline else None}
        water = ~mask
        regions['background'] = {'status': 'available' if water.any() else 'unavailable',
                                 'pixels': int(water.sum()), 'metrics': {}}
        if water.any():
            error = image[water] - truth[water]
            regions['background']['metrics'] = {
                'image.rmse': float(np.sqrt(np.mean(error ** 2))),
                'image.bias': float(np.mean(error))}
    else:
        regions['foreground'] = {'status': 'unavailable',
                                 'reason': 'foreground_background_rule_not_declared', 'metrics': {}}
    return regions, mask
