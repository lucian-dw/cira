"""Read-only deep inspection tables and public dataset guide for the dataset board."""

from collections import Counter
from functools import lru_cache
import json
import math
import os
from pathlib import Path
from zipfile import BadZipFile

from .backends.eit_case import PUBLIC_FIELDS as _EIT_BASE_PUBLIC_FIELDS
from .backends.imaging import provider_id
from .backends.io import h5node
from .projects import Projects
from .scientific_store import Records


_MAX_CATALOG_BYTES = 8 * 1024 * 1024
_MAX_CASE_JSON_BYTES = 2 * 1024 * 1024
_MAX_ROWS = 100
_MAX_SCAN_FILES = 5000
_MAX_STATS_ELEMENTS = 4_000_000
_ARRAY_SUFFIXES = {".npy", ".npz", ".h5", ".hdf5", ".mat"}

_CT_COLUMNS = (
    ("case_id", "案例 ID"),
    ("split", "划分"),
    ("dimension", "维数"),
    ("geometry_type", "采集几何"),
    ("observation_domain", "观测域"),
    ("observation_model", "观测模型"),
    ("reference_kind", "参考数据"),
)
_ARRAY_COLUMNS = (("name", "数组名称"), ("shape", "形状"), ("dtype", "数据类型"))
_FILE_COLUMNS = (("name", "相对路径"), ("format", "格式"), ("size", "文件大小"))

_MATLAB_ITEMSIZE = {
    "double": 8, "single": 4, "logical": 1, "char": 2,
    "int8": 1, "uint8": 1, "int16": 2, "uint16": 2,
    "int32": 4, "uint32": 4, "int64": 8, "uint64": 8,
}
_TRUTH_SEGMENTS = {
    "ground_truth", "truth", "gt", "reference", "reference_image",
    "true_conductivity", "sigma_true", "x_true",
}
_EIT_PUBLIC_FIELDS = set(_EIT_BASE_PUBLIC_FIELDS) | {"data_kind"}
_GEOMETRY_NAMES = {
    "nodes", "triangles", "boundary_edges", "electrode_ids",
    "tx_pos_m", "rx_pos_m", "trajectory", "angles_rad", "vectors", "positions", "grid",
}
_OBSERVATION_NAMES = {
    "kspace", "observation", "voltages_v", "reference_voltages_v", "currents_a",
    "measurement_matrix", "y_observed", "y_clean", "sinogram", "tof_s", "delta_tof_s",
    "tof_first_arrival_s", "tof_xcorr_s", "phase_slope_delay_s", "freq_data",
    "time_data", "pressure", "water_reference", "water_reference_time",
}
_PHYSICS_NAMES = {
    "sos", "sound_speed", "sound_speed_mps", "c", "c0", "den", "density",
    "att", "attenuation", "psf", "initial_psf", "sensitivity_maps", "calibration_data",
    "thickness_m", "contact_impedance_ohm_m2", "background_conductivity_s_m",
    "frequencies_hz", "time_axis_s", "source_spectrum", "source_wavelet",
    "initial_estimate", "organ_speed",
}
_PHANTOM_KINDS = {"nbpslice2d", "openbreastus", "property_map"}
_DATASET_KIND_LABELS = {
    "openbreastus": "OpenBreastUS",
    "nbpslice2d": "NBPSlice2D",
    "property_map": "数值声速图",
    "case": "已有观测算例",
    "pressure": "声压 / 波场数据",
    "ct_case": "CT 投影目录",
    "eit_case": "EIT 边界电压算例",
    "fttt_case": "FTTT 首达走时算例",
    "mri_case": "MRI k-space 任务",
    "deconvolution_case": "图像反卷积任务",
}
_PROVIDER_LABELS = {
    "usct": "USCT BenchLab",
    "ct": "imaging-lab",
    "fttt": "FTTT BenchLab",
    "eit": "EIT BenchLab",
}
_MODALITY_WORKFLOWS = {
    "ct": ("ct_case", "existing", "line_integral", ["CT 线积分重建（FBP / SART / CGLS / 迭代正则化）"]),
    "mri": ("mri_case", "existing", "kspace", ["MRI 欠采样 k-space 重建（CG-SENSE / 压缩感知）"]),
    "deconvolution": ("deconvolution_case", "existing", "image", ["图像反卷积复原（Richardson-Lucy / Wiener / 正则化迭代）"]),
    "fttt": ("fttt_case", "existing", "features", ["首达走时声速层析（INR / 迭代层析）"]),
    "eit": ("eit_case", "existing", "boundary_voltage", ["边界电压电导率重建（CEM / L-BFGS-B TV）"]),
}


@lru_cache(maxsize=1)
def _load_public_datasets():
    path = Path(__file__).resolve().parent / "resources" / "public-datasets.json"
    return json.loads(path.read_text(encoding="utf-8"))


def public_datasets_catalog():
    """Return the curated static public dataset reference catalog."""
    data = _load_public_datasets()
    return {
        "schema_version": data.get("schema_version", "1.0"),
        "domains": [dict(item) for item in data.get("domains", [])],
        "datasets": [dict(item) for item in data.get("datasets", [])],
    }


def _table(kind, columns, rows, *, truncated=False):
    return {
        "kind": kind,
        "columns": [{"key": key, "label": label} for key, label in columns],
        "rows": rows,
        "truncated": truncated,
    }


