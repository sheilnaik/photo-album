from __future__ import annotations

import csv
import html
import io
import json
import shutil
from pathlib import Path

from PIL import ImageCms

from photo_album.image_io import open_oriented
from photo_album.models import PhotoRecord, PipelineResult


def unique_output_folder(source: Path) -> Path:
    base = source.parent / f"{source.name} - Album Selection"
    if not base.exists():
        return base
    number = 2
    while True:
        candidate = source.parent / f"{source.name} - Album Selection ({number})"
        if not candidate.exists():
            return candidate
        number += 1


def export_result(result: PipelineResult) -> Path:
    output = unique_output_folder(result.folder)
    originals = output / "01 Selected Originals"
    upload = output / "02 Upload Ready"
    reports = output / "03 Reports"
    originals.mkdir(parents=True)
    upload.mkdir(parents=True)
    reports.mkdir(parents=True)

    selected = sorted(result.selected, key=lambda photo: photo.captured_at)
    manifest: list[dict] = []
    for index, photo in enumerate(selected, start=1):
        event_slug = safe_filename(photo.event_name.replace("·", "-")).strip(" -")
        original_name = f"{index:03d} - {event_slug} - {safe_filename(photo.filename)}"
        shutil.copy2(photo.path, originals / original_name)

        jpeg_name = f"{index:03d} - {event_slug}.jpg"
        _write_upload_jpeg(photo, upload / jpeg_name)
        manifest.append(
            {
                "order": index,
                "photo_id": photo.id,
                "original": str(photo.path),
                "upload_file": jpeg_name,
                "event": photo.event_name,
                "captured_at": photo.captured_at.isoformat(),
                "caption": photo.ai.get("caption", ""),
                "selection_score": photo.selection_score,
                "story_role": photo.ai.get("story_role", ""),
                "quality_warnings": photo.quality_warnings,
            }
        )

    (reports / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    _write_manifest_csv(reports / "manifest.csv", manifest)
    _write_report(reports / "review.html", result, manifest)
    result.output_folder = output
    return output


def safe_filename(value: str) -> str:
    cleaned = "".join(character for character in value if character not in '<>:"/\\|?*')
    return " ".join(cleaned.split())[:120] or "Photo"


def _write_upload_jpeg(photo: PhotoRecord, destination: Path) -> None:
    image = open_oriented(photo.path)
    icc_profile = image.info.get("icc_profile")
    # Browser and consumer photo-book workflows are most predictable with sRGB JPEGs.
    try:
        if icc_profile:
            srgb = ImageCms.createProfile("sRGB")
            source = ImageCms.ImageCmsProfile(io.BytesIO(icc_profile))
            image = ImageCms.profileToProfile(image, source, srgb, outputMode="RGB")
    except Exception:
        pass
    if image.mode != "RGB":
        image = image.convert("RGB")
    image.save(destination, "JPEG", quality=95, subsampling=0, optimize=True)


def _write_manifest_csv(path: Path, rows: list[dict]) -> None:
    fields = [
        "order",
        "photo_id",
        "original",
        "upload_file",
        "event",
        "captured_at",
        "caption",
        "selection_score",
        "story_role",
        "quality_warnings",
    ]
    with path.open("w", newline="", encoding="utf-8") as output:
        writer = csv.DictWriter(output, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            serialized = dict(row)
            serialized["quality_warnings"] = "; ".join(row["quality_warnings"])
            writer.writerow(serialized)


def _write_report(path: Path, result: PipelineResult, manifest: list[dict]) -> None:
    cards = []
    for row in manifest:
        image_path = f"../02 Upload Ready/{row['upload_file']}"
        caption = html.escape(row["caption"] or row["event"])
        cards.append(
            f"""
            <article><img src="{html.escape(image_path)}" alt="{caption}">
            <div><strong>{row["order"]:03d}</strong> {caption}</div></article>
            """
        )
    document = f"""<!doctype html>
    <html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
    <title>{html.escape(result.folder.name)} album shortlist</title>
    <style>
    body{{margin:0;padding:32px;background:#f4efe5;color:#17332d;font:15px system-ui,sans-serif}}
    header{{max-width:1100px;margin:auto auto 28px}}
    h1{{font:700 40px Georgia,serif;margin:0 0 8px}}
    main{{max-width:1100px;margin:auto;display:grid;grid-template-columns:repeat(
      auto-fill,minmax(210px,1fr));gap:18px}}
    article{{background:white;border-radius:14px;overflow:hidden;
      box-shadow:0 8px 28px #21352d18}}
    img{{width:100%;height:190px;object-fit:cover;display:block}}
    article div{{padding:12px;line-height:1.4}}
    </style></head><body><header><h1>{html.escape(result.folder.name)}</h1>
    <p>{len(manifest)} selected from {len(result.photos)} photos across
    {len(result.events)} events.</p>
    </header><main>{"".join(cards)}</main></body></html>"""
    path.write_text(document, encoding="utf-8")
