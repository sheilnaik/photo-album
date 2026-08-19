from __future__ import annotations

import math
from collections import defaultdict
from datetime import timedelta

import imagehash

from photo_album.image_io import analysis_image
from photo_album.models import PhotoRecord


def score_photo(photo: PhotoRecord) -> None:
    exposure = max(0.0, 1.0 - abs(photo.brightness - 0.5) / 0.5)
    contrast = min(1.0, photo.contrast / 0.24)
    sharpness = min(1.0, math.log1p(photo.sharpness) / math.log1p(900.0))
    megapixels = photo.width * photo.height / 1_000_000
    resolution = min(1.0, megapixels / 8.0)

    photo.local_score = round(
        100 * (0.42 * sharpness + 0.28 * exposure + 0.16 * contrast + 0.14 * resolution),
        2,
    )

    warnings: list[str] = []
    if photo.brightness < 0.08:
        warnings.append("very dark")
    elif photo.brightness > 0.94:
        warnings.append("very bright")
    if photo.sharpness < 16:
        warnings.append("possibly blurry")
    if min(photo.width, photo.height) < 900:
        warnings.append("low print resolution")
    photo.quality_warnings = warnings

    if photo.brightness < 0.015:
        photo.reject_reason = "Almost completely black"
    elif photo.brightness > 0.995 and photo.contrast < 0.01:
        photo.reject_reason = "Almost completely white"
    elif min(photo.width, photo.height) < 320:
        photo.reject_reason = "Too small for an album"


class _UnionFind:
    def __init__(self, ids: list[str]) -> None:
        self.parent = {item: item for item in ids}

    def find(self, item: str) -> str:
        while self.parent[item] != item:
            self.parent[item] = self.parent[self.parent[item]]
            item = self.parent[item]
        return item

    def union(self, left: str, right: str) -> None:
        left_root = self.find(left)
        right_root = self.find(right)
        if left_root != right_root:
            self.parent[right_root] = left_root


def group_duplicates(photos: list[PhotoRecord], distance: int = 5) -> None:
    for photo in photos:
        photo.perceptual_hash = str(imagehash.phash(analysis_image(photo.path, max_size=512)))

    union = _UnionFind([photo.id for photo in photos])
    by_sha: dict[str, list[PhotoRecord]] = defaultdict(list)
    for photo in photos:
        by_sha[photo.sha256].append(photo)
    for matches in by_sha.values():
        for match in matches[1:]:
            union.union(matches[0].id, match.id)

    ordered = sorted(photos, key=lambda photo: photo.captured_at)
    for index, photo in enumerate(ordered):
        left_hash = imagehash.hex_to_hash(photo.perceptual_hash)
        for other in ordered[index + 1 :]:
            if other.captured_at - photo.captured_at > timedelta(minutes=4):
                break
            right_hash = imagehash.hex_to_hash(other.perceptual_hash)
            if left_hash - right_hash <= distance:
                union.union(photo.id, other.id)

    groups: dict[str, list[PhotoRecord]] = defaultdict(list)
    for photo in photos:
        groups[union.find(photo.id)].append(photo)

    group_number = 0
    for members in groups.values():
        if len(members) < 2:
            continue
        group_number += 1
        group_id = f"dup-{group_number:04d}"
        for photo in members:
            photo.duplicate_group = group_id
