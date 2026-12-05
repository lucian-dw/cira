import json
import time
from pathlib import Path

from starlette.testclient import TestClient

from cira.config import Settings
from cira.desktop import create_app
from cira.experiments.service import ExperimentService
from cira.experiments.worker import Worker
from cira.models import Clarification
from cira.domain_flows.research import ResearchController

ROOT = Path(__file__).resolve().parents[1]
HEADERS = {"X-Research-Client": "desktop"}


def test_frontend_types_ignore_windows_file_associations(tmp_path, monkeypatch):
    import mimetypes
    from cira import desktop

    web = tmp_path / "web"
    compiled = web / "app"
    compiled.mkdir(parents=True)
    for name in ("main.js", "chunk.mjs", "main.css", "index.html"):
        (compiled / name).write_text("content", encoding="utf-8")
        monkeypatch.setitem(mimetypes.types_map, Path(name).suffix, "text/plain")
    monkeypatch.setattr(desktop, "WEB", web)
    settings = Settings(workspace=tmp_path / "state", data_root=tmp_path,
                        knowledge_root=ROOT / "knowledge")
    with TestClient(create_app(settings), base_url="http://localhost") as client:
        for path, expected in (("/app/main.js", "text/javascript"), ("/app/chunk.mjs", "text/javascript"),
                               ("/app/main.css", "text/css"), ("/", "text/html")):
            response = client.get(path)
            assert response.status_code == 200
            assert response.headers["content-type"].split(";")[0] == expected


def test_server_folders_open_and_change_project_without_display(tmp_path, monkeypatch):
    from cira import folder_picker

    home = tmp_path / "home"
    project_dir = home / "声速重建"
    project_dir.mkdir(parents=True)
    (home / ".hidden").mkdir()
    (home / "notes.txt").write_text("notes")
    (home / "outside").symlink_to(tmp_path)
    def unexpected_picker():
        raise AssertionError("Native picker must not run")

    monkeypatch.setattr(folder_picker, "choose_folder", unexpected_picker)
    settings = Settings(workspace=tmp_path / "state", data_root=tmp_path,
                        knowledge_root=ROOT / "knowledge", project_roots=[home])
    with TestClient(create_app(settings), base_url="http://localhost") as client:
        listing = client.get("/api/folders").json()
        assert listing["path"] == str(home) and listing["parent"] is None
        assert listing["directories"] == ["outside", "声速重建"] and listing["host"]
        assert ".hidden" in client.get("/api/folders?show_hidden=true").json()["directories"]
        child = client.get("/api/folders", params={"path": str(project_dir)}).json()
        assert child["parent"] == str(home) and child["directories"] == []
        assert client.get("/api/folders", params={"path": str(home / "outside")}).status_code == 403
        assert client.get("/api/folders", params={"path": str(home / "notes.txt")}).status_code == 400
        project = client.post("/api/projects/open", json={"root_uri": child["path"], "trusted": True}, headers=HEADERS).json()
        assert project["executor_id"] == "local" and project["root_uri"] == str(project_dir)
        session = client.post(f"/api/projects/{project['id']}/sessions", json={}, headers=HEADERS).json()
        assert session["project_id"] == project["id"]
        updated = client.patch(f"/api/projects/{project['id']}", json={"root_uri": str(home)}, headers=HEADERS)
        assert updated.status_code == 200 and updated.json()["root_uri"] == str(home)


def test_headless_folder_choice_does_not_launch_zenity(monkeypatch):
    import pytest
    from cira import folder_picker

    monkeypatch.setattr(folder_picker.sys, "platform", "linux")
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setattr(folder_picker.subprocess, "run", lambda *a, **kw: pytest.fail("A headless server must not launch a GUI"))
    with pytest.raises(RuntimeError, match="目录浏览器"):
        folder_picker.choose_folder()


