"""Freeze display stages from the same inputs and reuse decision as execution."""


def timeline_plan(plan):
    reuse = plan.get("reuse") or {}
    reused_stages = reuse.get("stages", [])
    steps = []

    def add(key, label, *, nodes=None, reused=False, **details):
        steps.append({"id": key, "label": label, "node_ids": [key] if nodes is None else nodes,
                      "mode": "reuse" if reused else "execute", **details})

    if "reconstruction_run_ids" in reuse:
        add("reconstruct", "复用原重建", reused=True,
            detail_node_ids=["data", "acquisition", "observation", "validate"],
            source_run_ids=reuse["reconstruction_run_ids"])
        add("evaluate", "新评价")
    else:
        strategy = plan["observation"]["strategy"]
        if strategy == "kwave":
            add("data", "准备模型", reused="data" in reused_stages)
            # Preparation discovers the cases. Each one has its own RF and extraction receipts.
            add("acquisition", "k-Wave 仿真", nodes=[], detail_node_ids=["acquisition"],
                per_case_node_ids=["kwave-{index}-prepare", "kwave-{index}-simulate"],
                reused="acquisition" in reused_stages)
            add("observation", "提取观测与质检", per_case_node_ids=["kwave-{index}-extract"],
                reused="observation" in reused_stages)
        else:
            name = "导入并校验"
            if strategy == "import_pressure":
                name = "导入波形并准备观测"
            elif plan["library_id"] == "usct" and plan["dataset"]["kind"] != "case":
                name = "准备模型与合成走时"
            add("data", name, nodes=["data", "acquisition", "observation"], reused="data" in reused_stages)
        devices = "、".join(dict.fromkeys(m["device"].upper() for m in plan["methods"]))
        preflight = f"运行环境 · {devices}"
        if plan["library_id"] == "fttt" and any(m["algorithm_id"] == "dps" for m in plan["methods"]):
            preflight += " · DPS 预训练权重"
        add("validate", "算法预检", detail=preflight)
        add("reconstruct", "反演")
        add("evaluate", "评价")
    add("report", "报告")
    return {"version": 1, "steps": steps}
