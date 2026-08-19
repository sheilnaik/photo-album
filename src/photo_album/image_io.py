from __future__ import annotations

import hashlib
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import ExifTags, Image, ImageFilter, ImageOps
from pillow_heif import register_heif_opener

from photo_album.models import PhotoRecord

register_heif_opener()

SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".heic", ".heif"}
DATETIME_TAGS = (36867, 36868, 306)  # DateTimeOriginal, DateTimeDigitized, DateTime
GPS_TAG = 34853


def discover_photos(folder: Path) -> list[Path]:
    return sorted(
        path
        for path in folder.rglob("*")
        if path.is_file() and path.suffix.lower() in SUPPORTED_EXTENSIONS
    )


def file_sha256(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        while chunk := source.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def file_fingerprint(path: Path) -> str:
    stat = path.stat()
    payload = f"{path.resolve()}:{stat.st_size}:{stat.st_mtime_ns}"
    return hashlib.sha256(payload.encode()).hexdigest()


def _parse_capture_time(exif: Image.Exif, path: Path) -> datetime:
    for tag in DATETIME_TAGS:
        value = exif.get(tag)
        if not value:
            continue
        if isinstance(value, bytes):
            value = value.decode(errors="ignore")
        try:
            return datetime.strptime(str(value).strip(), "%Y:%m:%d %H:%M:%S")
        except ValueError:
            continue
    return datetime.fromtimestamp(path.stat().st_mtime)


def _rational(value: object) -> float:
    if hasattr(value, "numerator") and hasattr(value, "denominator"):
        denominator = float(value.denominator)
        return float(value.numerator) / denominator if denominator else 0.0
    if isinstance(value, tuple) and len(value) == 2:
        return float(value[0]) / float(value[1]) if value[1] else 0.0
    return float(value)


def _coordinate(parts: object) -> float | None:
    if not isinstance(parts, (tuple, list)) or len(parts) != 3:
        return None
    degrees, minutes, seconds = (_rational(part) for part in parts)
    return degrees + minutes / 60 + seconds / 3600


def _parse_gps(exif: Image.Exif) -> tuple[float | None, float | None]:
    try:
        gps = exif.get_ifd(GPS_TAG)
    except (KeyError, TypeError, AttributeError):
        gps = {}
    if not gps:
        return None, None

    latitude = _coordinate(gps.get(2))
    longitude = _coordinate(gps.get(4))
    lat_ref = gps.get(1, "N")
    lon_ref = gps.get(3, "E")
    if isinstance(lat_ref, bytes):
        lat_ref = lat_ref.decode(errors="ignore")
    if isinstance(lon_ref, bytes):
        lon_ref = lon_ref.decode(errors="ignore")
    if latitude is not None and str(lat_ref).upper() == "S":
        latitude *= -1
    if longitude is not None and str(lon_ref).upper() == "W":
        longitude *= -1
    return latitude, longitude


def open_oriented(path: Path) -> Image.Image:
    with Image.open(path) as image:
        image.load()
        return ImageOps.exif_transpose(image).copy()


def analysis_image(path: Path, max_size: int = 1024) -> Image.Image:
    image = open_oriented(path).convert("RGB")
    image.thumbnail((max_size, max_size), Image.Resampling.LANCZOS)
    return image


def quality_metrics(image: Image.Image) -> tuple[float, float, float]:
    sample = image.convert("L")
    sample.thumbnail((768, 768), Image.Resampling.LANCZOS)
    pixels = np.asarray(sample, dtype=np.float32) / 255.0
    brightness = float(pixels.mean())
    contrast = float(pixels.std())
    edges = np.asarray(sample.filter(ImageFilter.FIND_EDGES), dtype=np.float32)
    if min(edges.shape) > 8:
        edges = edges[4:-4, 4:-4]
    sharpness = float(edges.var())
    return sharpness, brightness, contrast


def load_photo(path: Path) -> PhotoRecord:
    fingerprint = file_fingerprint(path)
    sha256 = file_sha256(path)
    unique_id = hashlib.sha256(f"{sha256}:{path.resolve()}".encode()).hexdigest()[:16]
    with Image.open(path) as raw:
        exif = raw.getexif()
        captured_at = _parse_capture_time(exif, path)
        latitude, longitude = _parse_gps(exif)

    oriented = analysis_image(path, max_size=1024)
    sharpness, brightness, contrast = quality_metrics(oriented)
    width, height = open_oriented(path).size

    return PhotoRecord(
        id=unique_id,
        path=path.resolve(),
        filename=path.name,
        fingerprint=fingerprint,
        sha256=sha256,
        captured_at=captured_at,
        width=width,
        height=height,
        latitude=latitude,
        longitude=longitude,
        sharpness=sharpness,
        brightness=brightness,
        contrast=contrast,
    )


def exif_summary(photo: PhotoRecord) -> str:
    location = ""
    if photo.latitude is not None and photo.longitude is not None:
        location = f", GPS {photo.latitude:.4f},{photo.longitude:.4f}"
    return (
        f"captured {photo.captured_at.isoformat(timespec='minutes')}{location}, "
        f"{photo.width}x{photo.height}px"
    )


def exif_tag_name(tag: int) -> str:
    return ExifTags.TAGS.get(tag, str(tag))