def _safe_float(value):
    try:
        num = float(value.item() if hasattr(value, "item") else value)
        return num if math.isfinite(num) else None
    except (TypeError, ValueError):
        return None


def _format_num(value):
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, int):
        return f"{value:,}"
    if isinstance(value, float):
        if not math.isfinite(value):
            return str(value)
        abs_v = abs(value)
        if abs_v == 0:
            return "0"
        return f"{value:.3g}" if (abs_v >= 1e4 or abs_v < 1e-3) else f"{value:.4g}"
    return str(value)


def _format_shape(shape):
    if not isinstance(shape, (list, tuple)):
        return "—"
    return " × ".join(str(v) for v in shape) if shape else "标量"


def _format_size(num_bytes):
    if num_bytes is None or num_bytes < 0:
        return "—"
    units = ("B", "KiB", "MiB", "GiB", "TiB")
    unit = min(int(math.log2(num_bytes) // 10), len(units) - 1) if num_bytes > 0 else 0
    return f"{num_bytes / (1024 ** unit):.1f} {units[unit]}" if unit > 0 else f"{int(num_bytes)} B"


def _estimated_bytes(shape, dtype_str):
    if not dtype_str or not isinstance(shape, (list, tuple)) or any(not isinstance(n, int) or n < 0 for n in shape):
        return None
    count = math.prod(shape) if shape else 1
    lower = str(dtype_str).strip().lower()
    if lower in _MATLAB_ITEMSIZE:
        return count * _MATLAB_ITEMSIZE[lower]
    try:
        import numpy as np
        return int(count * np.dtype(dtype_str).itemsize)
    except (TypeError, ValueError):
        return None


def _classify_array(name, library_id, dataset_kind):
    raw = str(name or "").strip("/")
    lower = raw.lower()
    segments = [part for part in lower.replace("\\", "/").split("/") if part]
    leaf = segments[-1] if segments else lower

    is_phantom = dataset_kind in _PHANTOM_KINDS
    if not is_phantom:
        if any(seg in _TRUTH_SEGMENTS for seg in segments):
            return "truth", "参考真值（受保护）", True
        if library_id == "eit" and raw not in _EIT_PUBLIC_FIELDS and "conductivity" in lower and "background" not in lower:
            return "truth", "参考真值（受保护）", True

    if any(token in lower for token in ("mask", "weight", "roi")):
        return "mask", "掩码 / 权重", False
    if lower.startswith(("geometry/", "grid/")) or leaf in _GEOMETRY_NAMES:
        return "geometry", "采集几何 / 网格", False
    if lower.startswith("measurement/") or leaf in _OBSERVATION_NAMES:
        return "observation", "观测数据", False
    if is_phantom or leaf in _PHYSICS_NAMES:
        return "physics", "物理参数 / 介质", False
    return "other", "其他数组", False


def _summarize_public_array(arr, *, role, name="", library_id=""):
    import numpy as np

    arr = np.asarray(arr)
    size = int(arr.size)
    if size == 0:
        return "空数组", None
    if size > _MAX_STATS_ELEMENTS:
        return f"数组较大（{size:,} 元素），仅头信息", None

    if arr.dtype.kind == "b" or (role == "mask" and arr.dtype.kind in "iu" and int(np.min(arr)) >= 0 and int(np.max(arr)) <= 1):
        valid = int(np.count_nonzero(arr))
        ratio = valid / size
        if library_id == "mri" and "sampling_mask" in name.lower() and ratio > 0:
            return f"采样率 {ratio * 100:.1f}%（{1 / ratio:.2g}× 加速）", None
        return f"有效 {valid:,} / {size:,}（{ratio * 100:.1f}%）", None

    if arr.dtype.kind in "iufc":
        is_complex = arr.dtype.kind == "c"
        finite = np.isfinite(arr)
        nonfinite = int(size - np.count_nonzero(finite))
        if nonfinite == size:
            label = "全部为非有限复数值" if is_complex else "全部为非有限值"
            return label, f"公开数组 {name} 全部为 NaN/Inf"
        vals = np.abs(arr[finite]) if is_complex else arr[finite]
        prefix = "复数幅值" if is_complex else "范围"
        note = f"{prefix} {_format_num(float(vals.min()))} ~ {_format_num(float(vals.max()))}"
        if nonfinite:
            return f"{note} · 含 {nonfinite:,} 个非有限值", f"公开数组 {name} 含 {nonfinite:,} 个 NaN/Inf"
        return f"{note} · 有限值正常", None

    return f"非数值类型（{arr.dtype}）", None


def _h5_scalar_attr(obj, key, default=None):
    if key not in obj.attrs:
        return default
    val = obj.attrs[key]
    if isinstance(val, bytes):
        return val.decode("utf-8", errors="replace")
    return val.tolist() if hasattr(val, "tolist") else val


def _build_array_details(rows, library_id, dataset_kind, *, stats_by_name=None):
    stats_by_name = stats_by_name or {}
    details = []
    for row in rows:
        name = row.get("name") or ""
        role, role_label, protected = _classify_array(name, library_id, dataset_kind)
        details.append({
            "name": name,
            "role": role,
            "role_label": role_label,
            "estimated_bytes": _estimated_bytes(row.get("shape"), row.get("dtype")),
            "summary": "已隔离，不读取数值" if protected else stats_by_name.get(name, "仅头信息"),
            "protected": protected,
        })
    return details


def _data_role_info(record, extra=None):
    extra = extra or {}
    kind = record.get("kind") or ""
    library_id = record.get("library_id") or ""
    if kind in _PHANTOM_KINDS:
        return "reference_model", "参考模体（需生成观测）"
    if library_id == "eit" or kind == "eit_case":
        dk = str(extra.get("data_kind") or "").lower()
        if any(k in dk for k in ("meas", "real", "tank")):
            return "measured_observation", "实测边界电压观测"
        if any(k in dk for k in ("sim", "synth")):
            return "simulated_observation", "模拟边界电压观测"
        return "observation", "边界电压观测算例"
    if library_id == "fttt" or kind == "fttt_case":
        prov = str(extra.get("measurement_provenance") or "").lower()
        if any(k in prov for k in ("meas", "real")):
            return "measured_observation", "实测首达走时观测"
        if any(k in prov for k in ("synth", "sim")):
            return "simulated_observation", "模拟首达走时观测"
        return "observation", "首达走时观测算例"
    if kind == "case":
        domain = extra.get("measurement_domain")
        if domain == "frequency":
            return "observation", "频域波场观测算例"
        if domain == "features":
            return "observation", "走时特征观测算例"
        return "observation", "封装观测算例"
    role_map = {
        "ct": "CT 线积分投影数据",
        "mri": "MRI k-space 观测任务",
        "deconvolution": "退化图像与反卷积任务",
    }
    if library_id in role_map:
        return "observation", role_map[library_id]
    if kind == "pressure":
        return "observation", "频域 / 时域声压观测"
    return "observation", "已登记科学数据"


def _compatibility(settings, record, *, measurement_domain=None):
    library_id = record.get("library_id") or ""
    kind = record.get("kind") or ""
    can_create = record.get("visibility") != "private_test"
    suggested, notes, draft_preset = [], [], None

    if library_id == "usct":
        if kind in _PHANTOM_KINDS:
            suggested = ["直射线走时基线（surrogate_tof）", "k-Wave 波形仿真（kwave）"]
            draft_preset = {
                "library_id": "usct",
                "dataset": {"kind": kind, "asset_id": record["id"]},
                "observation": {"strategy": "surrogate_tof", "domain": "features"},
            }
            if kind == "property_map":
                notes.append("通用数值声速图需在实验配置卡核对变量名、单位与像素间距。")
            elif kind == "openbreastus":
                notes.append("OpenBreastUS 需在实验配置卡确认声速变量名、切片轴与索引。")
        elif kind == "pressure":
            suggested = ["导入声压观测（Full-Green Born / FWI）"]
            draft_preset = {
                "library_id": "usct",
                "dataset": {"kind": "case", "asset_id": record["id"]},
                "observation": {"strategy": "import_pressure", "domain": "frequency"},
            }
            notes.append("声压文件需在实验配置卡指定通道轴顺序与频率列表。")
        else:
            domain = "frequency" if measurement_domain == "frequency" else "features"
            suggested = ["频域波动反演（Born / FWI）"] if domain == "frequency" else ["走时层析重建（CGLS / SART / FBP）"]
            draft_preset = {
                "library_id": "usct",
                "dataset": {"kind": "case", "asset_id": record["id"]},
                "observation": {"strategy": "existing", "domain": domain},
            }
    elif library_id in _MODALITY_WORKFLOWS:
        ds_kind, strategy, domain, suggested = _MODALITY_WORKFLOWS[library_id]
        draft_preset = {
            "library_id": library_id,
            "dataset": {"kind": ds_kind, "asset_id": record["id"]},
            "observation": {"strategy": strategy, "domain": domain},
        }
    else:
        notes.append("该资产未声明所属算法库，暂不支持直接起草实验卡。")

    provider = provider_id(library_id) if library_id else ""
    provider_label = _PROVIDER_LABELS.get(provider, provider) if provider else ""
    binding = Records(settings).get("binding", provider) if provider else None
    library_ready = bool(binding and binding.get("status") == "ready")

    if provider and not library_ready:
        notes.append(f"当前工作台尚未绑定 {provider_label} 算法库；仍可起草实验卡，运行前请先配置算法库。")
    if not can_create:
        notes.append("该数据集为私有评测集（private_test），不可直接创建交互式实验草稿。")
        draft_preset = None

    return {
        "library_ready": library_ready,
        "provider_id": provider,
        "provider_label": provider_label,
        "can_create_draft": can_create and draft_preset is not None,
        "suggested_workflows": suggested,
        "draft_preset": draft_preset,
        "notes": notes,
    }


def _ct_case_detail(catalog_path, entry):
    raw_path = entry.get("path")
    if not isinstance(raw_path, str) or not raw_path:
        return None
    relative = Path(raw_path)
    root = catalog_path.parent.resolve()
    case_dir = (root / relative).resolve()
    if relative.is_absolute() or not case_dir.is_relative_to(root) or not case_dir.is_dir():
        return None

    manifest_path = (case_dir / "case.json").resolve()
    if not manifest_path.is_relative_to(case_dir) or not manifest_path.is_file():
        return None
    if manifest_path.stat().st_size > _MAX_CASE_JSON_BYTES:
        return None
    try:
        meta = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(meta, dict):
        return None

    geom = meta.get("geometry") if isinstance(meta.get("geometry"), dict) else {}
    meas = meta.get("measurement") if isinstance(meta.get("measurement"), dict) else {}
    truth = meta.get("ground_truth") if isinstance(meta.get("ground_truth"), dict) else {}
    unit = f" {geom['length_unit']}" if geom.get("length_unit") else ""

    geometry_summary = []
    if geom.get("type"):
        geometry_summary.append({"label": "几何类型", "value": str(geom["type"])})
    if geom.get("domain_shape"):
        geometry_summary.append({"label": "重建网格", "value": _format_shape(geom["domain_shape"])})
    if geom.get("range_shape"):
        geometry_summary.append({"label": "投影尺寸", "value": _format_shape(geom["range_shape"])})
    if isinstance(geom.get("angles_rad"), list):
        geometry_summary.append({"label": "投影角数", "value": f"{len(geom['angles_rad'])} 视角"})
    if geom.get("detector_count") is not None:
        geometry_summary.append({"label": "探测器通道", "value": str(geom["detector_count"])})
    elif geom.get("detector_rows") is not None and geom.get("detector_cols") is not None:
        geometry_summary.append({"label": "探测器阵列", "value": f"{geom['detector_rows']} × {geom['detector_cols']}"})
    if geom.get("source_origin_distance") is not None or geom.get("origin_detector_distance") is not None:
        sod = _format_num(_safe_float(geom.get("source_origin_distance")))
        odd = _format_num(_safe_float(geom.get("origin_detector_distance")))
        geometry_summary.append({"label": "源-轴 / 轴-探距", "value": f"{sod} / {odd}{unit}"})
    if geom.get("voxel_size") is not None:
        voxel = _format_shape(geom["voxel_size"]) if isinstance(geom["voxel_size"], list) else _format_num(_safe_float(geom["voxel_size"]))
        geometry_summary.append({"label": "体素间距", "value": f"{voxel}{unit}"})

    measurement_summary = [
        {"label": label, "value": str(meas[key])}
        for key, label in (("kind", "观测域"), ("observation_model", "观测模型"), ("noise_model", "噪声模型"), ("units", "观测量纲"))
        if meas.get(key)
    ]

    arrays = []
    has_truth = False
    arrays_path = (case_dir / "arrays.h5").resolve()
    if arrays_path.is_relative_to(case_dir) and arrays_path.is_file():
        try:
            from .agent.workspace_io import array_preview
            preview = array_preview(arrays_path, {"limit": 0})
            raw_rows = [
                {"name": r.get("name"), "shape": r.get("shape"), "dtype": r.get("dtype")}
                for r in preview.get("datasets", [])[:_MAX_ROWS]
                if isinstance(r, dict)
            ]
            arrays = _build_array_details(raw_rows, "ct", "ct_case")
            for detail, raw_row in zip(arrays, raw_rows):
                detail["shape"], detail["dtype"] = raw_row.get("shape"), raw_row.get("dtype")
                has_truth = has_truth or detail["protected"]
        except Exception:
            arrays = []

    return {
        "case_id": str(meta.get("case_id") or entry.get("case_id") or ""),
        "dimension": meta.get("dimension", entry.get("dimension")),
        "modality": meta.get("modality", "xray_ct"),
        "geometry_summary": geometry_summary,
        "measurement_summary": measurement_summary,
        "reference_summary": {
            "available": has_truth or bool(truth),
            "quantity": truth.get("quantity"),
            "unit": truth.get("unit"),
            "data_range": truth.get("data_range"),
            "truth_protected": True,
        },
        "arrays": arrays,
    }


def _ct_cases(path, *, case_id=None):
    with path.open("rb") as stream:
        raw = stream.read(_MAX_CATALOG_BYTES + 1)
    if len(raw) > _MAX_CATALOG_BYTES:
        raise ValueError("CT 案例目录超过看板读取上限。")
    catalog = json.loads(raw)
    cases = catalog.get("cases") if isinstance(catalog, dict) else None
    if not isinstance(cases, list) or any(not isinstance(row, dict) for row in cases):
        raise ValueError("CT 案例目录缺少有效的 cases 列表。")
    columns = [
        (key, label)
        for key, label in _CT_COLUMNS
        if key == "case_id" or any(row.get(key) is not None for row in cases)
    ]
    rows = [
        {key: row.get(key) for key, _ in columns if isinstance(row.get(key), (str, int))}
        for row in cases[:_MAX_ROWS]
    ]

    highlights = [{"label": "案例总数", "value": f"{len(cases):,} 例"}]
    for key, label, fmt in (
        ("split", "数据划分", lambda counts: " · ".join(f"{k} {v}" for k, v in counts.most_common(4))),
        ("geometry_type", "采集几何", lambda counts: " / ".join(counts.keys())),
        ("dimension", "空间维数", lambda counts: " / ".join(f"{k}D" for k in counts.keys())),
        ("observation_domain", "观测域", lambda counts: " / ".join(counts.keys())),
    ):
        counts = Counter(str(r[key]) for r in cases if r.get(key) is not None and str(r[key]) != "")
        if counts:
            highlights.append({"label": label, "value": fmt(counts)})

    target_entry = None
    if case_id is not None:
        target_entry = next(
            (r for r in cases if r.get("case_id") is not None and str(r.get("case_id")) == str(case_id)),
            None,
        )
        if target_entry is None:
            raise KeyError(f"CT 目录中不存在案例 {case_id}。")
    elif cases:
        target_entry = cases[0]

    case_detail = _ct_case_detail(path, target_entry) if target_entry else None
    reference_status = "unknown"
    if case_detail:
        reference_status = "available" if case_detail["reference_summary"]["available"] else "unavailable"
        for item in case_detail["geometry_summary"]:
            if item["label"] in {"重建网格", "投影尺寸"}:
                highlights.append({**item, "hint": f"示例案例 {case_detail['case_id']}"})
        highlights.append({"label": "参考真值", "value": "已附带（受保护）" if reference_status == "available" else "未检测到"})

    return {
        **_table("cases", columns, rows, truncated=len(cases) > _MAX_ROWS),
        "case_count": len(cases),
        "highlights": highlights,
        "reference_status": reference_status,
        "case_detail": case_detail,
        "case_detail_supported": any(isinstance(r.get("path"), str) and r["path"] for r in cases[:_MAX_ROWS]),
    }


def _arrays(arrays, truncated=False):
    rows = [
        {"name": row.get("name") or row.get("path"), "shape": row.get("shape"), "dtype": row.get("dtype")}
        for row in arrays[:_MAX_ROWS]
        if isinstance(row, dict)
    ]
    return _table("arrays", _ARRAY_COLUMNS, rows, truncated=truncated or len(arrays) > _MAX_ROWS)


def _inspect_imaging_request(path, library_id, record):
    from .resources.imaging_data import read_array, read_case

    request, metadata = read_case(path, library_id)
    model = request.get("model") or {}
    rows, stats_by_name, warnings = [], {}, []
    task_type = request.get("task_type", "reconstruction")
    highlights = [{"label": "任务类型", "value": "盲反卷积" if task_type == "blind_deconvolution" else "标准重建"}]

    if library_id == "mri":
        sampling = model.get("sampling", "—")
        sampling_label = {"cartesian": "笛卡尔 (Cartesian)", "noncartesian": "非笛卡尔 (Non-Cartesian)"}.get(sampling, str(sampling))
        highlights.append({"label": "采样方式", "value": sampling_label})
        if model.get("spatial_shape"):
            highlights.append({"label": "空间网格", "value": _format_shape(model["spatial_shape"])})
        highlights.append({"label": "FFT 约定", "value": f"{'centered' if model.get('fft_centered', True) else 'uncentered'} · {model.get('fft_norm', 'ortho')}"})
    else:
        if metadata.get("grid"):
            highlights.append({"label": "图像尺寸", "value": _format_shape(metadata["grid"])})
        for key, label in (("boundary", "边界条件"), ("noise_model", "噪声模型"), ("psf_origin", "PSF 原点")):
            if model.get(key) is not None:
                highlights.append({"label": label, "value": str(model[key])})

    for name, ref in request.get("inputs", {}).items():
        arr = read_array(ref, path.parent)
        rows.append({"name": name, "shape": list(arr.shape), "dtype": str(arr.dtype)})
        role, _, protected = _classify_array(name, library_id, record.get("kind") or "")
        if not protected:
            summary, warn = _summarize_public_array(arr, role=role, name=name, library_id=library_id)
            stats_by_name[name] = summary
            if warn:
                warnings.append(warn)
        if library_id == "mri" and name == "kspace" and arr.ndim >= 2:
            highlights.append({"label": "批次 / 线圈数", "value": f"batch {arr.shape[0]} · {arr.shape[1]} 线圈"})
        elif library_id == "mri" and name == "sampling_mask":
            highlights.append({"label": "欠采样率", "value": stats_by_name.get(name, "—")})
        elif library_id == "deconvolution" and name == "psf":
            highlights.append({"label": "PSF 核尺寸", "value": _format_shape(list(arr.shape))})

    if library_id == "mri":
        highlights.append({"label": "线圈灵敏度图", "value": "已提供" if "sensitivity_maps" in request.get("inputs", {}) else "未提供"})

    ref_status = metadata.get("reference_status", "unavailable")
    highlights.append({"label": "参考真值", "value": "已附带（受保护）" if ref_status == "available" else "未提供"})

    return {
        **_arrays(rows, False),
        "highlights": highlights,
        "array_details": _build_array_details(rows, library_id, record.get("kind") or "", stats_by_name=stats_by_name),
        "reference_status": ref_status,
        "warnings": warnings,
    }


def _npz_safe_headers(path):
    """Single-pass header-only NPZ reader delegating to shared workspace_io bounds."""
    from .agent.workspace_io import read_npz_headers

    result, _ = read_npz_headers(path, allow_strings=True, max_rows=_MAX_ROWS)
    return result


def _enrich_eit(path, rows):
    highlights, stats_by_name, warnings, extra = [], {}, [], {}
    try:
        from .backends.eit_case import public_data

        data = public_data(path)
        case_id = str(data["case_id"].item()) if hasattr(data["case_id"], "item") else str(data["case_id"])
        data_kind = str(data["data_kind"].item()) if "data_kind" in data and hasattr(data["data_kind"], "item") else str(data.get("data_kind", ""))
        extra["data_kind"] = data_kind
        mask = data["measurement_mask"]
        valid, total = int(mask.sum()), int(mask.size)
        sigma0 = _format_num(_safe_float(data["background_conductivity_S_m"]))
        zc = _format_num(_safe_float(data["contact_impedance_ohm_m2"]))
        thick = _format_num(_safe_float(data["thickness_m"]))
        highlights.extend([
            {"label": "案例 ID", "value": case_id},
            {"label": "有限元网格", "value": f"{len(data['nodes']):,} 节点 · {len(data['triangles']):,} 单元", "hint": f"边界边 {len(data['boundary_edges']):,}"},
            {"label": "电极与通道", "value": f"{len(data['electrode_ids'])} 电极 · {_format_shape(list(mask.shape))}"},
            {"label": "有效测量占比", "value": f"{valid:,} / {total:,}（{valid / total * 100:.1f}%）" if total else "—"},
            {"label": "物理参数", "value": f"σ₀ {sigma0} S/m · z_c {zc}", "hint": f"水箱厚度 {thick} m"},
        ])
        for key in ("voltages_V", "reference_voltages_V", "currents_A", "measurement_mask"):
            if key in data:
                role, _, _ = _classify_array(key, "eit", "eit_case")
                summary, warn = _summarize_public_array(data[key], role=role, name=key, library_id="eit")
                stats_by_name[key] = summary
                if warn:
                    warnings.append(warn)
        if "voltages_V" in stats_by_name:
            highlights.append({"label": "边界电压摘要", "value": stats_by_name["voltages_V"]})
    except Exception as error:
        warnings.append(f"EIT 物理字段解析不完整：{error}")

    has_truth = any(_classify_array(r.get("name"), "eit", "eit_case")[2] for r in rows)
    highlights.append({"label": "参考真值", "value": "已附带（受保护）" if has_truth else "未提供（仅边界电压）"})
    return highlights, stats_by_name, ("available" if has_truth else "unavailable"), warnings, extra


def _enrich_h5_acoustic(path, rows, library_id, dataset_kind):
    import h5py
    import numpy as np

    highlights, stats_by_name, warnings, extra = [], {}, [], {}
    ref_status = "unknown"

    try:
        with h5py.File(path, "r") as handle:
            record_type = _h5_scalar_attr(handle, "record_type")
            case_id = _h5_scalar_attr(handle, "case_id")
            metadata = {}
            raw_meta = _h5_scalar_attr(handle, "metadata_json")
            if isinstance(raw_meta, str) and raw_meta.strip():
                try:
                    parsed = json.loads(raw_meta)
                    if isinstance(parsed, dict):
                        metadata = parsed
                except ValueError:
                    pass

            if case_id:
                highlights.append({"label": "案例 ID", "value": str(case_id), "hint": str(record_type) if record_type else None})

            # Always traverse via h5node (HardLink + no external/virtual storage).
            def safe_node(node_path):
                try:
                    return h5node(handle, node_path, optional=True)
                except ValueError:
                    return None

            grid = safe_node("grid")
            if isinstance(grid, h5py.Group):
                shape = _h5_scalar_attr(grid, "shape")
                spacing = _h5_scalar_attr(grid, "spacing_m")
                if shape is not None:
                    hint = None
                    if isinstance(spacing, (list, tuple)) and spacing:
                        vals = [_safe_float(v) for v in spacing]
                        if all(v is not None for v in vals):
                            hint = "间距 " + " × ".join(f"{v * 1e3:.2g} mm" for v in vals)
                    highlights.append({"label": "重建网格", "value": _format_shape(shape), "hint": hint})

            geom = safe_node("geometry")
            if isinstance(geom, h5py.Group):
                parts = []
                tx, rx = safe_node("geometry/tx_pos_m"), safe_node("geometry/rx_pos_m")
                if isinstance(tx, h5py.Dataset) and len(tx.shape) >= 1:
                    parts.append(f"{tx.shape[0]} 发射")
                if isinstance(rx, h5py.Dataset) and len(rx.shape) >= 1:
                    parts.append(f"{rx.shape[0]} 接收")
                radius = _safe_float(_h5_scalar_attr(geom, "radius_m"))
                if radius is not None:
                    parts.append(f"半径 {radius * 1e3:.3g} mm")
                if parts:
                    highlights.append({"label": "换能器阵列", "value": " · ".join(parts)})

            meas = safe_node("measurement")
            if isinstance(meas, h5py.Group):
                domain = _h5_scalar_attr(meas, "domain")
                observable = _h5_scalar_attr(meas, "observable")
                if domain:
                    extra["measurement_domain"] = str(domain)
                    domain_label = {"features": "走时特征 (features)", "frequency": "频域波场 (frequency)"}.get(str(domain), str(domain))
                    highlights.append({"label": "观测域", "value": domain_label, "hint": str(observable) if observable else None})

            c0 = _safe_float(metadata.get("reference_sound_speed_mps"))
            if c0 is not None:
                highlights.append({"label": "参考声速 c₀", "value": f"{_format_num(c0)} m/s"})
            if metadata.get("measurement_provenance"):
                prov = str(metadata["measurement_provenance"])
                extra["measurement_provenance"] = prov
                prov_label = {"synthetic": "数值仿真 (synthetic)", "measured": "实测数据 (measured)"}.get(prov.lower(), prov)
                highlights.append({"label": "数据来源性质", "value": prov_label})

            gt = safe_node("ground_truth")
            if isinstance(gt, h5py.Group):
                has_gt = len(gt.keys()) > 0
                ref_status = "available" if has_gt else "unavailable"
                highlights.append({"label": "参考真值", "value": "已附带（受保护）" if has_gt else "未附带"})

            # Summarize bounded public observation / mask datasets only (never ground_truth).
            for row in rows:
                name = row.get("name") or ""
                role, _, protected = _classify_array(name, library_id, dataset_kind)
                if protected or role not in {"observation", "mask", "physics"}:
                    continue
                if role == "physics" and not name.endswith("frequencies_hz"):
                    continue
                ds = safe_node(name)
                if not isinstance(ds, h5py.Dataset) or ds.size > _MAX_STATS_ELEMENTS:
                    continue
                try:
                    arr = ds[()]
                    summary, warn = _summarize_public_array(arr, role=role, name=name, library_id=library_id)
                except Exception:
                    continue
                stats_by_name[name] = summary
                if warn:
                    warnings.append(warn)
                if name.endswith("valid_mask"):
                    highlights.append({"label": "有效通道占比", "value": summary})
                elif name.endswith("frequencies_hz") and arr.dtype.kind in "iuf" and arr.size > 0 and np.isfinite(arr).all():
                    f_khz = np.asarray(arr, dtype=float) / 1e3
                    highlights.append({"label": "频点覆盖", "value": f"{arr.size} 频点 · {_format_num(float(f_khz.min()))} ~ {_format_num(float(f_khz.max()))} kHz"})
    except Exception as error:
        warnings.append(f"部分 HDF5 物理属性读取失败：{error}")

    return highlights, stats_by_name, ref_status, warnings, extra


def _enrich_usct_phantom_or_array(record, rows):
    highlights, warnings = [], []
    kind = record.get("kind") or ""
    inspection = record.get("inspection") if isinstance(record.get("inspection"), dict) else {}

    highlights.append({"label": "数据格式类型", "value": _DATASET_KIND_LABELS.get(kind, kind or "科学数组")})
    if rows:
        primary = max(rows, key=lambda r: math.prod(r.get("shape") or [0]) if isinstance(r.get("shape"), list) else 0)
        shape = primary.get("shape") or []
        dim_hint = "二维单切片" if len(shape) == 2 else f"{len(shape)} 维数组栈（需确认切片轴）" if len(shape) >= 3 else "一维/标量"
        highlights.append({"label": "主数组维度", "value": f"{primary.get('name')} · {_format_shape(shape)}", "hint": dim_hint})

    lo, hi = _safe_float(inspection.get("minimum_mps")), _safe_float(inspection.get("maximum_mps"))
    if lo is not None and hi is not None:
        highlights.append({"label": "声速范围（已检）", "value": f"{_format_num(lo)} ~ {_format_num(hi)} m/s"})

    prep = inspection.get("preprocessing") if isinstance(inspection.get("preprocessing"), dict) else None
    if prep:
        parts = []
        if prep.get("sound_speed_variable"):
            parts.append(f"变量 {prep['sound_speed_variable']}")
        if prep.get("source_units"):
            parts.append(str(prep["source_units"]))
        spacing = _safe_float(prep.get("pixel_spacing_m_assumption"))
        if spacing is not None:
            parts.append(f"间距 {spacing * 1e3:.3g} mm")
        if parts:
            highlights.append({"label": "内置几何约定", "value": " · ".join(parts)})

    return highlights, warnings


def _directory_overview(path):
    root = path.resolve()
    files, format_counts = [], Counter()
    total_count, total_bytes, scan_capped = 0, 0, False
    first_array_file = None

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        current = Path(dirpath)
        dirnames[:] = sorted(d for d in dirnames if not (current / d).is_symlink())
        for filename in sorted(filenames):
            candidate = current / filename
            if candidate.is_symlink():
                try:
                    if not candidate.resolve().is_relative_to(root):
                        continue
                except OSError:
                    continue
            total_count += 1
            if total_count > _MAX_SCAN_FILES:
                scan_capped = True
                break
            suffix = candidate.suffix.lower()
            fmt = suffix.removeprefix(".").upper() or "FILE"
            format_counts[fmt] += 1
            try:
                size = candidate.stat().st_size
            except OSError:
                size = 0
            total_bytes += size
            if first_array_file is None and suffix in _ARRAY_SUFFIXES:
                first_array_file = candidate
            if len(files) < _MAX_ROWS:
                files.append({"name": candidate.relative_to(root).as_posix(), "format": fmt, "size": _format_size(size)})
        if scan_capped:
            break

    count_display = f"{_MAX_SCAN_FILES:,}+ 个文件" if scan_capped else f"{total_count:,} 个文件"
    highlights = [
        {"label": "目录文件总数", "value": count_display},
        {"label": "已扫描体积", "value": _format_size(total_bytes)},
    ]
    if format_counts:
        highlights.append({"label": "格式分布", "value": " · ".join(f"{k} {v}" for k, v in format_counts.most_common(4))})

    if first_array_file is not None:
        try:
            from .agent.workspace_io import array_preview
            sample = _npz_safe_headers(first_array_file) if first_array_file.suffix.lower() == ".npz" else array_preview(first_array_file, {"limit": 0})
            sample_arrays = sample.get("datasets", [])[:3]
            if sample_arrays:
                desc = "，".join(f"{a.get('name')} [{_format_shape(a.get('shape'))}]" for a in sample_arrays)
                highlights.append({"label": "首文件数组结构", "value": desc, "hint": first_array_file.relative_to(root).as_posix()})
        except Exception:
            pass

    warnings = []
    if scan_capped:
        warnings.append(f"目录文件超过 {_MAX_SCAN_FILES:,} 个，已提前停止扫描；清单仅展示前 {_MAX_ROWS} 项。")
    elif total_count > _MAX_ROWS:
        warnings.append(f"目录文件超过 {_MAX_ROWS} 个，清单仅展示前 {_MAX_ROWS} 项。")

    return {
        "file_format": "DIR",
        "file_bytes": total_bytes,
        "file_count": _MAX_SCAN_FILES if scan_capped else total_count,
        **_table("files", _FILE_COLUMNS, files, truncated=scan_capped or total_count > _MAX_ROWS),
        "highlights": highlights,
        "reference_status": "unknown",
        "warnings": warnings,
    }


def dataset_overview(settings, project_id, asset_id, *, case_id=None):
    record = Records(settings).get("dataset", asset_id)
    if not record or record.get("project_id") != project_id:
        raise KeyError("当前项目中没有此数据集。")
    project = Projects(settings).project(project_id)
    if project.removed:
        raise KeyError("当前项目已移除。")

    path = Path(record["source_path"]).resolve()
    roots = [settings.data_root, *settings.project_roots]
    if project.trusted and project.executor_id == "local":
        roots.append(Path(project.root_uri))
    if record.get("source_attachment"):
        roots.append(settings.workspace / "attachments")
    if not any(path.is_relative_to(root.resolve()) for root in roots):
        raise PermissionError("数据源不在 Harness 已授权的目录内。")
    if not path.exists():
        raise FileNotFoundError("登记的数据源不存在或不可读。")

    library_id = record.get("library_id") or ""
    dataset_kind = record.get("kind") or ""
    base = {
        "source_name": path.name,
        "source_path": str(path),
        "dataset_kind": dataset_kind,
        "dataset_kind_label": _DATASET_KIND_LABELS.get(dataset_kind, dataset_kind or "科学数据"),
        "library_id": library_id,
        "preview_available": dataset_kind == "property_map" and (settings.workspace / "data-previews" / (asset_id + ".png")).is_file(),
        "warnings": [],
    }

    def finalize(body, *, extra=None):
        role, role_label = _data_role_info(record, extra)
        return {
            **base,
            **body,
            "data_role": role,
            "data_role_label": role_label,
            "compatibility": _compatibility(settings, record, measurement_domain=(extra or {}).get("measurement_domain")),
        }

    if path.is_dir():
        return finalize(_directory_overview(path))

    suffix = path.suffix.lower()
    file_meta = {"file_format": suffix.removeprefix(".").upper(), "file_bytes": path.stat().st_size}

    if dataset_kind == "ct_case" and suffix == ".json":
        return finalize({**file_meta, **_ct_cases(path, case_id=case_id)})

    if library_id in {"mri", "deconvolution"} and suffix in {".json", ".yaml", ".yml"}:
        try:
            imaging_body = _inspect_imaging_request(path, library_id, record)
        except (OSError, ValueError) as error:
            raise ValueError(f"无法解析 {library_id.upper()} 任务配置文件：{error}") from error
        return finalize({**file_meta, **imaging_body})

    if suffix in _ARRAY_SUFFIXES:
        from .agent.workspace_io import array_preview
        try:
            metadata = _npz_safe_headers(path) if suffix == ".npz" else array_preview(path, {"limit": 0})
        except (OSError, ValueError, ImportError, BadZipFile, EOFError, NotImplementedError) as error:
            raise ValueError("无法读取该文件的数组结构，请检查格式、文件完整性或本机依赖。") from error

        table = _arrays(metadata["datasets"], metadata.get("datasets_truncated", False))
        rows = table["rows"]
        highlights, stats_by_name, warnings, extra, ref_status = [], {}, [], {}, "unknown"

        if library_id == "eit" or dataset_kind == "eit_case":
            highlights, stats_by_name, ref_status, warnings, extra = _enrich_eit(path, rows)
        elif (suffix in {".h5", ".hdf5"} or (suffix == ".mat" and metadata.get("format") == "hdf5")) and dataset_kind not in _PHANTOM_KINDS and (library_id in {"fttt", "usct"} or dataset_kind in {"fttt_case", "case", "pressure"}):
            highlights, stats_by_name, ref_status, warnings, extra = _enrich_h5_acoustic(path, rows, library_id, dataset_kind)
        else:
            highlights, warnings = _enrich_usct_phantom_or_array(record, rows)

        array_details = _build_array_details(rows, library_id, dataset_kind, stats_by_name=stats_by_name)
        if ref_status == "unknown" and any(d["protected"] for d in array_details):
            ref_status = "available"
        return finalize(
            {**file_meta, **table, "highlights": highlights, "array_details": array_details, "reference_status": ref_status, "warnings": warnings},
            extra=extra,
        )

    inspection = record.get("inspection")
    arrays = inspection.get("arrays") if isinstance(inspection, dict) else None
    if isinstance(arrays, list):
        table = _arrays(arrays)
        return finalize({**file_meta, **table, "highlights": [], "array_details": _build_array_details(table["rows"], library_id, dataset_kind), "reference_status": "unknown"})
    return finalize({**file_meta, **_table("metadata", [], []), "highlights": [], "array_details": [], "reference_status": "unknown"})
