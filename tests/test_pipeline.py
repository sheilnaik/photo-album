from __future__ import annotations

import shutil
from datetime import datetime, timedelta
from pathlib import Path

from photo_album.config import AppSettings
from photo_album.export import export_result
from photo_album.image_io import load_photo
from photo_album.models import EventGroup, PhotoRecord
from photo_album.pipeline import (
    PhotoPipeline,
    PipelineOptions,
    allocate_event_quotas,
    cluster_events,
)


def record(identifier: str, captured_at: datetime) -> PhotoRecord:
    return PhotoRecord(
        id=identifier,
        path=Path(f"/{identifier}.jpg"),
        filename=f"{identifier}.jpg",
        fingerprint=identifier,
        sha256=identifier,
        captured_at=captured_at,
        width=4000,
        height=3000,
    )


def test_cluster_events_splits_long_gaps_and_days() -> None:
    start = datetime(2026, 5, 1, 9, 0)
    photos = [
        record("a", start),
        record("b", start + timedelta(minutes=20)),
        record("c", start + timedelta(hours=3)),
        record("d", start + timedelta(days=1)),
    ]

    events = cluster_events(photos)

    assert [event.photo_ids for event in events] == [["a", "b"], ["c"], ["d"]]
    assert photos[0].event_name == "Day 1 · Morning"
    assert photos[-1].event_name == "Day 2 · Morning"


def test_allocate_event_quotas_covers_every_event() -> None:
    start = datetime(2026, 5, 1)
    events = [EventGroup(f"e{i}", f"Event {i}", start, start) for i in range(3)]
    available = {"e0": 20, "e1": 4, "e2": 2}

    quotas = allocate_event_quotas(events, available, target=10)

    assert sum(quotas.values()) == 10
    assert all(quota >= 1 for quota in quotas.values())
    assert quotas["e0"] > quotas["e2"]


def test_exact_duplicates_get_unique_ids(tmp_path: Path, photo_folder: Path) -> None:
    original = photo_folder / "photo-1.jpg"
    duplicate = tmp_path / "copied-photo.jpg"
    shutil.copy2(original, duplicate)

    left = load_photo(original)
    right = load_photo(duplicate)

    assert left.sha256 == right.sha256
    assert left.id != right.id


def test_local_pipeline_rejects_garbage_selects_and_exports(
    tmp_path: Path, photo_folder: Path
) -> None:
    settings = AppSettings(data_dir=tmp_path / "app-data", openai_api_key=None)
    progress: list[tuple[str, int, str]] = []

    result = PhotoPipeline(settings).run(
        PipelineOptions(folder=photo_folder, target_count=4, use_ai=False),
        progress=lambda stage, percentage, message: progress.append((stage, percentage, message)),
    )

    assert len(result.photos) == 7
    assert len(result.selected) == 4
    assert any(photo.reject_reason for photo in result.photos)
    assert progress[-1][:2] == ("complete", 100)

    output = export_result(result)
    assert len(list((output / "01 Selected Originals").iterdir())) == 4
    assert len(list((output / "02 Upload Ready").glob("*.jpg"))) == 4
    assert (output / "03 Reports" / "manifest.json").exists()
    assert (output / "03 Reports" / "review.html").exists()