def test_system_folder_choice_opens_only_the_selected_root(tmp_path, monkeypatch):
    from cira import folder_picker

    selected = tmp_path / "chosen-project"
    selected.mkdir()
    settings = Settings(workspace=tmp_path / "state", data_root=tmp_path,
                        knowledge_root=ROOT / "knowledge", project_roots=[])
    with TestClient(create_app(settings), base_url="http://localhost") as client:
        monkeypatch.setattr(folder_picker, "choose_folder", lambda: str(selected))
        assert client.post("/api/folders/choose", json={}).status_code == 403
        picked = client.post("/api/folders/choose", json={}, headers=HEADERS).json()
        assert settings.project_roots == [selected]
        project = client.post("/api/projects/open", json={"root_uri": picked["path"], "trusted": True}, headers=HEADERS)
        assert project.status_code == 201, project.text
        assert project.json()["root_uri"] == str(selected)
        monkeypatch.setattr(folder_picker, "choose_folder", lambda: None)
        assert client.post("/api/folders/choose", json={}, headers=HEADERS).json() == {"path": None}


def test_desktop_persistent_goal_and_http_boundary(tmp_path):
    config = tmp_path / "settings.json"
    config.write_text(json.dumps({"workspace": str(tmp_path / "workspace"), "data_root": str(tmp_path / "data"), "knowledge_root": str(ROOT / "knowledge")}))
    settings = Settings.load(config)
    client = TestClient(create_app(settings), base_url="http://localhost")
    spec = json.loads((ROOT / "examples/fake-study.json").read_text())
    assert client.post("/api/studies", json=spec).status_code == 403
    assert client.post("/api/studies", json=spec, headers={**HEADERS, "Origin": "https://foreign.example"}).status_code == 403
    assert client.post("/api/studies", json=spec, headers=HEADERS).status_code == 201
    service = ExperimentService(settings)
    flow = ResearchController(service)
    flow.clarify("fake-demo", [Clarification(question_id="aim", question="Which deliverable?", options=["report", "images"])])
    assert flow.advance("fake-demo")["waiting_for_answers"]
    assert client.post("/api/studies/fake-demo/answers", json={"aim": "report"}, headers=HEADERS).status_code == 200
    bad_plan = {"plan": ["baseline"], "candidates": [{"noise": 99}]}
    assert client.post("/api/studies/fake-demo/plan", json=bad_plan, headers=HEADERS).status_code == 400
    result = client.post("/api/studies/fake-demo/actions", json={"kind": "goal"}, headers=HEADERS)
    assert result.status_code == 202
    assert client.post("/api/studies/fake-demo/actions", json={"kind": "goal"}, headers=HEADERS).status_code == 400
    client.close()  # The command is now owned by an independent process.
    worker = Worker(settings)
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        worker.tick()
        with service.store.connect() as db:
            row = db.execute("SELECT status,error FROM desktop_actions").fetchone()
        if row["status"] != "running" and service.store.state("fake-demo").stage == "REPORT":
            break
        time.sleep(.1)
    assert row["status"] == "completed", dict(row)
    restored = TestClient(create_app(settings), base_url="http://localhost")
    data = restored.get("/api/studies/fake-demo").json()
    assert data["state"]["stage"] == "REPORT" and len(data["runs"]) == 3
    assert data["state"]["answers"]["aim"] == "report"
    assert data["report"]["state"]["frozen_run_id"] == "fake-demo-candidate-1"
    assert restored.get("/api/studies/fake-demo/files/diagnostics.png").headers["content-type"] == "image/png"
    assert restored.get("/api/studies/fake-demo/files/research.sqlite3").status_code == 404
    assert restored.get("/api/studies/fake-demo/artifact?run_id=fake-demo-baseline&name=private-source").status_code == 400
    assert restored.get("/api/system").json().get("api_key") is None



def test_desktop_has_one_application_entry(tmp_path):
    settings = Settings(workspace=tmp_path / "workspace", data_root=tmp_path,
                        knowledge_root=ROOT / "knowledge")
    with TestClient(create_app(settings), base_url="http://localhost") as client:
        current = client.get("/")
        assert current.status_code == 200
        assert '/app/assets/' in current.text
        assert client.get("/legacy").status_code == 404
        assert client.get("/assets/app.js").status_code == 404
        assert client.get("/assets/cira-icon.png").status_code == 200
    assert client.get("/assets/cira-mark.svg").status_code == 200
