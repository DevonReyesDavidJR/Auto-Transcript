import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
import subprocess
from typing import Any

from fastapi import BackgroundTasks, Body, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError

from backend.config import (
    AppPaths,
    DEFAULT_MAX_DURATION_SEC,
    DEFAULT_MIN_LIKES,
    DEFAULT_SCAN_LIMIT,
    PROJECT_ROOT,
)
from backend.db import Database
from backend.models import AppSettings, BlurBox, Channel, JobState, Segment, Video
from backend.pipeline.orchestrator import PipelineOrchestrator
from backend.pipeline.timing import annotate_estimated_overflow
from backend.providers.ai import ProviderConfigError, validate_provider_settings
from backend.providers.douyin import (
    DouyinAuthError,
    DouyinFetchError,
    get_douyin_provider,
)

_CORS_ORIGINS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
]


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _to_media_url(file_path: str | None, base_dir: Path, prefix: str) -> str | None:
    if not file_path:
        return None
    try:
        rel = Path(file_path).resolve().relative_to(base_dir.resolve())
    except ValueError:
        return None
    return f"{prefix}/{rel.as_posix()}"


class ChannelCreate(BaseModel):
    name: str
    profile_url: str
    min_likes: int = DEFAULT_MIN_LIKES
    max_duration_sec: int = DEFAULT_MAX_DURATION_SEC


class ScanRequest(BaseModel):
    load_more: bool = False


class VideoFromUrlRequest(BaseModel):
    url: str


class SegmentsUpdateRequest(BaseModel):
    segments: list[Segment]


class RenderRequest(BaseModel):
    allow_overflow: bool = False
    tts_voice: str | None = None
    ducking_db: float | None = None
    output_resolution: str | None = None


class TestCookieRequest(BaseModel):
    douyin_cookie: str | None = None
    douyin_provider: str | None = None
    douyin_api_base_url: str | None = None
    douyin_api_key: str | None = None


class VideoResponse(Video):
    raw_media_url: str | None = None
    preview_frame_url: str | None = None
    output_media_url: str | None = None


class VideoDetailResponse(VideoResponse):
    segments: list[Segment] = Field(default_factory=list)


def _serialize_video(
    video: Video,
    paths: AppPaths,
    segments: list[Segment] | None = None,
) -> VideoResponse | VideoDetailResponse:
    media = {
        "raw_media_url": _to_media_url(video.raw_path, paths.raw_dir, "/media/raw"),
        "preview_frame_url": _to_media_url(
            video.preview_frame_path, paths.work_dir, "/media/work"
        ),
        "output_media_url": _to_media_url(
            video.output_path, paths.outputs_dir, "/media/outputs"
        ),
    }
    base = {**video.model_dump(), **media}
    if segments is None:
        return VideoResponse(**base)
    return VideoDetailResponse(**base, segments=segments)


def _scan_channel_sync(
    db: Database, channel: Channel, load_more: bool = False
) -> dict[str, Any]:
    provider = get_douyin_provider(db.get_settings())
    page = provider.fetch_channel_videos(
        channel.profile_url,
        min_likes=channel.min_likes,
        max_duration_sec=channel.max_duration_sec,
        limit=DEFAULT_SCAN_LIMIT,
        cursor=channel.next_cursor if load_more else None,
    )
    video_ids = [db.upsert_video(meta, channel_id=channel.id) for meta in page.videos]
    db.upsert_channel(
        name=channel.name,
        profile_url=channel.profile_url,
        min_likes=channel.min_likes,
        max_duration_sec=channel.max_duration_sec,
        next_cursor=page.next_cursor,
        last_scanned_at=_utc_now(),
    )
    return {
        "channel_id": channel.id,
        "found": len(video_ids),
        "has_more": page.has_more,
        "next_cursor": page.next_cursor,
        "video_ids": video_ids,
    }


