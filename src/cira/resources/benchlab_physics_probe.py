"""Standalone probe of the installed straight-ray operator and quadratic loss."""

import json
import sys
import numpy as np


def main():
    from usctbench.core.io import read_case_hdf5
    from usctbench.operators.straight_ray import StraightRayProjector

    case = read_case_hdf5(sys.argv[1])
    projector = StraightRayProjector.from_case(case)
    observed = np.asarray(case.measurement.delta_tof_s).reshape(-1)
    valid = np.isfinite(observed)
    if case.measurement.valid_mask is not None:
        valid &= case.measurement.valid_mask.reshape(-1)
    matrix = projector.matrix[valid]
    forward = lambda x: np.asarray(matrix @ x.reshape(-1))
    adjoint = lambda y: np.asarray(matrix.T @ y).reshape(case.grid.shape)
    rng = np.random.default_rng(0)
    u = rng.normal(size=case.grid.shape)
    v = rng.normal(size=int(valid.sum()))
    lhs = float(np.vdot(forward(u), v))
    rhs = float(np.vdot(u, adjoint(v)))
    adjoint_error = abs(lhs - rhs) / max(abs(lhs), abs(rhs), 1e-30)
    direction = rng.normal(size=case.grid.shape)
    direction /= np.linalg.norm(direction)
    objective = lambda x: float(0.5 * np.linalg.norm(forward(x) - observed[valid]) ** 2)
    epsilon = 1e-4
    finite_difference = (
        objective(u + epsilon * direction) - objective(u - epsilon * direction)
    ) / (2 * epsilon)
    analytic = float(np.vdot(adjoint(forward(u) - observed[valid]), direction))
    gradient_error = abs(finite_difference - analytic) / max(
        abs(finite_difference), abs(analytic), 1e-30
    )
    result = {
        "admitted": adjoint_error < 1e-9 and gradient_error < 1e-5,
        "profile_id": "usct-straight-development-v1",
        "checks": {
            "adjoint": {"relative_error": adjoint_error, "tolerance": 1e-9},
            "gradient": {"relative_error": gradient_error, "tolerance": 1e-5},
        },
        "spacing": list(case.grid.spacing_m),
        "origin": list(case.grid.origin_m),
        "device": "cpu",
        "scope": "installed straight-ray forward/adjoint and quadratic observation loss; solver priors and GPU kernels are separate checks",
    }
    if len(sys.argv) > 2:
        from usctbench.evaluation.data import residual_statistics
        reconstruction = np.load(sys.argv[2], allow_pickle=False)
        reference = float(case.metadata["reference_sound_speed_mps"])
        predicted = projector.forward(1 / reconstruction - 1 / reference)
        residual = predicted - observed
        residual[~valid] = 0
        result.update(
            residual=residual.reshape(projector.ray_shape).tolist(),
            valid_mask=valid.reshape(projector.ray_shape).tolist(),
            residual_statistics=residual_statistics(predicted, observed, mask=valid),
        )
    print(json.dumps(result, allow_nan=False))


if __name__ == "__main__":
    main()
