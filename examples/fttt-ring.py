"""Generate a small first-arrival HDF5 case with the FTTT numerical environment."""

import argparse
from pathlib import Path

import numpy as np
from ftttbench import (
    FTTTCase, GeometrySpec, GridSpec, GroundTruthSpec, MeasurementSpec, write_case_hdf5,
)
from ftttbench.operators.eikonal import EikonalForward


def ring_case():
    grid = GridSpec(shape=(16, 16), spacing_m=(0.001, 0.001), origin_m=(-0.008, -0.008))
    angles = np.arange(12) * (2 * np.pi / 12)
    positions = 0.0068 * np.column_stack((np.sin(angles), np.cos(angles)))
    geometry = GeometrySpec(tx_pos_m=positions, rx_pos_m=positions, radius_m=0.0068)

    y, x = np.indices(grid.shape)
    speed = np.full(grid.shape, 1500.0)
    speed[((y - 7) / 3) ** 2 + ((x - 8) / 2.5) ** 2 <= 1] = 1440.0
    times = EikonalForward(grid, geometry).forward(1 / speed).reshape(12, 12)
    return FTTTCase(
        case_id="ring12_slow_inclusion",
        grid=grid,
        geometry=geometry,
        measurement=MeasurementSpec(tof_s=times, valid_mask=~np.eye(12, dtype=bool)),
        ground_truth=GroundTruthSpec(sound_speed_mps=speed),
        metadata={"reference_sound_speed_mps": 1500.0, "measurement_provenance": "synthetic",
                  "dataset_id": "synthetic_ellipses"},
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.exists():
        parser.error(f"Output already exists: {args.output}")
    write_case_hdf5(ring_case(), args.output)
