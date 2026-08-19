# Photo Album Curator

A local-first Mac app that turns a folder of vacation JPEG/HEIC photos into a balanced, upload-ready album shortlist.

Phase 1 scans the originals without modifying them, rejects unusable frames, groups bursts and near-duplicates, infers trip events from capture time and GPS metadata, and selects a target number of photos across the full trip. With an OpenAI API key, GPT-5.6 Luna evaluates individual photos and drafts captions; GPT-5.6 Terra compares the finalists within each event.

## What it produces

The browser UI exports a sibling folder next to the source folder:

```text
Colorado 2026 - Album Selection/
├── 01 Selected Originals/   # untouched HEIC/JPEG copies
├── 02 Upload Ready/         # ordered, full-resolution sRGB JPEGs
└── 03 Reports/
    ├── manifest.csv
    ├── manifest.json
    └── review.html
```

The manifest includes album order, source path, inferred event, capture time, score, story role, quality warnings, and an optional AI caption.

## Run it on a Mac

You need Python 3.11 or newer.

```bash
git clone https://github.com/sheilnaik/photo-album.git
cd photo-album
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
cp .env.example .env
photo-album
```

The command opens `http://127.0.0.1:8765`. Choose a folder using the native Mac folder picker, choose an album size, and start the run.

The app works without an API key using metadata, technical quality, and similarity scoring. To add visual judgment and captions, put an API key in `.env`:

```dotenv
OPENAI_API_KEY=your-key-here
PHOTO_ALBUM_LUNA_MODEL=gpt-5.6-luna
PHOTO_ALBUM_TERRA_MODEL=gpt-5.6-terra
```

## How selection works

| Stage | Runs where | Purpose |
| --- | --- | --- |
| Ingest | Mac | Recursively finds `.jpg`, `.jpeg`, `.heic`, and `.heif`; reads EXIF time/GPS and never changes originals. |
| Quality gate | Mac | Scores sharpness, exposure, contrast, and print resolution; hard-rejects only clearly unusable files. |
| Similarity | Mac | Uses exact hashes plus perceptual hashes to group duplicate files, bursts, and near-repeats. |
| Event discovery | Mac | Splits the timeline using day boundaries, time gaps, and meaningful location changes. |
| Visual screen | GPT-5.6 Luna | Reviews resized 512 px previews in economical batches; scores quality, family value, story role, uniqueness, and creates a factual caption. |
| Event ranking | GPT-5.6 Terra | Compares only the best 24 candidates per event, penalizing repeats and balancing people, scenery, action, and details. |
| Coverage | Mac | Allocates the requested count across events, guarantees coverage when space permits, and keeps one best frame per duplicate group. |
| Export | Mac | Copies selected originals and creates ordered, color-normalized JPEGs suitable for common album uploaders. |

Responses are structured with Pydantic models and cached by file fingerprint, model, and prompt version. Re-running an unchanged folder avoids paying to analyze the same photo again.

## Privacy and captions

- In local-only mode, no image leaves the Mac.
- In AI mode, resized previews—not full-resolution originals—are sent to the OpenAI API. API requests use `store=false`.
- Phase 1 does not perform named face recognition. Captions remain factual and generic (for example, “Family walking beside the lake”). A later opt-in identity profile can associate user-approved reference portraits and names without teaching the app to guess identities.
- The app never deletes, moves, edits, or overwrites source photos.

## Develop and test

```bash
python -m pip install -e '.[dev]'
ruff check .
pytest --cov=photo_album
```

The test suite builds temporary JPEG fixtures, so it does not require a personal photo library or an API key.

## Phase boundaries

Phase 1 intentionally stops at an upload-ready folder. The next phases can add:

1. An itinerary MCP adapter that supplies known cities, reservations, and activities as event-name hints.
2. Opt-in family identity profiles and name-aware captions, with a review screen before names are exported.
3. Non-destructive crop/exposure suggestions rendered as separate output files.
4. A provider adapter for a photo-book service. This should be chosen after confirming that the preferred service offers a supported album-creation API; browser automation should not be the default for paid orders.

## Cost controls

- Luna sees small previews in batches of eight.
- Terra sees only de-duplicated event finalists.
- Local rejection happens before model calls.
- Cached results are reused for unchanged files.
- AI can be disabled per run.

Actual spend depends on trip size, image tokenization, and current API pricing. Keep model names configurable so the app can follow model availability without code changes.

## Current limitations

- Event inference is metadata-first; camera clocks with the wrong timezone can split an event incorrectly.
- Similarity grouping is intentionally conservative and limited to photos taken within four minutes.
- Local scoring cannot reliably detect expressions, closed eyes, or who is in a photo; those judgments require AI mode.
- Export creates new JPEG copies but does not yet perform aesthetic crop or exposure edits.
