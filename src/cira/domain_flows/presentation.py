"""Faithful scientific projections and deterministic, source-linked reports.

Display strings accompany canonical values. A report groups compatible records;
free-form Markdown remains authored content and is never rewritten here.
"""
from __future__ import annotations
import hashlib
import json
import math
from urllib.parse import quote
from ..number_display import format_number, metric_cell, metric_unit as _metric_unit

METHODS = {
    "bent_ray_gn": "弯曲射线 Gauss–Newton", "straight_cgls": "直线射线 CGLS",
    "straight_sirt": "直线射线 SIRT", "straight_sart": "直线射线 SART",
    "fwi_wust": "频域 FWI", "fbp": "FBP", "cgls": "CGLS", "sirt": "SIRT",
    "tv_fista": "TV-FISTA",
    "wkb_fixed": "WKB Born · 固定背景", "wkb_nonlinear": "WKB Born · 重线性化",
    "full_green_fixed": "Full-Green Born · 固定背景",
    "full_green_nonlinear": "Full-Green Born · 重线性化",
}
REGIONS = {"foreground": "前景组织", "full_image": "全图", "background": "背景水域", "measurement_mask": "有效电压测量"}
VOLTAGE_LABELS = {"voltage.rmse": "绝对电压 RMSE", "voltage.difference_rmse": "差分电压 RMSE"}
STOPS = {
    "maximum_iterations_reached": "达到迭代预算",
    "max_iterations": "达到迭代上限", "iteration_limit": "达到迭代上限",
    "schedule_complete": "完成设定频率序列", "line_search_failed": "线搜索失败",
    "time_limit": "达到时间上限", "walltime_limit": "达到时间上限",
    "converged": "满足求解器收敛条件", "cancelled": "已停止",
    "backend_success_no_native_stop_reason": "运行完成",
}


def clean_scientific_prose(text: str) -> str:
    """Compatibility entry point. Preserve prose, mathematics and source bytes.

    Style assessment lives in agent.answer_quality. Any future editorial change
    must be an explicit, source-linked revision, separate from provider history.
    """
    return text


def method_name(row):
    algorithm = str(row.get("algorithm_id", row.get("algorithm", "")))
    if algorithm == "lbfgsb_tv":
        variant = {"cem": "CEM", "continuum": "连续边界"}.get(row.get("variant"), "L-BFGS-B + TV")
        params = row.get("parameters") or (row.get("parameter_resolution") or {}).get("effective", {})
        mode = {"difference": "差分", "absolute": "绝对"}.get(params.get("mode", "difference"))
        return f"{variant} · {mode}" if mode else variant
    return METHODS.get(row.get("variant"), METHODS.get(algorithm, algorithm.replace("_", " "))) or "方法待标注"


def workflow_title(row):
    plan = row.get("plan") or row
    dataset = {"nbpslice2d": "NBP", "openbreastus": "OpenBreastUS", "property_map": "声速图"}.get(
        (plan.get("dataset") or {}).get("kind"), str(plan.get("library_id", "研究")).upper())
    methods = list(dict.fromkeys(method_name(m) for m in plan.get("methods", [])))
    return dataset + (" · " + (" / ".join(methods) if len(methods) <= 2 else f"{len(methods)} 种方法比较") if methods else "")


def metric_unit(unit):
    return {"dimensionless_per_pixel": "无量纲", "dimensionless": "无量纲", "1": "无量纲"}.get(unit, unit)


def primary_metrics(row):
    """A declared primary region overrides global fallbacks, including sentinels."""
    evaluation = row.get("validation") or row
    protocol = evaluation.get("protocol") or row.get("protocol") or {}
    primary = (evaluation.get("regional_metrics") or {}).get(protocol.get("region"), {})
    result = {}
    for layer in (evaluation, row, primary):
        result.update(layer.get("metrics") or {})
        result.update(layer.get("metric_special_values") or {})
    return result


def comparison_key(row):
    """Conservative grouping by case + exact evaluation contract. No implicit pooling."""
    protocol = row.get("protocol") or {}
    payload = {"case": row.get("case_identity"), "protocol": protocol,
               "comparison_contract_id": row.get("comparison_contract_id")}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()[:16]


