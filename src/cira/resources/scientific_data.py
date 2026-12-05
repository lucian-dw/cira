"""Executed by a library's Python, not by the frozen desktop interpreter."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys


def main():
    request = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    plan = request["plan"]
    code = Path(plan["binding"]["source_path"]) / (
        "src" if plan["library_id"] in {"usct", "fttt", "eit"} else ""
    )
    win_compat = Path(__file__).resolve().parent / "win_compat"
    pythonpath = [str(code)]
    if os.name == "nt" and win_compat.is_dir():
        pythonpath.append(str(win_compat))
        if str(win_compat) not in sys.path:
            sys.path.append(str(win_compat))
    sys.path.insert(0, str(code))
    os.environ["PYTHONPATH"] = os.pathsep.join(pythonpath)
    target = Path(request["output"])
    target.mkdir(parents=True, exist_ok=True)
    dataset, observation = plan["dataset"], plan["observation"]
    source = request.get("source_path")

    def run(*args):
        subprocess.run([sys.executable, *map(str, args)], check=True)

    action = request.get("action", "prepare")
    if action.startswith("kwave_"):
        script = Path(request["checkout"]) / "scripts/simulate_kwave.py"
        part = action.split("_", 1)[1]
        if part == "prepare":
            run(
                script,
                part,
                "--case",
                source,
                "--out",
                target,
                "--transducers",
                dataset["transducers"],
                "--reference-sound-speed-mps",
                dataset["reference_sound_speed_mps"],
                "--density-kg-per-m3",
                observation.get("density_kg_per_m3", 1000),
                "--source-frequency",
                observation.get("source_frequency_hz", 200000),
                "--max-frequency",
                observation.get("maximum_frequency_hz", 250000),
            )
        elif part == "simulate":
            run(
                script,
                part,
                "--out",
                target,
                "--matlab",
                observation["matlab"],
                "--kwave-path",
                observation["kwave_path"],
                "--backend",
                observation.get("kwave_backend", "cpu"),
            )
        else:
            run(
                script,
                part,
                "--out",
                request.get("acquisition_directory", str(target)),
                "--case-file",
                request.get("case_file", "pressure_case.h5"),
                "--tof-method",
                observation["picker"],
                "--speed-bounds-mps",
                *observation.get("speed_bounds_mps", [1300, 1700]),
                "--image-shape",
                *dataset["shape"],
                "--frequencies",
                *observation["frequencies_hz"],
            )
        if part != "extract":
            return
        source = str(
            Path(request.get("acquisition_directory", str(target)))
            / request.get("case_file", "pressure_case.h5")
        )
        dataset = {**dataset, "kind": "case"}
    if plan["library_id"] in {"mri", "deconvolution"}:
        # This script executes in the library environment, without harness imports.
        sys.path.insert(0, str(Path(__file__).parent))
        from imaging_data import prepare_case
        digest = (plan.get("asset") or {}).get("source_identity", {}).get("sha256")
        records = [prepare_case(source, target, plan["library_id"], source_digest=digest)]
    elif plan["library_id"] == "eit":
        from eitbench import load_case
        from eitbench.core.io import save_case
        case = load_case(source)
        path = save_case(case, target / "input.npz")
        records = [{
            "source": str(path), "native_case_id": case.case_id, "partition": "validation",
            "problem": {"modality": "eit", "unknown": {"quantity": "conductivity", "units": "S/m"},
                        "observation": {"domain": "boundary_voltage", "units": "V"},
                        "forward_model": {"model_id": "p1_fem"}},
            "views": {"boundary_voltage": str(path)}, "reference_status": "unavailable",
        }]
    elif plan["library_id"] == "fttt":
        from ftttbench.core.io import read_case_hdf5
        path = target / "input.h5"
        shutil.copyfile(source, path)
        case = read_case_hdf5(path)
        records = [{
            "source": str(path), "native_case_id": case.case_id, "partition": "validation",
            "problem": {"modality": "fttt", "unknown": {"quantity": "sound_speed", "units": "m/s"},
                        "observation": {"domain": "features", "units": "s"},
                        "forward_model": {"model_id": "eikonal_first_arrival"}},
            "views": {"features": str(path)}, "grid": list(case.grid.shape),
            "reference_sound_speed_mps": case.metadata.get("reference_sound_speed_mps"),
            "reference_status": "available" if case.ground_truth.sound_speed_mps is not None else "unavailable",
        }]
    elif plan["library_id"] == "ct":
        path = Path(source)
        catalog = json.loads(path.read_text(encoding="utf-8"))
        original = path
        for entry in catalog["cases"]:
            relative = Path(entry["path"])
            case_source = (original.parent / relative).resolve()
            case_target = (target / relative).resolve()
            if (relative.is_absolute() or not case_source.is_relative_to(original.parent.resolve())
                    or not case_target.is_relative_to(target.resolve())):
                raise ValueError("CT catalog case path escapes the declared dataset/output")
            # A symlinked child must not import unrelated local files.
            if any(p.is_symlink() and not p.resolve().is_relative_to(case_source)
                   for p in case_source.rglob("*")):
                raise ValueError("CT case contains an external symbolic link")
            shutil.copytree(case_source, case_target, dirs_exist_ok=True)
        path = target / "catalog.json"
        path.write_text(json.dumps(catalog, ensure_ascii=False), encoding="utf-8")
        records = []
        for entry in catalog["cases"]:
            metadata = json.loads((target / entry["path"] / "case.json").read_text(encoding="utf-8"))
            truth = metadata.get("ground_truth", {})
            records.append({
                "case_id": entry["case_id"],
                "source": str(path),
                "native_case_id": entry["case_id"],
                "partition": "validation",
                "problem": {
                    "modality": "ct",
                    "unknown": {"quantity": truth.get("quantity", "attenuation"),
                                "units": truth.get("unit", "normalized")},
                    "observation": {"domain": "line_integral"},
                },
                "public_data_range": plan["data_range"],
                "public_image_bounds": dataset.get("public_image_bounds") or metadata.get("public_image_bounds"),
            })
    else:
        paths = []
        if observation["strategy"] == "import_pressure":
            args = [
                "-m",
                "usctbench.cli",
                "data",
                "import-pressure",
                "--input",
                source,
                "--out",
                str(target / "imported.h5"),
                "--channel-axes",
                observation["channel_axes"],
                "--reference-sound-speed-mps",
                str(dataset["reference_sound_speed_mps"]),
            ]
            if observation["frequencies_hz"]:
                args += ["--frequencies-hz", *map(str, observation["frequencies_hz"])]
            if observation["water_dataset"]:
                args += ["--water-dataset", observation["water_dataset"]]
            if observation.get("grid_file"):
                grid = plan.get("input_files", {}).get("grid_file", {}).get("source_path", observation["grid_file"])
                args += ["--grid", grid]
            run(*args)
            paths = [target / "imported.h5"]
        elif dataset["kind"] == "case":
            dest = target / "input.h5"
            shutil.copy2(source, dest)
            paths = [dest]
        else:
            args = [
                "-m",
                "usctbench.cli",
                "data",
                "prepare",
                "--dataset",
                dataset["kind"],
                "--out",
                str(target),
                "--shape",
                *map(str, dataset["shape"]),
                "--n-transducers",
                str(dataset["transducers"]),
                "--reference-sound-speed-mps",
                str(dataset["reference_sound_speed_mps"]),
            ]
            if dataset["kind"] != "synthetic":
                args += ["--root", source]
            if dataset["spacing_m"]:
                args += ["--spacing-m", *map(str, dataset["spacing_m"])]
            if dataset["kind"] == "property_map":
                for name in ("dataset_name", "sample_index", "source_spacing_m", "field_of_view_m",
                             "ring_radius_m", "ring_center_m", "ring_start_angle_deg", "crop_pixels",
                             "water_padding_pixels", "sample_axis", "image_axes", "sound_speed_units"):
                    value = dataset.get(name)
                    if value is not None:
                        args += ["--" + name.replace("_", "-")]
                        args += list(map(str, value)) if isinstance(value, list) else [str(value)]
                for name in ("flip_y", "flip_x"):
                    if dataset.get(name):
                        args += ["--" + name.replace("_", "-")]
                if not dataset.get("anti_alias", True):
                    args += ["--no-anti-alias"]
            if dataset["kind"] == "openbreastus":
                if dataset.get("source_spacing_m"):
                    args += ["--source-spacing-m", *map(str, dataset["source_spacing_m"])]
                args += [
                    "--files",
                    *dataset["files"],
                    "--dataset-name",
                    dataset["dataset_name"],
                    "--sample-axis",
                    str(dataset["sample_axis"]),
                    "--sample-indices",
                    *map(str, dataset["sample_indices"]),
                    "--image-axes",
                    dataset["image_axes"],
                    "--sound-speed-units",
                    dataset["sound_speed_units"],
                ]
            run(*args)
            paths = [
                Path(r["path"])
                for r in json.loads((target / "manifest.json").read_text(encoding="utf-8"))["cases"]
            ]
            paths = [p if p.is_absolute() else target / p for p in paths]
        records = []
        from usctbench.core.io import read_case_hdf5

        for path in paths:
            case = read_case_hdf5(path)
            wants_tof = any(
                "features"
                in (
                    m.get("native_description", {}).get("required_observation_domains")
                    or []
                )
                for m in plan["methods"]
            )
            if (
                wants_tof
                and case.measurement.domain == "frequency"
                and case.measurement.delta_tof_s is None
                and observation.get("pulse_duration_s")
            ):
                import numpy as np
                from usctbench.data.arrival import water_relative_delays

                m = case.measurement
                distances = np.linalg.norm(
                    case.geometry.tx_pos_m[:, None] - case.geometry.rx_pos_m[None],
                    axis=-1,
                )
                delta, valid, weights, qc = water_relative_delays(
                    m.time_data,
                    m.water_reference_time,
                    m.time_axis_s,
                    distances,
                    reference_speed_mps=case.metadata.get(
                        "reference_sound_speed_mps", dataset["reference_sound_speed_mps"]
                    ),
                    speed_bounds=observation.get("speed_bounds_mps", [1300, 1700]),
                    pulse_duration_s=observation["pulse_duration_s"],
                    picker=observation["picker"],
                )
                m.delta_tof_s = np.where(valid, delta, np.nan)
                m.ray_weights = np.where(valid, weights, 0)
                m.valid_mask = valid if m.valid_mask is None else m.valid_mask & valid
                case.metadata["arrival_qc"] = qc
            wave_methods = [m for m in plan["methods"] if m["algorithm_id"] == "fwi_wust"]
            if action == "kwave_extract" and wave_methods:
                from usctbench.data.domains import pad_water_domain
                from usctbench.core.io import write_case_hdf5
                case = pad_water_domain(case, pml_m=max(m["parameters"]["pml_m"] for m in wave_methods),
                                       density_kg_per_m3=observation["density_kg_per_m3"])
                path = target / "computational-pressure.h5"
                write_case_hdf5(case, path)
            views = {case.measurement.domain: str(path)}
            if (
                case.measurement.domain == "frequency"
                and case.measurement.delta_tof_s is not None
            ):
                from usctbench.core.io import write_case_hdf5

                feature = case.model_copy(deep=True)
                feature.measurement.domain = "features"
                feature_path = path.with_name(path.stem + "-tof.h5")
                write_case_hdf5(feature, feature_path)
                views["features"] = str(feature_path)
            records.append(
                {
                    "source": str(path),
                    "native_case_id": case.case_id,
                    "partition": "validation",
                    "problem": {
                        "modality": "usct",
                        "unknown": {"quantity": "sound_speed", "units": "m/s"},
                        "observation": {
                            "domain": observation["domain"]
                            if action == "kwave_extract"
                            else case.measurement.domain
                        },
                        "forward_model": {
                            "model_id": "straight_ray_surrogate"
                            if observation["strategy"] == "surrogate_tof"
                            else "imported_observation"
                        },
                    },
                    "views": views,
                    "grid": list(case.grid.shape),
                    "computational_domain": case.metadata.get("computational_domain"),
                    "reference_sound_speed_mps": case.metadata.get("reference_sound_speed_mps"),
                    **({"simulation_qc": case.metadata.get("simulation_qc")}
                       if action == "kwave_extract" else {}),
                    "reference_status": "available"
                    if case.ground_truth.sound_speed_mps is not None
                    else "unavailable",
                }
            )
    (target / "receipt.json").write_text(
        json.dumps(
            {
                "cases": records,
                "origin": dataset["kind"],
                "observation": observation,
                "physics_scope": "kwave_2d_lossless_constant_density"
                if action == "kwave_extract"
                else "model_matched_straight_ray_surrogate"
                if observation["strategy"] == "surrogate_tof"
                else "user_supplied_observations",
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
