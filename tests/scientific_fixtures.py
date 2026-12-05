"""Shared workspace and payload helpers for scientific discovery tests."""

import json

from cira.agent.workspace_tools import Workspace
from cira.config import Settings, write_json
from cira.experiments.service import ExperimentService
from cira.libraries import Libraries
from cira.projects import Projects


def scientific_workspace(tmp_path):
    write_json(tmp_path / "config.json", {
        "workspace": "workspace", "data_root": "data", "knowledge_root": "knowledge",
    })
    settings = Settings.load(tmp_path / "config.json")
    projects = Projects(settings)
    project = projects.open(str(tmp_path), trusted=True)
    sid = projects.create_session(project["id"])["id"]
    return Libraries(settings), ExperimentService(settings), Workspace(settings, sid)


def serialized_bytes(value):
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())