def create_app(root_dir: Path | None = None) -> FastAPI:
    paths = AppPaths(root_dir or PROJECT_ROOT)
    paths.ensure_dirs()
    db = Database(paths.db_path)
    db.init_db()
    orchestrator = PipelineOrchestrator(db=db, paths=paths)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        stop_event = asyncio.Event()

        async def _auto_scan_loop() -> None:
            while not stop_event.is_set():
                interval_hours = db.get_settings().auto_scan_interval_hours
                wait_sec = interval_hours * 3600 if interval_hours > 0 else 60
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=wait_sec)
                    break
                except asyncio.TimeoutError:
                    pass
                if db.get_settings().auto_scan_interval_hours <= 0:
                    continue
                for ch in db.list_channels():
                    try:
                        await asyncio.to_thread(_scan_channel_sync, db, ch, False)
                    except (DouyinAuthError, DouyinFetchError):
                        break

        task = asyncio.create_task(_auto_scan_loop())
        try:
            yield
        finally:
            stop_event.set()
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    app = FastAPI(title="Douyin-to-Thai Shorts Studio", lifespan=lifespan)
    app.state.paths = paths
    app.state.db = db
    app.state.orchestrator = orchestrator

    app.add_middleware(
        CORSMiddleware,
        allow_origins=_CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(DouyinAuthError)
    async def _douyin_auth_error_handler(_request: Request, exc: DouyinAuthError):
        detail = str(exc).strip()
        message = (
            "Cookie hoặc thông tin xác thực Douyin đã hết hạn hoặc bị chặn captcha. "
            "Vui lòng mở Cài đặt để cập nhật Cookie Douyin mới."
        )
        if detail:
            message = f"{message} ({detail})"
        return JSONResponse(status_code=401, content={"detail": message})

    @app.exception_handler(ProviderConfigError)
    async def _provider_config_error_handler(
        _request: Request, exc: ProviderConfigError
    ):
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    @app.exception_handler(DouyinFetchError)
    async def _douyin_fetch_error_handler(_request: Request, exc: DouyinFetchError):
        return JSONResponse(status_code=502, content={"detail": str(exc)})

    # --- Channels ---

    @app.get("/api/channels", response_model=list[Channel])
    def list_channels() -> list[Channel]:
        return db.list_channels()

    @app.post("/api/channels", response_model=Channel)
    def create_channel(payload: ChannelCreate) -> Channel:
        channel_id = db.upsert_channel(
            name=payload.name.strip(),
            profile_url=payload.profile_url.strip(),
            min_likes=payload.min_likes,
            max_duration_sec=payload.max_duration_sec,
        )
        channel = db.get_channel(channel_id)
        if channel is None:
            raise HTTPException(status_code=500, detail="Failed to save channel")
        return channel

    @app.delete("/api/channels/{channel_id}")
    def delete_channel(channel_id: int) -> dict[str, Any]:
        if db.get_channel(channel_id) is None:
            raise HTTPException(status_code=404, detail="Channel not found")
        db.delete_channel(channel_id)
        return {"deleted": True, "id": channel_id}

    @app.post("/api/channels/scan-all")
    def scan_all_channels() -> dict[str, Any]:
        results = [_scan_channel_sync(db, ch, load_more=False) for ch in db.list_channels()]
        return {
            "channels_scanned": len(results),
            "total_found": sum(r["found"] for r in results),
            "results": results,
        }

    @app.post("/api/channels/{channel_id}/scan")
    def scan_channel(
        channel_id: int,
        load_more: bool = False,
        payload: ScanRequest | None = Body(default=None),
    ) -> dict[str, Any]:
        channel = db.get_channel(channel_id)
        if channel is None:
            raise HTTPException(status_code=404, detail="Channel not found")
        use_load_more = load_more or (payload.load_more if payload is not None else False)
        return _scan_channel_sync(db, channel, load_more=use_load_more)

    # --- Videos ---

    @app.post("/api/videos/from-url", response_model=VideoDetailResponse)
    def add_video_from_url(payload: VideoFromUrlRequest) -> VideoDetailResponse:
        provider = get_douyin_provider(db.get_settings())
        meta = provider.fetch_single_video(payload.url.strip())
        video_id = db.upsert_video(meta, channel_id=None)
        video = db.get_video(video_id)
        if video is None:
            raise HTTPException(status_code=500, detail="Failed to save video")
        return _serialize_video(video, paths, segments=db.get_segments(video_id))  # type: ignore[return-value]

    @app.get("/api/videos", response_model=list[VideoResponse])
    def list_videos(
        channel_id: int | None = None,
        status: str | None = None,
    ) -> list[VideoResponse]:
        return [
            _serialize_video(v, paths)  # type: ignore[misc]
            for v in db.list_videos(channel_id=channel_id, status=status)
        ]

    @app.get("/api/videos/{video_id}", response_model=VideoDetailResponse)
    def get_video(video_id: int) -> VideoDetailResponse:
        video = db.get_video(video_id)
        if video is None:
            raise HTTPException(status_code=404, detail="Video not found")
        return _serialize_video(video, paths, segments=db.get_segments(video_id))  # type: ignore[return-value]

    @app.put("/api/videos/{video_id}/segments")
    def update_segments(
        video_id: int,
        payload: SegmentsUpdateRequest | list[Segment],
    ) -> dict[str, Any]:
        video = db.get_video(video_id)
        if video is None:
            raise HTTPException(status_code=404, detail="Video not found")
        raw_segments = payload.segments if isinstance(payload, SegmentsUpdateRequest) else payload
        duration_sec = (
            video.duration_sec
            if video.duration_sec > 0
            else max((s.end_sec for s in raw_segments), default=0.0)
        )
        annotated = annotate_estimated_overflow(raw_segments, duration_sec)
        db.replace_segments(video_id, annotated)
        return {"video_id": video_id, "segments": [s.model_dump() for s in annotated]}

    @app.put("/api/videos/{video_id}/blur-box", response_model=VideoDetailResponse)
    def update_blur_box(video_id: int, blur_box: BlurBox) -> VideoDetailResponse:
        video = db.get_video(video_id)
        if video is None:
            raise HTTPException(status_code=404, detail="Video not found")
        db.update_video_status(video_id, video.status, blur_box=blur_box)
        updated = db.get_video(video_id)
        assert updated is not None
        return _serialize_video(updated, paths, segments=db.get_segments(video_id))  # type: ignore[return-value]

    @app.post("/api/videos/{video_id}/prepare")
    def prepare_video(video_id: int, background_tasks: BackgroundTasks) -> dict[str, str]:
        if db.get_video(video_id) is None:
            raise HTTPException(status_code=404, detail="Video not found")
        validate_provider_settings(db.get_settings())
        job_id = db.create_job(video_id, "prepare")
        background_tasks.add_task(orchestrator.prepare_video, video_id, job_id)
        return {"job_id": job_id}

    @app.post("/api/videos/{video_id}/render")
    def render_video(
        video_id: int,
        background_tasks: BackgroundTasks,
        payload: RenderRequest | None = Body(default=None),
    ) -> dict[str, str]:
        if db.get_video(video_id) is None:
            raise HTTPException(status_code=404, detail="Video not found")
        req = payload or RenderRequest()
        settings = db.get_settings()
        updates: dict[str, Any] = {}
        if req.tts_voice is not None:
            if settings.tts_provider == "elevenlabs":
                updates["elevenlabs_voice_id"] = req.tts_voice
            else:
                updates["tts_voice"] = req.tts_voice
        if req.ducking_db is not None:
            updates["ducking_db"] = req.ducking_db
        if req.output_resolution is not None:
            updates["output_resolution"] = req.output_resolution
        if updates:
            settings = settings.model_copy(update=updates)
        validate_provider_settings(settings)
        if updates:
            db.save_settings(settings)
        job_id = db.create_job(video_id, "render")
        background_tasks.add_task(
            orchestrator.render_video, video_id, job_id, req.allow_overflow
        )
        return {"job_id": job_id}

    @app.post("/api/videos/{video_id}/open-output-folder")
    def open_output_folder(video_id: int) -> dict[str, Any]:
        video = db.get_video(video_id)
        if video is None:
            raise HTTPException(status_code=404, detail="Video not found")
        if video.output_path and Path(video.output_path).exists():
            target = Path(video.output_path)
            subprocess.Popen(["open", "-R", str(target)])
        else:
            target = paths.outputs_dir
            subprocess.Popen(["open", str(target)])
        return {"opened": True, "path": str(target)}

    # --- Jobs ---

    @app.get("/api/jobs/{job_id}", response_model=JobState)
    def get_job(job_id: str) -> JobState:
        job = db.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found")
        return job

    # --- Settings & Douyin Connection Test ---

    @app.get("/api/settings", response_model=AppSettings)
    def get_settings() -> AppSettings:
        return db.get_settings()

    @app.put("/api/settings", response_model=AppSettings)
    def update_settings(payload: dict[str, Any]) -> AppSettings:
        merged = {**db.get_settings().model_dump(), **payload}
        try:
            updated = AppSettings.model_validate(merged)
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=exc.errors()) from exc
        validate_provider_settings(updated)
        db.save_settings(updated)
        return updated

    @app.post("/api/douyin/test-cookie")
    def test_douyin_cookie(
        payload: TestCookieRequest | None = Body(default=None),
    ) -> dict[str, bool]:
        settings = db.get_settings()
        if payload is not None:
            overrides = payload.model_dump(exclude_none=True)
            if overrides:
                settings = settings.model_copy(update=overrides)
        ok = get_douyin_provider(settings).test_connection()
        return {"ok": bool(ok)}

    # --- Static Media Mounts ---

    app.mount("/media/raw", StaticFiles(directory=paths.raw_dir), name="media_raw")
    app.mount("/media/work", StaticFiles(directory=paths.work_dir), name="media_work")
    app.mount(
        "/media/outputs", StaticFiles(directory=paths.outputs_dir), name="media_outputs"
    )

    # --- Optional SPA Frontend Serving ---

    dist_dir = (paths.root / "frontend" / "dist").resolve()
    if dist_dir.is_dir():
        assets_dir = dist_dir / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=assets_dir), name="spa_assets")

        @app.get("/{full_path:path}")
        def serve_spa(full_path: str):
            if full_path.startswith(("api/", "media/")) or full_path in ("api", "media"):
                raise HTTPException(status_code=404, detail="Not found")
            if full_path:
                candidate = (dist_dir / full_path).resolve()
                try:
                    candidate.relative_to(dist_dir)
                except ValueError:
                    raise HTTPException(status_code=404, detail="Not found")
                if candidate.is_file():
                    return FileResponse(candidate)
            index_file = dist_dir / "index.html"
            if index_file.is_file():
                return FileResponse(index_file)
            raise HTTPException(status_code=404, detail="Frontend build not found")

    return app


app = create_app()