def _finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def result_summary(row):
    protocol = row.get("protocol") or (row.get("validation") or {}).get("protocol") or {}
    region = protocol.get("region")
    values = primary_metrics(row)
    defaults = VOLTAGE_LABELS if protocol.get("metric") in VOLTAGE_LABELS else ("image.rmse", "image.psnr", "image.ssim")
    keys = tuple(dict.fromkeys((*defaults, *values)))
    cells = {key: metric_cell(values.get(key), key, protocol) for key in keys}
    labels = {key: VOLTAGE_LABELS.get(key, key.removeprefix("image.").upper()) for key in keys}
    # Full-precision JSON numbers/sentinels are the model-facing contract.
    raw = {labels[key]: (cell["special_value"] or cell["value"]) for key, cell in cells.items()}
    run_id = str(row.get("run_id", ""))
    return {
        "schema_version": "scientific-result-summary/v2",
        "run_id": run_id,
        "method": method_name(row),
        "algorithm": row.get("algorithm_id", row.get("algorithm")),
        "variant": row.get("variant"),
        "case_identity": row.get("case_identity"),
        "seed": row.get("seed"),
        "status": row.get("status"),
        "evaluation_status": row.get("evaluation_status"),
        "evaluation_reason": row.get("evaluation_reason"),
        "region": REGIONS.get(region, region) if region else "区域待确认",
        "region_id": region,
        "units": metric_unit(protocol.get("units")),
        "protocol": protocol,
        "comparison_key": comparison_key(row),
        "metrics": raw,
        "raw_metrics": dict(raw),
        "metric_display": {labels[key]: cell["display"] for key, cell in cells.items()},
        "metric_cells": cells,
        "elapsed_seconds": row.get("elapsed_seconds") if _finite(row.get("elapsed_seconds")) else None,
        "elapsed_display": format_number(row.get("elapsed_seconds"), "elapsed_seconds"),
        "stop_reason": row.get("stop_reason"),
        "outcome": STOPS.get(row.get("stop_reason"), row.get("stop_reason")),
        "issue": row.get("error") or row.get("evaluation_reason"),
        "evaluation_ref": row.get("evaluation_ref"),
        "reference": {"label": method_name(row) + "结果", "url": "evidence:run/" + quote(run_id, safe="")},
    }


def workflow_summary(row):
    report = row.get("report") or {}
    return {
        "schema_version": "scientific-workflow-summary/v2",
        "id": row["id"], "title": workflow_title(row), "status": row["status"],
        "results": [result_summary(r) for r in report.get("results", [])],
        "comparison_groups": report.get("comparison_groups", {}),
        "error": row.get("error"),
        "stages": {key: {"status": value.get("state"), "error": value.get("error")}
                   for key, value in (row.get("nodes") or {}).items()},
        "details": {"label": "实验详情", "url": "evidence:workflow/" + quote(str(row["id"]), safe=""),
                    "read_tool": "read_workflow", "view": "configuration"},
    }


def _cell(value):
    if value is None or value == "":
        return "—"
    # Escape Markdown syntax in data, keeping zero and signs intact.
    text = str(value).replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
    for char in ("\\", "|", "[", "]", "`", "*", "_", "<", ">", "$"):
        text = text.replace(char, "\\" + char)
    return text


def report_markdown(row, results):
    groups = {}
    for raw in results:
        groups.setdefault(comparison_key(raw), []).append(raw)
    complete = sum(r.get("status") == "completed" for r in results)
    evaluated = sum(r.get("evaluation_status") == "valid" for r in results)
    lines = ["# " + _cell(workflow_title(row)), "", f"完成 {complete} / {len(results)} 项运行，{evaluated} 项参考评价有效。", ""]
    if not results:
        lines += ["评价记录将随任务回执更新。", ""]
    labels = {"valid": "有效", "invalid": "未通过", "not_evaluated": "待评价", "unavailable": "参考不可用"}
    for index, rows in enumerate(groups.values(), 1):
        first = result_summary(rows[0])
        protocol = first["protocol"]
        if protocol.get("metric") in VOLTAGE_LABELS:
            columns = [(label, f"{label}（V）") for label in VOLTAGE_LABELS.values()]
            scope = "在原始测量掩膜内比较模型预测与实测电压，差分项同时扣除各自的参考电压。"
        else:
            unit = _metric_unit("image.rmse", protocol) or "单位待确认"
            columns = [("RMSE", f"RMSE（{_cell(unit)}）"), ("PSNR", "PSNR（dB）"), ("SSIM", "SSIM")]
            scope = f"评价区域：{_cell(first['region'])}；协议：{_cell(protocol.get('protocol_id'))}；RMSE 单位：{_cell(unit)}。"
        headings = ["方法与记录", "Seed", "评价状态", *(title for _, title in columns), "耗时（s）"]
        lines += [f"## {_cell(first['case_identity'] or '案例待标注')} · 对照组 {index}", "", scope, "",
                  "| " + " | ".join(headings) + " |",
                  "| " + " | ".join([":---", "---:", ":---", *(["---:"] * (len(columns) + 1))]) + " |"]
        for raw in rows:
            r = result_summary(raw)
            name = _cell(r["method"])
            link = f"[{name}]({r['reference']['url']})"
            status = labels.get(r["evaluation_status"], r["evaluation_status"] or "待确认")
            line = [link, _cell(r["seed"]), _cell(status), *[r["metric_display"].get(k, "—") for k, _ in columns], r["elapsed_display"]]
            lines.append("| " + " | ".join(line) + " |")
        lines.append("")
        for raw in rows:
            r = result_summary(raw)
            details = "; ".join(_cell(x) for x in (r.get("outcome"), r.get("issue")) if x)
            if details:
                lines.append(f"**{_cell(r['method'])}**：{details}。")
        lines.append("")
    lines += ["表内数值按指标精度展示；原始精度、参数与评价记录保存在对应结果中。", "",
              f"[实验配置与完整记录](evidence:workflow/{quote(str(row['id']), safe='')})"]
    return "\n".join(lines)
