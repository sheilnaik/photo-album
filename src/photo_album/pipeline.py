from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from photo_album.ai import PhotoAI, local_ai_fallback
from photo_album.cache import AnalysisCache
from photo_album.config import AppSettings
from photo_album.image_io import discover_photos, load_photo
from photo_album.models import EventGroup, PhotoRecord, PipelineResult
from photo_album.quality import group_duplicates, score_photo

ProgressCallback = Callable[[str, int, str], None]


@dataclass(frozen=True, slots=True)
class PipelineOptions:
    folder: Path
    target_count: int = 90
    use_ai: bool = True


def haversine_km(left: PhotoRecord, right: PhotoRecord) -> float | None:
    if None in (left.latitude, left.longitude, right.latitude, right.longitude):
        return None
    assert left.latitude is not None
    assert left.longitude is not None
    assert right.latitude is not None
    assert right.longitude is not None
    radius = 6371.0
    lat1, lat2 = math.radians(left.latitude), math.radians(right.latitude)
    delta_lat = math.radians(right.latitude - left.latitude)
    delta_lon = math.radians(right.longitude - left.longitude)
    a = (
        math.sin(delta_lat / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin(delta_lon / 2) ** 2
    )
    return 2 * radius * math.asin(math.sqrt(a))


def cluster_events(photos: list[PhotoRecord]) -> list[EventGroup]:
    if not photos:
        return []
    ordered = sorted(photos, key=lambda photo: photo.captured_at)
    events: list[list[PhotoRecord]] = [[ordered[0]]]

    for photo in ordered[1:]:
        previous = events[-1][-1]
        gap = photo.captured_at - previous.captured_at
        distance = haversine_km(previous, photo)
        new_day = photo.captured_at.date() != previous.captured_at.date()
        moved_far = distance is not None and distance > 5 and gap > timedelta(minutes=15)
        if new_day or gap > timedelta(minutes=90) or moved_far:
            events.append([photo])
        else:
            events[-1].append(photo)

    first_day = ordered[0].captured_at.date()
    groups: list[EventGroup] = []
    for index, members in enumerate(events, start=1):
        start = members[0].captured_at
        end = members[-1].captured_at
        day = (start.date() - first_day).days + 1
        period = _day_period(start)
        event_id = f"event-{index:03d}"
        name = f"Day {day} · {period}"
        group = EventGroup(
            id=event_id,
            name=name,
            start=start,
            end=end,
            photo_ids=[photo.id for photo in members],
        )
        groups.append(group)
        for photo in members:
            photo.event_id = event_id
            photo.event_name = name
    return groups


def _day_period(value: datetime) -> str:
    if value.hour < 6:
        return "Early morning"
    if value.hour < 12:
        return "Morning"
    if value.hour < 17:
        return "Afternoon"
    if value.hour < 21:
        return "Evening"
    return "Night"


def name_events_from_ai(events: list[EventGroup], photos: list[PhotoRecord]) -> None:
    by_id = {photo.id: photo for photo in photos}
    for event in events:
        scenes = [
            str(by_id[photo_id].ai.get("scene", "")).strip()
            for photo_id in event.photo_ids
            if by_id[photo_id].ai
        ]
        scenes = [scene for scene in scenes if scene and scene.lower() != "vacation moment"]
        if not scenes:
            continue
        scene = Counter(scenes).most_common(1)[0][0]
        prefix = event.name.split("·", maxsplit=1)[0].strip()
        event.name = f"{prefix} · {scene[:44].strip().title()}"
        for photo_id in event.photo_ids:
            by_id[photo_id].event_name = event.name


def combined_score(photo: PhotoRecord) -> float:
    if not photo.ai:
        return photo.local_score
    ai = photo.ai
    score = (
        0.25 * photo.local_score
        + 3.0 * float(ai.get("family_value", 5))
        + 2.0 * float(ai.get("technical_quality", 5))
        + 1.5 * float(ai.get("composition", 5))
        + 1.0 * float(ai.get("uniqueness", 5))
    )
    role = ai.get("story_role")
    if role in {"establishing", "action", "candid", "scenery"}:
        score += 3
    return round(score, 2)


def _best_from_duplicate_groups(photos: list[PhotoRecord]) -> list[PhotoRecord]:
    ungrouped: list[PhotoRecord] = []
    grouped: dict[str, list[PhotoRecord]] = defaultdict(list)
    for photo in photos:
        if photo.duplicate_group:
            grouped[photo.duplicate_group].append(photo)
        else:
            ungrouped.append(photo)
    for members in grouped.values():
        ungrouped.append(max(members, key=combined_score))
    return ungrouped


def allocate_event_quotas(
    events: list[EventGroup], available: dict[str, int], target: int
) -> dict[str, int]:
    active = [event for event in events if available.get(event.id, 0) > 0]
    if not active:
        return {}
    target = min(target, sum(available.values()))
    quotas = {event.id: 0 for event in active}

    if target >= len(active):
        for event in active:
            quotas[event.id] = 1
        remaining = target - len(active)
    else:
        for event in sorted(active, key=lambda item: available[item.id], reverse=True)[:target]:
            quotas[event.id] = 1
        return quotas

    while remaining > 0:
        candidates = [event for event in active if quotas[event.id] < available[event.id]]
        if not candidates:
            break
        event = max(
            candidates,
            key=lambda item: math.sqrt(available[item.id]) / (quotas[item.id] + 1),
        )
        quotas[event.id] += 1
        remaining -= 1
    return quotas


def select_photos(photos: list[PhotoRecord], events: list[EventGroup], target: int) -> None:
    eligible = [
        photo for photo in photos if not photo.reject_reason and not photo.ai.get("garbage", False)
    ]
    eligible = _best_from_duplicate_groups(eligible)
    by_event: dict[str, list[PhotoRecord]] = defaultdict(list)
    for photo in eligible:
        photo.selection_score = combined_score(photo)
        by_event[photo.event_id].append(photo)

    event_by_id = {event.id: event for event in events}
    for event_id, members in by_event.items():
        ranked = event_by_id[event_id].ranked_photo_ids
        rank_index = {photo_id: index for index, photo_id in enumerate(ranked)}
        members.sort(
            key=lambda photo: (
                (
                    rank_index.get(photo.id, len(rank_index) + 1),
                    -photo.selection_score,
                )
                if ranked
                else (0, -photo.selection_score)
            )
        )

    available = {event.id: len(by_event[event.id]) for event in events}
    quotas = allocate_event_quotas(events, available, target)
    selected_ids: set[str] = set()
    for event in events:
        selected_ids.update(photo.id for photo in by_event[event.id][: quotas.get(event.id, 0)])

    for photo in photos:
        photo.selected = photo.id in selected_ids


class PhotoPipeline:
    def __init__(self, settings: AppSettings | None = None) -> None:
        self.settings = settings or AppSettings()
        self.settings.ensure_directories()

    def run(
        self, options: PipelineOptions, progress: ProgressCallback | None = None
    ) -> PipelineResult:
        folder = options.folder.expanduser().resolve()
        if not folder.is_dir():
            raise ValueError(f"Photo folder does not exist: {folder}")

        self._progress(progress, "scan", 3, "Finding HEIC and JPEG photos")
        paths = discover_photos(folder)
        if not paths:
            raise ValueError("No HEIC or JPEG photos were found in that folder")

        photos: list[PhotoRecord] = []
        for index, path in enumerate(paths, start=1):
            try:
                photo = load_photo(path)
                score_photo(photo)
                photos.append(photo)
            except Exception as exc:  # A bad file should not stop an entire vacation.
                self._progress(
                    progress,
                    "scan",
                    3 + round(27 * index / len(paths)),
                    f"Skipped {path.name}: {exc}",
                )
                continue
            self._progress(
                progress,
                "scan",
                3 + round(27 * index / len(paths)),
                f"Reading metadata and quality · {index}/{len(paths)}",
            )
        if not photos:
            raise ValueError("The photos were found but none could be read")

        self._progress(progress, "duplicates", 32, "Grouping bursts and near-duplicates")
        group_duplicates(photos)

        self._progress(progress, "events", 45, "Building the trip timeline")
        events = cluster_events(photos)
        warnings: list[str] = []

        ai_enabled = options.use_ai and bool(self.settings.openai_api_key)
        if options.use_ai and not ai_enabled:
            warnings.append("No OpenAI API key was found, so this run used local-only scoring.")

        if ai_enabled:
            self._progress(progress, "luna", 50, "Luna is screening the usable photos")
            assert self.settings.openai_api_key is not None
            ai = PhotoAI(
                api_key=self.settings.openai_api_key,
                cache=AnalysisCache(self.settings.cache_db),
                luna_model=self.settings.luna_model,
                terra_model=self.settings.terra_model,
                batch_size=self.settings.batch_size,
            )
            analyzable = [photo for photo in photos if not photo.reject_reason]
            try:
                ai.analyze_photos(
                    analyzable,
                    progress=lambda done, total: self._progress(
                        progress,
                        "luna",
                        50 + round(22 * done / max(total, 1)),
                        f"Luna screening · {done}/{total}",
                    ),
                )
                name_events_from_ai(events, photos)

                by_id = {photo.id: photo for photo in photos}
                for event_index, event in enumerate(events, start=1):
                    candidates = [
                        by_id[photo_id]
                        for photo_id in event.photo_ids
                        if not by_id[photo_id].reject_reason
                        and not by_id[photo_id].ai.get("garbage", False)
                    ]
                    candidates.sort(key=combined_score, reverse=True)
                    candidates = _best_from_duplicate_groups(candidates)[:24]
                    ranking = ai.rank_event(event.name, candidates)
                    event.ranked_photo_ids = ranking.ranked_photo_ids
                    self._progress(
                        progress,
                        "terra",
                        73 + round(17 * event_index / max(len(events), 1)),
                        f"Terra comparing event {event_index}/{len(events)}",
                    )
            except Exception as exc:
                warnings.append(
                    f"AI analysis could not finish; local scoring was used instead: {exc}"
                )
                for photo in photos:
                    if not photo.ai:
                        photo.ai = local_ai_fallback(photo).model_dump()
        else:
            for photo in photos:
                photo.ai = local_ai_fallback(photo).model_dump()

        self._progress(progress, "selection", 92, "Balancing quality, coverage, and variety")
        select_photos(photos, events, options.target_count)
        self._progress(progress, "complete", 100, "Your album shortlist is ready")
        return PipelineResult(
            folder=folder,
            photos=sorted(photos, key=lambda photo: photo.captured_at),
            events=events,
            target_count=options.target_count,
            warnings=warnings,
        )

    @staticmethod
    def _progress(
        callback: ProgressCallback | None,
        stage: str,
        percentage: int,
        message: str,
    ) -> None:
        if callback:
            callback(stage, min(100, max(0, percentage)), message)
