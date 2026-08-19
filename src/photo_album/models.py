from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field


@dataclass(slots=True)
class PhotoRecord:
    id: str
    path: Path
    filename: str
    fingerprint: str
    sha256: str
    captured_at: datetime
    width: int
    height: int
    latitude: float | None = None
    longitude: float | None = None
    sharpness: float = 0.0
    brightness: float = 0.0
    contrast: float = 0.0
    local_score: float = 0.0
    reject_reason: str | None = None
    quality_warnings: list[str] = field(default_factory=list)
    perceptual_hash: str = ""
    duplicate_group: str | None = None
    event_id: str = ""
    event_name: str = ""
    ai: dict = field(default_factory=dict)
    selected: bool = False
    selection_score: float = 0.0

    def to_dict(self) -> dict:
        payload = asdict(self)
        payload["path"] = str(self.path)
        payload["captured_at"] = self.captured_at.isoformat()
        return payload


@dataclass(slots=True)
class EventGroup:
    id: str
    name: str
    start: datetime
    end: datetime
    photo_ids: list[str] = field(default_factory=list)
    ranked_photo_ids: list[str] = field(default_factory=list)


@dataclass(slots=True)
class PipelineResult:
    folder: Path
    photos: list[PhotoRecord]
    events: list[EventGroup]
    target_count: int
    warnings: list[str] = field(default_factory=list)
    output_folder: Path | None = None

    @property
    def selected(self) -> list[PhotoRecord]:
        return [photo for photo in self.photos if photo.selected]

    @property
    def rejected(self) -> list[PhotoRecord]:
        return [photo for photo in self.photos if photo.reject_reason]


class VisionPhoto(BaseModel):
    photo_id: str
    garbage: bool = False
    reject_reason: str | None = None
    scene: str = "vacation moment"
    people_count: int = Field(default=0, ge=0, le=50)
    technical_quality: int = Field(default=5, ge=0, le=10)
    composition: int = Field(default=5, ge=0, le=10)
    family_value: int = Field(default=5, ge=0, le=10)
    uniqueness: int = Field(default=5, ge=0, le=10)
    story_role: Literal[
        "family",
        "candid",
        "action",
        "establishing",
        "scenery",
        "detail",
        "other",
    ] = "other"
    caption: str = ""
    confidence: float = Field(default=0.7, ge=0, le=1)


class VisionBatch(BaseModel):
    photos: list[VisionPhoto]


class EventRanking(BaseModel):
    event_name: str
    ranked_photo_ids: list[str]
    notes: str = ""


class StartJobRequest(BaseModel):
    folder: str
    target_count: int = Field(default=90, ge=10, le=500)
    use_ai: bool = True


class JobSnapshot(BaseModel):
    id: str
    status: Literal["queued", "running", "completed", "failed"]
    stage: str
    progress: int = Field(ge=0, le=100)
    message: str
    error: str | None = None
