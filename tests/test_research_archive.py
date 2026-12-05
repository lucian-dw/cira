"""Global archive links follow persisted evidence ownership."""
from cira.agent.messages import Message


def test_archive_history_navigation_uses_persisted_owner_not_card_name(tmp_path):
    from cira.agent.session import SessionStore
    from cira.config import Settings
    from cira.experiments.service import ExperimentService
    from cira.projects import Projects
    from cira.knowledge.archive import source_locations

    settings = Settings(workspace=tmp_path / "workspace", data_root=tmp_path, knowledge_root=tmp_path)
    service = ExperimentService(settings)
    projects = Projects(settings)
    project = projects.open(str(tmp_path), trusted=True)
    sid = projects.create_session(project["id"])["id"]
    sessions = SessionStore(settings.workspace)
    sessions.append(sid, None, "source-group", Message("user", "The map uses metres per second."))
    with sessions.connect() as db:
        seq = db.execute("SELECT seq FROM agent_messages WHERE session_id=?", (sid,)).fetchone()[0]
    rows = source_locations(service.store, [
        {"card_id": "unrelated-name", "references": [{"kind": "history", "id": f"{sid}:{seq}"}]},
        {"card_id": sid + "-observation", "references": []},
    ])
    assert rows[0]["source_session_ids"] == [sid]
    assert rows[0]["source_study_ids"] == []
    assert rows[1]["source_session_ids"] == []
