"""Project-scoped edits to dataset registration metadata."""

from .projects import Projects
from .scientific_store import Records


def _record(settings, project_id, asset_id):
    project = Projects(settings).project(project_id)
    records = Records(settings)
    asset = records.get("dataset", asset_id)
    if project.removed or not asset or asset.get("project_id") != project_id:
        raise KeyError("当前项目中没有这个数据集。")
    return records, asset


def dataset_references(settings, project_id, asset_id):
    records, _ = _record(settings, project_id, asset_id)
    scope = {"project_id": project_id}
    return {
        "drafts": len(records.list("draft", filters={**scope, "dataset.asset_id": asset_id})),
        "workflows": len(records.list("workflow", filters={**scope, "plan.dataset.asset_id": asset_id})),
    }


def update_dataset(settings, project_id, asset_id, body):
    records, asset = _record(settings, project_id, asset_id)
    if not isinstance(body, dict) or not set(body) <= {"name", "archived", "revision"} or not (
        "name" in body or "archived" in body
    ):
        raise ValueError("只可修改数据集名称或归档状态。")
    revision = body.get("revision")
    if type(revision) is not int or revision < 1:
        raise ValueError("缺少有效的记录版本，请刷新后重试。")
    if "name" in body:
        name = body["name"]
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 120:
            raise ValueError("名称需为 1 到 120 个字符。")
        asset["name"] = name.strip()
    if "archived" in body:
        if type(body["archived"]) is not bool:
            raise ValueError("归档状态必须是布尔值。")
        asset["archived"] = body["archived"]
    return records.put("dataset", asset_id, asset, expected=revision)
