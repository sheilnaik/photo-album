from __future__ import annotations

import argparse
import platform
import subprocess
import threading
import uuid
import webbrowser
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.requests import Request

from photo_album.config import AppSettings
from photo_album.export import export_result
from photo_album.image_io import analysis_image
from photo_album.models import JobSnapshot, PipelineResult, StartJobRequest
from photo_album.pipeline import PhotoPipeline, PipelineOptions

PACKAGE_DIR = Path(__file__).parent


@dataclass(slots=True)
class Job:
    id: str
    status: str = "queued"
    stage: str = "queued"
    progress: int = 0
    message: str = "Waiting to begin"
    error: str | None = None
    result: PipelineResult | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)

    def update(self, stage: str, progress: int, message: str) -> None:
        with self.lock:
            self.stage = stage
            self.progress = progress
            self.message = message

    def snapshot(self) -> JobSnapshot:
        with self.lock:
            return JobSnapshot(
                id=self.id,
                status=self.status,  # type: ignore[arg-type]
                stage=self.stage,
                progress=self.progress,
                message=self.message,
                error=self.error,
            )


class JobManager:
    def __init__(self, settings: AppSettings) -> None:
        self.settings = settings
        self.jobs: dict[str, Job] = {}
        self.lock = threading.Lock()

    def create(self, request: StartJobRequest) -> Job:
        job = Job(id=uuid.uuid4().hex[:12])
        with self.lock:
            self.jobs[job.id] = job
        thread = threading.Thread(target=self._run, args=(job, request), daemon=True)
        thread.start()
        return job

    def get(self, job_id: str) -> Job:
        with self.lock:
            job = self.jobs.get(job_id)
        if not job:
            raise KeyError(job_id)
        return job

    def _run(self, job: Job, request: StartJobRequest) -> None:
        try:
            job.status = "running"
            pipeline = PhotoPipeline(self.settings)
            result = pipeline.run(
                PipelineOptions(
                    folder=Path(request.folder),
                    target_count=request.target_count,
                    use_ai=request.use_ai,
                ),
                progress=job.update,
            )
            job.result = result
            job.status = "completed"
        except Exception as exc:
            job.status = "failed"
            job.error = str(exc)
            job.message = "The analysis could not finish"


def create_app(settings: AppSettings | None = None) -> FastAPI:
    resolved_settings = settings or AppSettings()
    resolved_settings.ensure_directories()
    manager = JobManager(resolved_settings)
    app = FastAPI(title="Photo Album Curator", version="0.1.0")
    app.state.manager = manager
    app.state.settings = resolved_settings
    app.mount("/static", StaticFiles(directory=PACKAGE_DIR / "static"), name="static")
    templates = Jinja2Templates(directory=PACKAGE_DIR / "templates")

    @app.get("/")
    def index(request: Request) -> Any:
        return templates.TemplateResponse(
            request,
            "index.html",
            {"ai_configured": bool(resolved_settings.openai_api_key)},
        )

    @app.get("/api/health")
    def health() -> dict:
        return {"status": "ok", "ai_configured": bool(resolved_settings.openai_api_key)}

    @app.post("/api/folders/select")
    def select_folder() -> dict:
        if platform.system() != "Darwin":
            return {"folder": None, "supported": False}
        script = 'POSIX path of (choose folder with prompt "Choose your vacation photo folder")'
        try:
            result = subprocess.run(
                ["osascript", "-e", script],
                check=True,
                capture_output=True,
                text=True,
                timeout=120,
            )
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            return {"folder": None, "supported": True}
        return {"folder": result.stdout.strip().rstrip("/"), "supported": True}

    @app.post("/api/jobs", response_model=JobSnapshot)
    def start_job(payload: StartJobRequest) -> JobSnapshot:
        folder = Path(payload.folder).expanduser()
        if not folder.is_dir():
            raise HTTPException(status_code=400, detail="Choose a folder that exists on this Mac.")
        return manager.create(payload).snapshot()

    @app.get("/api/jobs/{job_id}", response_model=JobSnapshot)
    def job_status(job_id: str) -> JobSnapshot:
        try:
            return manager.get(job_id).snapshot()
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Job not found") from exc

    @app.get("/api/jobs/{job_id}/results")
    def job_results(job_id: str) -> dict:
        job = _completed_job(manager, job_id)
        assert job.result is not None
        result = job.result
        return {
            "folder": str(result.folder),
            "summary": {
                "total": len(result.photos),
                "selected": len(result.selected),
                "rejected": len(result.rejected),
                "events": len(result.events),
            },
            "warnings": result.warnings,
            "events": [
                {
                    "id": event.id,
                    "name": event.name,
                    "count": sum(1 for photo in result.selected if photo.event_id == event.id),
                }
                for event in result.events
            ],
            "photos": [serialize_photo(photo, job_id) for photo in result.selected],
            "output_folder": str(result.output_folder) if result.output_folder else None,
        }

    @app.get("/api/jobs/{job_id}/thumbnail/{photo_id}")
    def thumbnail(job_id: str, photo_id: str) -> FileResponse:
        job = _completed_job(manager, job_id)
        assert job.result is not None
        photo = next((item for item in job.result.photos if item.id == photo_id), None)
        if not photo:
            raise HTTPException(status_code=404, detail="Photo not found")
        destination = resolved_settings.thumbnail_dir / f"{photo.fingerprint}.jpg"
        if not destination.exists():
            image = analysis_image(photo.path, max_size=900)
            image.save(destination, "JPEG", quality=84, optimize=True)
        return FileResponse(destination, media_type="image/jpeg")

    @app.post("/api/jobs/{job_id}/export")
    def export(job_id: str) -> dict:
        job = _completed_job(manager, job_id)
        assert job.result is not None
        if job.result.output_folder and job.result.output_folder.exists():
            output = job.result.output_folder
        else:
            output = export_result(job.result)
        return {"output_folder": str(output)}

    return app


def _completed_job(manager: JobManager, job_id: str) -> Job:
    try:
        job = manager.get(job_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Job not found") from exc
    if job.status != "completed" or job.result is None:
        raise HTTPException(status_code=409, detail="Analysis is not complete")
    return job


def serialize_photo(photo: Any, job_id: str) -> dict:
    return {
        "id": photo.id,
        "filename": photo.filename,
        "event": photo.event_name,
        "captured_at": photo.captured_at.isoformat(),
        "score": photo.selection_score,
        "caption": photo.ai.get("caption", ""),
        "story_role": photo.ai.get("story_role", "other"),
        "warnings": photo.quality_warnings,
        "thumbnail": f"/api/jobs/{job_id}/thumbnail/{photo.id}",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Launch the local Photo Album Curator")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(f"http://{args.host}:{args.port}")).start()
    uvicorn.run(create_app(), host=args.host, port=args.port, log_level="info")
