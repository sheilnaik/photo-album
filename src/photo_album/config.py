from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


def default_data_dir() -> Path:
    override = os.getenv("PHOTO_ALBUM_DATA_DIR")
    if override:
        return Path(override).expanduser().resolve()
    return Path.home() / "Library" / "Application Support" / "Photo Album Curator"


@dataclass(frozen=True, slots=True)
class AppSettings:
    data_dir: Path = default_data_dir()
    luna_model: str = os.getenv("PHOTO_ALBUM_LUNA_MODEL", "gpt-5.6-luna")
    terra_model: str = os.getenv("PHOTO_ALBUM_TERRA_MODEL", "gpt-5.6-terra")
    openai_api_key: str | None = os.getenv("OPENAI_API_KEY") or None
    batch_size: int = 8

    @property
    def cache_db(self) -> Path:
        return self.data_dir / "analysis-cache.sqlite3"

    @property
    def thumbnail_dir(self) -> Path:
        return self.data_dir / "thumbnails"

    def ensure_directories(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.thumbnail_dir.mkdir(parents=True, exist_ok=True)
