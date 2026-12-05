import time
from pathlib import Path

import numpy as np

from ..config import write_json
from ..models import RunResult, RunSpec


def execute(run: RunSpec) -> RunResult:
    """A deterministic orchestration fixture, not a CT/USCT solver."""
    time.sleep(run.parameters["delay"])
    y, x = np.mgrid[-1:1:32j, -1:1:32j]
    truth = ((x * x + 1.7 * y * y) < 0.55).astype(float)
    rng = np.random.default_rng(run.seed + (10000 if run.purpose == "test" else 0))
    reconstruction = truth + rng.normal(0, run.parameters["noise"], truth.shape)
    output = Path(run.output_dir)
    np.save(output / "reconstruction.npy", reconstruction)
    # Public synthetic fixture; never use this path for private real evaluation arrays.
    np.save(output / "synthetic-reference.npy", truth)
    curve = [run.parameters["noise"] + 0.5 / (step + 1) for step in range(8)]
    write_json(output / "curve.json", {"simulated": True, "residual": curve})
    return RunResult(run_id=run.run_id, status="completed", evaluation_status="valid", simulated=True,
                     stop_reason="simulated_iteration_limit", validation={"valid": True, "protocol": run.evaluation.protocol_id},
                     metrics={"image.rmse": float(np.sqrt(np.mean((truth - reconstruction) ** 2)))},
                     artifacts={"reconstruction": str(output / "reconstruction.npy"),
                                "synthetic_reference": str(output / "synthetic-reference.npy"), "curve": str(output / "curve.json")})
