"""Metric-aware display. Raw scientific values stay in the record and model payload."""
from __future__ import annotations

import math
import re
from numbers import Real

DISPLAY_REVISION = "scientific-display-v2"
REGION_LABELS = {"foreground": "前景组织", "full_image": "全图", "background": "背景水域"}


def _exp(value: str) -> str:
    return re.sub(r"e([+-])0+(\d+)$", r"e\1\2", value)


def _significant(value: float, digits: int) -> str:
    text = format(value, f".{digits}g")
    return _exp(text)


def format_number(value, metric: str = "") -> str:
    """Display a value using its metric's policy; never round a stored value."""
    if isinstance(value, str):
        return {"+infinity": "∞", "-infinity": "−∞", "nan": "未定义"}.get(value, value)
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "true" if value else "false"
    if not isinstance(value, Real):
        return str(value)
    if not math.isfinite(value):
        return "—"
    key = metric.casefold().removeprefix("image.")
    number = float(value)
    if key in {"ssim", "ms_ssim", "ms-ssim"}:
        return f"{number + 0.0:.4f}"
    if key == "psnr":
        return f"{number + 0.0:.2f}"
    if key in {"count", "pixels", "pixel_count", "iterations", "seed", "num_cases"} and number.is_integer():
        return str(int(value))
    if number == 0:
        return "0"
    digits = 4 if key in {"rmse", "mae", "mse", "bias", "relative_l2", "elapsed_seconds", "duration"} else 6
    # Use scientific form when its scale improves readability.
    if abs(number) < 1e-3 or abs(number) >= 1e6:
        mantissa, exponent = f"{number:.{digits - 1}e}".split("e")
        return _exp(mantissa.rstrip("0").rstrip(".") + "e" + exponent)
    return _significant(number, digits)


def metric_unit(metric: str, protocol: dict | None = None) -> str | None:
    protocol = protocol or {}
    key = metric.casefold().removeprefix("image.")
    declared = protocol.get("metric_units", {}).get(metric)
    if declared is not None:
        return {"dimensionless": "无量纲", "dimensionless_per_pixel": "无量纲", "1": "无量纲"}.get(declared, declared)
    if key in {"voltage.rmse", "voltage.difference_rmse"}:
        return "V"
    if key == "psnr":
        return "dB"
    if key in {"ssim", "relative_l2"}:
        return "无量纲"
    if key in {"elapsed_seconds", "duration"}:
        return "s"
    if key not in {"rmse", "mae", "mse", "bias"}:
        return None
    if protocol.get("metric") and protocol["metric"].removeprefix("image.") not in {"rmse", "mae", "mse", "bias"}:
        return None
    unit = protocol.get("units")
    unit = {"dimensionless": "无量纲", "dimensionless_per_pixel": "无量纲", "1": "无量纲"}.get(unit, unit)
    if not unit:
        return None
    return f"({unit})²" if key == "mse" and unit != "无量纲" else unit


def metric_cell(value, metric: str = "", protocol: dict | None = None) -> dict:
    """JSON-safe raw value, explicit exceptional status and an optional display unit."""
    status = "valid"
    raw = value
    special = None
    if value is None:
        status = "missing"
    elif isinstance(value, str) and value in {"+infinity", "-infinity", "nan"}:
        special, raw = value, None
        status = {"+infinity": "positive_infinity", "-infinity": "negative_infinity", "nan": "undefined"}[value]
    elif isinstance(value, Real) and not isinstance(value, bool):
        if not math.isfinite(value):
            raw, status = None, "nonfinite"
        elif not isinstance(value, (int, float)):
            raw = float(value)
    else:
        status, raw = "non_numeric", None
    return {"value": raw, "display": format_number(value, metric), "unit": metric_unit(metric, protocol),
            "status": status, "special_value": special, "display_revision": DISPLAY_REVISION}


def format_metrics(metrics, special=None):
    return ", ".join(f'{key.removeprefix("image.").upper()}={format_number(value, key)}'
                     for key, value in {**metrics, **(special or {})}.items()) or "—"
