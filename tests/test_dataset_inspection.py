from cira.config import Settings
from cira.data_assets import DataAssets
from cira.dataset_management import update_dataset
from cira.projects import Projects


def test_inspection_preserves_dataset_edits_that_finish_during_the_read(tmp_path, monkeypatch):
    settings = Settings(
        workspace=tmp_path / "state", data_root=tmp_path / "data",
        knowledge_root=tmp_path / "knowledge", project_roots=[tmp_path],
    )
    project = Projects(settings).open(str(tmp_path), trusted=True)
    assets = DataAssets(settings)
    asset = assets.records.put("dataset", "sample", {
        "project_id": project["id"],
        "name": "Original",
        "library_id": "eit",
        "source_path": str(tmp_path / "case.npz"),
    })

    def inspect_source(path):
        assert path == asset["source_path"]
        update_dataset(settings, project["id"], asset["id"], {
            "revision": asset["revision"], "name": "Renamed", "archived": True,
        })
        return {"shape": [10, 2]}

    monkeypatch.setattr("cira.data_assets.inspect_eit", inspect_source)
    result = assets.inspect(asset["id"])

    assert result["name"] == "Renamed"
    assert result["archived"] is True
    assert result["inspection"] == {"shape": [10, 2]}
    assert result["revision"] == asset["revision"] + 2
    assert assets.records.get("dataset", asset["id"]) == result
