from __future__ import annotations

import base64
import io
from collections.abc import Callable, Iterable

from openai import OpenAI

from photo_album.cache import AnalysisCache
from photo_album.image_io import analysis_image, exif_summary
from photo_album.models import EventRanking, PhotoRecord, VisionBatch, VisionPhoto

VISION_PROMPT_VERSION = "phase1-v1"


def chunks(items: list[PhotoRecord], size: int) -> Iterable[list[PhotoRecord]]:
    for index in range(0, len(items), size):
        yield items[index : index + size]


def image_data_url(photo: PhotoRecord, max_size: int) -> str:
    image = analysis_image(photo.path, max_size=max_size)
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=82, optimize=True)
    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{encoded}"


class PhotoAI:
    def __init__(
        self,
        api_key: str,
        cache: AnalysisCache,
        luna_model: str,
        terra_model: str,
        batch_size: int = 8,
        client: OpenAI | None = None,
    ) -> None:
        self.client = client or OpenAI(api_key=api_key)
        self.cache = cache
        self.luna_model = luna_model
        self.terra_model = terra_model
        self.batch_size = batch_size

    def analyze_photos(
        self,
        photos: list[PhotoRecord],
        progress: Callable[[int, int], None] | None = None,
    ) -> None:
        missing: list[PhotoRecord] = []
        for photo in photos:
            key = self._vision_cache_key(photo)
            cached = self.cache.get(key)
            if cached:
                photo.ai = cached
            else:
                missing.append(photo)

        processed = len(photos) - len(missing)
        for batch in chunks(missing, self.batch_size):
            response = self._analyze_batch(batch)
            by_id = {item.photo_id: item for item in response.photos}
            for photo in batch:
                item = by_id.get(photo.id)
                if not item:
                    continue
                payload = item.model_dump()
                photo.ai = payload
                self.cache.put(self._vision_cache_key(photo), self.luna_model, payload)
            processed += len(batch)
            if progress:
                progress(processed, len(photos))

    def _analyze_batch(self, photos: list[PhotoRecord]) -> VisionBatch:
        content: list[dict] = [
            {
                "type": "input_text",
                "text": (
                    "Evaluate these vacation photos for a physical family photo album. "
                    "Treat each PHOTO_ID and the image immediately following it as one item. "
                    "Reject only obvious garbage, accidents, screenshots, severe blur, closed-eye "
                    "failures, or unusable exposure. Favor genuine family moments while retaining "
                    "scenery, establishing views, actions, and details needed to tell the trip "
                    "story. Do not identify people by name. Captions must be concise and literal, "
                    "invent emotions or facts. Return exactly one result for every PHOTO_ID."
                ),
            }
        ]
        for photo in photos:
            content.extend(
                [
                    {
                        "type": "input_text",
                        "text": f"PHOTO_ID={photo.id}; {exif_summary(photo)}",
                    },
                    {
                        "type": "input_image",
                        "image_url": image_data_url(photo, max_size=512),
                        "detail": "low",
                    },
                ]
            )

        response = self.client.responses.parse(
            model=self.luna_model,
            reasoning={"effort": "none"},
            store=False,
            input=[{"role": "user", "content": content}],
            text_format=VisionBatch,
        )
        if response.output_parsed is None:
            raise RuntimeError("Luna returned no structured photo analysis")
        return response.output_parsed

    def rank_event(self, event_name: str, photos: list[PhotoRecord]) -> EventRanking:
        if not photos:
            return EventRanking(event_name=event_name, ranked_photo_ids=[])

        content: list[dict] = [
            {
                "type": "input_text",
                "text": (
                    "Rank the strongest and most useful album photos for the event "
                    f"{event_name!r}. Balance family moments, technical quality, scenery, story "
                    "coverage, and variety. Penalize near-repeats even when each is individually "
                    "good. Rank every supplied PHOTO_ID once, best first. Do not identify unnamed "
                    "people."
                ),
            }
        ]
        for photo in photos:
            summary = photo.ai or {}
            content.extend(
                [
                    {
                        "type": "input_text",
                        "text": (
                            f"PHOTO_ID={photo.id}; local_score={photo.local_score}; "
                            f"scene={summary.get('scene', '')}; "
                            f"role={summary.get('story_role', '')}; "
                            f"family_value={summary.get('family_value', '')}; "
                            f"technical={summary.get('technical_quality', '')}"
                        ),
                    },
                    {
                        "type": "input_image",
                        "image_url": image_data_url(photo, max_size=768),
                        "detail": "low",
                    },
                ]
            )

        response = self.client.responses.parse(
            model=self.terra_model,
            reasoning={"effort": "low"},
            store=False,
            input=[{"role": "user", "content": content}],
            text_format=EventRanking,
        )
        if response.output_parsed is None:
            raise RuntimeError("Terra returned no structured event ranking")
        return response.output_parsed

    def _vision_cache_key(self, photo: PhotoRecord) -> str:
        return f"vision:{VISION_PROMPT_VERSION}:{self.luna_model}:{photo.fingerprint}"


def local_ai_fallback(photo: PhotoRecord) -> VisionPhoto:
    role = "family" if photo.local_score >= 65 else "other"
    return VisionPhoto(
        photo_id=photo.id,
        garbage=photo.reject_reason is not None,
        reject_reason=photo.reject_reason,
        scene="Vacation moment",
        people_count=0,
        technical_quality=max(0, min(10, round(photo.local_score / 10))),
        composition=5,
        family_value=5,
        uniqueness=5,
        story_role=role,
        caption="",
        confidence=0.45,
    )
