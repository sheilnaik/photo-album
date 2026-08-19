from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pytest
from PIL import Image, ImageDraw


@pytest.fixture
def photo_folder(tmp_path: Path) -> Path:
    folder = tmp_path / "Vacation"
    folder.mkdir()
    start = datetime(2026, 7, 5, 9, 0)
    colors = [
        (65, 105, 155),
        (180, 100, 65),
        (80, 135, 95),
        (150, 110, 160),
        (200, 165, 75),
        (85, 145, 165),
    ]
    for index, color in enumerate(colors):
        image = Image.new("RGB", (1400, 1000), color)
        draw = ImageDraw.Draw(image)
        draw.rectangle((80 + index * 20, 100, 650, 800), outline="white", width=18)
        draw.ellipse((720, 180 + index * 10, 1120, 580 + index * 10), fill=(230, 220, 190))
        exif = Image.Exif()
        captured = start + timedelta(minutes=20 * index)
        exif[36867] = captured.strftime("%Y:%m:%d %H:%M:%S")
        image.save(folder / f"photo-{index + 1}.jpg", quality=92, exif=exif)

    black = Image.new("RGB", (1400, 1000), "black")
    black.save(folder / "accidental-black.jpg", quality=90)
    return folder
