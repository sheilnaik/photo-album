from __future__ import annotations

import time
from pathlib import Path

from fastapi.testclient import TestClient

from photo_album.app import create_app
from photo_album.config import AppSettings


def test_local_browser_workflow(tmp_path: Path, photo_folder: Path) -> None:
    settings = AppSettings(data_dir=tmp_path / "app-data", openai_api_key=None)
    with TestClient(create_app(settings)) as client:
        page = client.get("/")
        assert page.status_code == 200
        assert "Photo Album Curator" in page.text

        started = client.post(
            "/api/jobs",
            json={"folder": str(photo_folder), "target_count": 10, "use_ai": False},
        )
        assert started.status_code == 200
        job_id = started.json()["id"]

        for _ in range(100):
            snapshot = client.get(f"/api/jobs/{job_id}").json()
            if snapshot["status"] in {"completed", "failed"}:
                break
            time.sleep(0.05)

        assert snapshot["status"] == "completed", snapshot
        results = client.get(f"/api/jobs/{job_id}/results")
        assert results.status_code == 200
        assert results.json()["summary"]["selected"] == 6

        first = results.json()["photos"][0]
        thumbnail = client.get(first["thumbnail"])
        assert thumbnail.status_code == 200
        assert thumbnail.headers["content-type"] == "image/jpeg"

        exported = client.post(f"/api/jobs/{job_id}/export")
        assert exported.status_code == 200
        assert Path(exported.json()["output_folder"]).is_dir()
