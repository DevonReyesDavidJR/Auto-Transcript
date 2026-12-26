import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
import os
import platform
import shutil
import subprocess
import threading
from typing import Any, Literal
from urllib.parse import quote
import uuid

from fastapi import BackgroundTasks, Body, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
import httpx
from pydantic import BaseModel, Field, ValidationError

from backend.api.find import find_routes, find_worker
from backend.api.films import film_routes
from backend.api.music import music_routes
from backend.api.series import routes, worker
from backend.auto_edit import auto_edit_worker
from backend.automation import Studio
from backend.config import (
    AppPaths,
    DEFAULT_MAX_DURATION_SEC,
    DEFAULT_MIN_LIKES,
    DEFAULT_SCAN_LIMIT,
    PROJECT_ROOT,
    export_dir,
)
from backend.components import ComponentManager
from backend.db import Database
from backend.finder import Finder
from backend.legacy import legacy_locations, remove_location
from backend.models import AppSettings, BlurBox, Channel, DouyinVideoMeta, JobState, ScreenNote, Segment, Video
from backend.pipeline.orchestrator import PipelineOrchestrator
from backend.pipeline.video import extract_preview_frame, extract_remote_preview_frame
from backend.providers.ai import ProviderConfigError, validate_provider_settings
from backend.providers.douyin import (
    CookieDouyinProvider,
    DouyinAuthError,
    DouyinFetchError,
    get_douyin_provider,
)
from backend.providers.douyin.base import DouyinVerificationRequired
from backend.providers.douyin.cookie_provider import MOBILE_USER_AGENT
from backend.updates import CACHE_SECONDS, Updater, current_version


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
    return f"{prefix}/{quote(rel.as_posix())}"


class ChannelCreate(BaseModel):
    name: str
    profile_url: str
    min_likes: int = DEFAULT_MIN_LIKES
    max_duration_sec: int = DEFAULT_MAX_DURATION_SEC


class ScanRequest(BaseModel):
    interactive: bool = False
    load_more: bool = False


class VideoFromUrlRequest(BaseModel):
    url: str


class SegmentsUpdateRequest(BaseModel):
    segments: list[Segment]


class SpeechSubtitlesRequest(BaseModel):
    enabled: bool


class DubRequest(BaseModel):
    enabled: bool
    voice: str = ""


class AspectRequest(BaseModel):
    aspect: Literal["", "9:16", "original"]


class NotesUpdateRequest(BaseModel):
    notes: list[ScreenNote]


class TitleUpdateRequest(BaseModel):
    th_title: str = Field(max_length=100)


class PrepareRequest(BaseModel):
    whisper_model: Literal[
        "paraformer-zh", "paraformer-funasr", "sensevoice-onnx", "base", "small", "medium", "large-v3", "large-v3-turbo"
    ] | None = None


class SubtitleLangRequest(BaseModel):
    lang: Literal["th", "en", "vi"]


class RetranslateRequest(BaseModel):
    translation_provider: Literal["local", "ollama", "gemini", "openai", "google_free"]


class RenderRequest(BaseModel):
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
    active_job: JobState | None = None


def _serialize_video(
    video: Video,
    paths: AppPaths,
    segments: list[Segment] | None = None,
    active_job: JobState | None = None,
) -> VideoResponse | VideoDetailResponse:
    media = {
        "raw_media_url": _to_media_url(video.raw_path, paths.raw_dir, "/media/raw"),
        "preview_frame_url": _to_media_url(
            video.preview_frame_path, paths.work_dir, "/media/work"
        ),
        "output_media_url": _to_media_url(video.output_path, paths.outputs_dir, "/media/outputs")
        or (f"/media/output/{video.id}" if video.output_path else None),  # in a folder chosen in Settings
    }
    base = {**video.model_dump(), **media}
    if segments is None:
        return VideoResponse(**base)
    return VideoDetailResponse(**base, segments=segments, active_job=active_job)


def _scan_channel_sync(
    db: Database, channel: Channel, load_more: bool = False, interactive: bool = False
) -> dict[str, Any]:
    provider = get_douyin_provider(db.get_settings())
    if interactive:
        if not isinstance(provider, CookieDouyinProvider):
            raise HTTPException(status_code=400, detail="Quét trong trình duyệt chỉ dùng cho nguồn Cookie Douyin.")
        provider.interactive = True
    page = provider.fetch_channel_videos(
        channel.profile_url,
        min_likes=channel.min_likes,
        max_duration_sec=channel.max_duration_sec,
        limit=DEFAULT_SCAN_LIMIT,
        cursor=channel.next_cursor if load_more else None,
    )
    video_ids = [db.upsert_video(meta, channel_id=channel.id) for meta in page.videos]
    video_ids = [i for i in video_ids if db.get_video(i)]  # Deleted videos stay hidden.
    next_cursor = page.next_cursor if page.has_more else None
    db.record_channel_scan(channel.id, next_cursor, _utc_now())
    return {
        "channel_id": channel.id,
        "found": len(video_ids),
        "has_more": bool(next_cursor),
        "next_cursor": next_cursor,
        "notice": page.notice,
        "video_ids": video_ids,
    }


def _show_folder(target: Path, select: bool = False) -> None:
    """Open a folder in Explorer/Finder; with select, its parent with the file selected."""
    system = platform.system()
    if system == "Darwin":
        subprocess.Popen(["open", "-R", str(target)] if select else ["open", str(target)])
    elif system == "Windows":
        if select:
            subprocess.Popen(["explorer", "/select,", str(target)])
        else:
            os.startfile(str(target))  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["xdg-open", str(target.parent if select else target)])


def create_app(root_dir: Path | None = None, data_root: Path | None = None) -> FastAPI:
    if data_root is None and os.environ.get("DOUYIN_THAI_DATA_ROOT"):
        data_root = Path(os.environ["DOUYIN_THAI_DATA_ROOT"])
    paths = AppPaths(root_dir or PROJECT_ROOT, data_root=data_root)
    paths.ensure_dirs()
    db = Database(paths.db_path)
    db.init_db()
    orchestrator = PipelineOrchestrator(db=db, paths=paths)

    studio = Studio(db, paths, orchestrator)
    films = Studio(db, paths, orchestrator, lang="en")  # Phim bộ: the English series line
    finder = Finder(studio)
    from backend.music_service import MusicService

    music = MusicService(db, paths, studio, orchestrator.export_queue)  # its heavy step is encoding
    from backend.film_service import FilmService

    film_search = FilmService(db, studio)  # Phim lẻ
    install_root = os.environ.get("DOUYIN_THAI_ROOT")
    app_bundle = os.environ.get("DOUYIN_THAI_APP_BUNDLE")

    def _work_in_progress() -> bool:
        # A Series episode downloads its source before any job row exists, and sits between its
        # prepare and render jobs; a Find scan has no job row at all.
        if db.has_active_jobs() or finder._lock.locked():
            return True
        music_now = music.status()
        if music_now.scanning or music_now.downloading or film_search._run_lock.locked():
            return True
        with studio.store.lock("worker") as idle:  # shared by Series and Phim bộ
            return not idle

    component_manager = ComponentManager()

    updater = Updater(
        paths.root,
        Path(install_root) if install_root else None,
        platform.system(),
        has_jobs=_work_in_progress,
        app_bundle=Path(app_bundle) if app_bundle else None,
    )

    def _check_and_prefetch(refresh: bool) -> dict[str, Any]:
        """A newer version is downloaded straight away, so "Khởi động lại" only has to install it."""
        status = updater.status(refresh=refresh)
        if status["newer"] and status["can_install"]:
            updater.prefetch()
            status = updater.status()
        return status

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        from backend.priority import lower_priority

        lower_priority()  # every core stays in use; the rest of the computer comes first
        db.recover_stale_jobs()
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

        async def _update_check_loop() -> None:
            # A dev checkout never updates, so it never needs to ask GitHub.
            if current_version(paths.root) == "dev":
                return
            while not stop_event.is_set():
                await asyncio.to_thread(_check_and_prefetch, True)
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=CACHE_SECONDS)
                except asyncio.TimeoutError:
                    pass

        task = asyncio.create_task(_auto_scan_loop())
        jobs = [asyncio.create_task(worker(studio, scan)) for scan in (True, False)]
        jobs.append(asyncio.create_task(worker(films, False)))  # no 6-hourly scan: Phim bộ starts from a link
        jobs.append(asyncio.create_task(find_worker(finder)))
        jobs.append(asyncio.create_task(auto_edit_worker(db, orchestrator, studio)))
        jobs.append(asyncio.create_task(_update_check_loop()))
        try:
            yield
        finally:
            stop_event.set()
            for job in jobs:
                job.cancel()
            await asyncio.gather(*jobs, return_exceptions=True)
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    app = FastAPI(title="Douyin-to-Thai Shorts Studio", lifespan=lifespan)
    app.include_router(routes(studio))
    app.include_router(routes(films, prefix="/api/films/series"))
    app.include_router(find_routes(finder))
    app.include_router(music_routes(music, open_folder=_show_folder))
    app.include_router(film_routes(film_search))
    app.state.studio = studio
    app.state.paths = paths
    app.state.db = db
    app.state.orchestrator = orchestrator
    app.state.updater = updater
    app.state.finder = finder

    # A web page can point its own domain at 127.0.0.1 (DNS rebinding) and then read this server as itself:
    # the keys and the Douyin cookie in /api/settings. It still sends its own name as Host, so only ours
    # pass. "testserver" is the name FastAPI's TestClient uses.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(DouyinVerificationRequired)
    async def _douyin_verification_handler(_request: Request, _exc: DouyinVerificationRequired):
        return JSONResponse(status_code=403, content={
            "detail": "Douyin yêu cầu xác minh. Chọn “Quét trong trình duyệt”, rồi hoàn tất CAPTCHA trong cửa sổ Douyin."
        })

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
        return _scan_channel_sync(db, channel, load_more=use_load_more, interactive=bool(payload and payload.interactive))

    # --- Videos ---

    @app.post("/api/videos/from-url", response_model=VideoDetailResponse)
    def add_video_from_url(payload: VideoFromUrlRequest) -> VideoDetailResponse:
        provider = get_douyin_provider(db.get_settings())
        meta = provider.fetch_single_video(payload.url.strip())
        video_id = db.upsert_video(meta, channel_id=None)
        db.restore_video(meta.douyin_id)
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
        return _serialize_video(
            video,
            paths,
            segments=db.get_segments(video_id),
            active_job=db.get_latest_active_job(video_id),
        )  # type: ignore[return-value]

    @app.delete("/api/videos/{video_id}")
    def delete_video(video_id: int) -> dict[str, Any]:
        """Remove the video, its subtitles and its source file. Exported files are kept."""
        video = db.get_video(video_id)
        if video is None:
            raise HTTPException(status_code=404, detail="Video not found")
        if video.status in ("preparing", "rendering") or db.get_latest_active_job(video_id):
            raise HTTPException(
                status_code=409, detail="Video đang được xử lý, vui lòng chờ hoàn tất."
            )
        if video.raw_path and Path(video.raw_path).resolve().is_relative_to(paths.raw_dir.resolve()):
            try:
                Path(video.raw_path).unlink(missing_ok=True)
            except PermissionError as exc:  # Windows locks a file that is still playing.
                raise HTTPException(
                    status_code=409, detail="File video đang được mở. Hãy đóng trình phát rồi xóa lại."
                ) from exc
        db.delete_video(video_id)
        shutil.rmtree(paths.work_dir / str(video_id), ignore_errors=True)
        return {"deleted": True, "id": video_id}

    @app.put("/api/videos/{video_id}/segments")
    def update_segments(
        video_id: int,
        payload: SegmentsUpdateRequest | list[Segment],
    ) -> dict[str, Any]:
        video = db.get_video(video_id)
        if video is None:
            raise HTTPException(status_code=404, detail="Video not found")
        raw_segments = payload.segments if isinstance(payload, SegmentsUpdateRequest) else payload
        cleaned = [
            s.model_copy(update={"estimated_overflow": False, "max_recommended_chars": 0})
            for s in raw_segments
        ]
        db.replace_segments(video_id, cleaned)
        return {"video_id": video_id, "segments": [s.model_dump() for s in cleaned]}

    @app.put("/api/videos/{video_id}/blur-box", response_model=VideoDetailResponse)
    def update_blur_box(video_id: int, blur_box: BlurBox) -> VideoDetailResponse:
        video = db.get_video(video_id)
        if video is None:
            raise HTTPException(status_code=404, detail="Video not found")
        db.update_video_status(video_id, video.status, blur_box=blur_box)
        updated = db.get_video(video_id)
        assert updated is not None
        return _serialize_video(updated, paths, segments=db.get_segments(video_id))  # type: ignore[return-value]

    @app.put("/api/videos/{video_id}/speech-subtitles", response_model=VideoDetailResponse)
    def update_speech_subtitles(video_id: int, payload: SpeechSubtitlesRequest) -> VideoDetailResponse:
        video = db.get_video(video_id)
        if video is None:
            raise HTTPException(status_code=404, detail="Video not found")
        db.update_video_status(video_id, video.status, speech_subtitles=payload.enabled)
        updated = db.get_video(video_id)
        assert updated is not None
        return _serialize_video(updated, paths, segments=db.get_segments(video_id))  # type: ignore[return-value]

    @app.get("/api/dub/voices")
    def dub_voices() -> dict[str, list[dict[str, str]]]:
        from backend.pipeline.dub import VOICES

        return {lang: [{"id": v, "name": name} for v, name in voices] for lang, voices in VOICES.items()}

    @app.put("/api/videos/{video_id}/dub", response_model=VideoDetailResponse)
    def update_dub(video_id: int, payload: DubRequest) -> VideoDetailResponse:
        video = db.get_video(video_id)
        if video is None:
            raise HTTPException(status_code=404, detail="Video not found")
        db.update_video_status(video_id, video.status, dub=payload.enabled, dub_voice=payload.voice.strip())
        updated = db.get_video(video_id)
        assert updated is not None
        return _serialize_video(updated, paths, segments=db.get_segments(video_id))  # type: ignore[return-value]

    @app.put("/api/videos/{video_id}/aspect", response_model=VideoDetailResponse)
    def update_aspect(video_id: int, payload: AspectRequest) -> VideoDetailResponse:
        video = db.get_video(video_id)
        if video is None:
            raise HTTPException(status_code=404, detail="Video not found")
        db.update_video_status(video_id, video.status, aspect=payload.aspect)
        updated = db.get_video(video_id)
        assert updated is not None
        return _serialize_video(updated, paths, segments=db.get_segments(video_id))  # type: ignore[return-value]

    @app.post("/api/videos/{video_id}/download-preview", response_model=VideoDetailResponse)
    def download_preview(video_id: int, at_sec: float = 5.0) -> VideoDetailResponse:
        video = db.get_video(video_id)
        if video is None:
            raise HTTPException(status_code=404, detail="Video not found")

        seek_sec = max(0.0, at_sec)
        preview_path = paths.work_dir / str(video_id) / "preview.jpg"

        # Fast path 1: raw video already on disk -> local frame grab (~0.1s)
        if video.raw_path and Path(video.raw_path).is_file():
            raw_path = Path(video.raw_path)
            if not preview_path.is_file():
                try:
                    extract_preview_frame(raw_path, preview_path, at_sec=seek_sec)
                except Exception:
                    pass
            fields: dict[str, Any] = {"raw_path": str(raw_path)}
            if preview_path.is_file():
                fields["preview_frame_path"] = str(preview_path)
            db.update_video_status(video_id, video.status, **fields)
            updated = db.get_video(video_id)
            assert updated is not None
            return _serialize_video(updated, paths, segments=db.get_segments(video_id))  # type: ignore[return-value]

        # Fast path 2: grab 1 real frame over HTTP Range (~1s) without downloading the full 100MB MP4
        if video.video_url:
            try:
                extract_remote_preview_frame(
                    video.video_url,
                    preview_path,
                    at_sec=seek_sec,
                    user_agent=MOBILE_USER_AGENT,
                )
                if preview_path.is_file() and preview_path.stat().st_size > 0:
                    db.update_video_status(
                        video_id,
                        video.status,
                        preview_frame_path=str(preview_path),
                    )
                    updated = db.get_video(video_id)
                    assert updated is not None
                    return _serialize_video(updated, paths, segments=db.get_segments(video_id))  # type: ignore[return-value]
            except Exception:
                pass

        # Fallback: download full MP4 if remote frame grab failed or URL is missing
        meta = DouyinVideoMeta(
            douyin_id=video.douyin_id,
            title=video.title,
            like_count=video.like_count,
            duration_sec=video.duration_sec,
            cover_url=video.cover_url,
            video_url=video.video_url,
        )
        dest = paths.raw_dir / f"{video.douyin_id}.mp4"
        downloaded = get_douyin_provider(db.get_settings()).download_video(meta, dest)
        raw_path = downloaded if isinstance(downloaded, Path) else dest

        if not preview_path.is_file():
            try:
                extract_preview_frame(raw_path, preview_path, at_sec=seek_sec)
            except Exception:
                pass  # The video itself still loads without a poster frame.

        fields = {"raw_path": str(raw_path)}
        if preview_path.is_file():
            fields["preview_frame_path"] = str(preview_path)
        db.update_video_status(video_id, video.status, **fields)
        updated = db.get_video(video_id)
        assert updated is not None
        return _serialize_video(updated, paths, segments=db.get_segments(video_id))  # type: ignore[return-value]

    @app.get("/api/videos/{video_id}/stream")
    def stream_video(video_id: int, request: Request) -> StreamingResponse:
        """Play a Douyin video that is not downloaded yet. Links expire, so refresh once on failure."""
        video = db.get_video(video_id)
        if video is None:
            raise HTTPException(status_code=404, detail="Video not found")
        headers = {"User-Agent": MOBILE_USER_AGENT, "Range": request.headers.get("range", "bytes=0-")}
        client = httpx.Client(timeout=20, follow_redirects=True)
        try:
            upstream = None
            for refresh in (False, True):
                url = video.video_url
                if refresh or not url:
                    meta = get_douyin_provider(db.get_settings()).fetch_single_video(video.douyin_id)
                    db.upsert_video(meta)
                    url = meta.video_url
                if not url:
                    continue
                try:
                    upstream = client.send(client.build_request("GET", url, headers=headers), stream=True)
                except httpx.HTTPError:
                    continue
                if upstream.status_code < 400 and "video" in upstream.headers.get("content-type", ""):
                    break
                upstream.close()
                upstream = None
            if upstream is None:
                raise HTTPException(status_code=502, detail="Douyin không cho phát video này.")
        except BaseException:
            client.close()
            raise

        def body():
            try:
                yield from upstream.iter_raw()
            finally:
                upstream.close()
                client.close()

        kept = ("content-type", "content-length", "content-range", "accept-ranges")
        return StreamingResponse(
            body(), status_code=upstream.status_code,
            headers={k: upstream.headers[k] for k in kept if k in upstream.headers},
        )

    @app.get("/api/videos/{video_id}/frame")
    def video_frame(video_id: int):
        """A real frame 2 seconds in. Douyin covers, and openings that repeat them, can be portrait on a landscape video."""
        video = db.get_video(video_id)
        if video is None:
            raise HTTPException(status_code=404, detail="Video not found")
        frame = paths.work_dir / str(video_id) / "frame.jpg"
        if not frame.is_file():
            partial = frame.with_name(f"frame-{uuid.uuid4().hex}.jpg")
            try:
                if video.raw_path and Path(video.raw_path).is_file():
                    extract_preview_frame(Path(video.raw_path), partial, at_sec=2.0)
                else:
                    extract_remote_preview_frame(video.video_url, partial, at_sec=2.0, user_agent=MOBILE_USER_AGENT)
                partial.replace(frame)
            except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError):
                partial.unlink(missing_ok=True)
                if video.cover_url:
                    return RedirectResponse(video.cover_url)
                raise HTTPException(status_code=404, detail="Không lấy được khung hình.")
        return FileResponse(frame)

    @app.put("/api/videos/{video_id}/notes", response_model=list[ScreenNote])
    def update_notes(video_id: int, payload: NotesUpdateRequest) -> list[ScreenNote]:
        video = db.get_video(video_id)
        if video is None:
            raise HTTPException(status_code=404, detail="Video not found")
        db.update_video_status(video_id, video.status, notes=payload.notes)
        return payload.notes

    # A job's video turns "preparing" only once it runs; until then its queued job says it is taken.
    # One lock makes the check and the new job one step, so two quick clicks cannot both get through.
    job_lock = threading.Lock()

    def _refuse_if_busy(video) -> None:
        if video.status in ("preparing", "rendering") or db.get_latest_active_job(video.id):
            raise HTTPException(
                status_code=409, detail="Video đang được xử lý, vui lòng chờ hoàn tất."
            )

    @app.post("/api/videos/{video_id}/screen-scan")
    def scan_video_screen(video_id: int, background_tasks: BackgroundTasks) -> dict[str, str]:
        video = db.get_video(video_id)
        if video is None:
            raise HTTPException(status_code=404, detail="Video not found")
        with job_lock:
            _refuse_if_busy(video)
            if not video.raw_path or not Path(video.raw_path).is_file():
                raise HTTPException(status_code=400, detail="Hãy tải video trước khi quét chữ trên hình.")
            job_id = db.create_job(video_id, "screen")
        background_tasks.add_task(orchestrator.scan_video_screen, video_id, job_id)
        return {"job_id": job_id}

    @app.put("/api/videos/{video_id}/title")
    def update_title(video_id: int, payload: TitleUpdateRequest) -> dict[str, str]:
        if db.get_video(video_id) is None:
            raise HTTPException(status_code=404, detail="Video not found")
        title = payload.th_title.strip()
        db.set_thai_title(video_id, title)
        return {"th_title": title}

    @app.post("/api/videos/{video_id}/prepare")
    def prepare_video(
        video_id: int,
        background_tasks: BackgroundTasks,
        payload: PrepareRequest | None = Body(default=None),
    ) -> dict[str, str]:
        video = db.get_video(video_id)
        if video is None:
            raise HTTPException(status_code=404, detail="Video not found")
        with job_lock:
            _refuse_if_busy(video)
            settings = db.get_settings()
            validate_provider_settings(settings)
            if payload and payload.whisper_model:
                db.save_settings(settings.model_copy(update={"whisper_model": payload.whisper_model}))
            job_id = db.create_job(video_id, "prepare")
        background_tasks.add_task(orchestrator.prepare_video, video_id, job_id)
        return {"job_id": job_id}

    @app.post("/api/videos/{video_id}/retranslate")
    def retranslate_video(
        video_id: int, payload: RetranslateRequest, background_tasks: BackgroundTasks
    ) -> dict[str, str]:
        video = db.get_video(video_id)
        if video is None:
            raise HTTPException(status_code=404, detail="Video not found")
        with job_lock:
            _refuse_if_busy(video)
            if not db.get_segments(video_id):
                raise HTTPException(status_code=400, detail="Video chưa có lời thoại để dịch.")
            settings = db.get_settings().model_copy(update=payload.model_dump())
            validate_provider_settings(settings)
            db.save_settings(settings)
            job_id = db.create_job(video_id, "translate")
        background_tasks.add_task(orchestrator.retranslate_video, video_id, job_id)
        return {"job_id": job_id}

    @app.put("/api/videos/{video_id}/subtitle-lang")
    def set_subtitle_lang(
        video_id: int, payload: SubtitleLangRequest, background_tasks: BackgroundTasks
    ) -> dict[str, str | None]:
        """Switch the subtitle language; lines already there are translated anew, notes on screen too."""
        video = db.get_video(video_id)
        if video is None:
            raise HTTPException(status_code=404, detail="Video not found")
        if payload.lang == video.subtitle_lang:
            return {"job_id": None}
        with job_lock:
            _refuse_if_busy(video)
            if db.in_series(video.douyin_id):
                raise HTTPException(409, "Tập phim bộ giữ ngôn ngữ của bộ phim.")
            job_id = None
            if db.get_segments(video_id):
                validate_provider_settings(db.get_settings())
                job_id = db.create_job(video_id, "translate")
            db.set_subtitle_lang(video_id, payload.lang)
        if job_id:
            background_tasks.add_task(orchestrator.retranslate_video, video_id, job_id, notes=True)
        return {"job_id": job_id}

    @app.post("/api/videos/{video_id}/render")
    def render_video(
        video_id: int,
        background_tasks: BackgroundTasks,
        payload: RenderRequest | None = Body(default=None),
    ) -> dict[str, str]:
        video = db.get_video(video_id)
        if video is None:
            raise HTTPException(status_code=404, detail="Video not found")
        with job_lock:
            _refuse_if_busy(video)
            if not video.raw_path or not Path(video.raw_path).is_file():
                # Checked here so the video is not marked as failed for a step that never ran.
                raise HTTPException(status_code=400, detail="Video chưa được chuẩn bị (chưa tải nguồn). Hãy bấm Chuẩn bị trước.")
            req = payload or RenderRequest()
            settings = db.get_settings()
            if req.output_resolution is not None:
                settings = settings.model_copy(update={"output_resolution": req.output_resolution})
            validate_provider_settings(settings)
            if req.output_resolution is not None:
                db.save_settings(settings)
            job_id = db.create_job(video_id, "render")
        background_tasks.add_task(orchestrator.render_video, video_id, job_id)
        return {"job_id": job_id}

    @app.post("/api/videos/{video_id}/open-output-folder")
    def open_output_folder(video_id: int) -> dict[str, Any]:
        video = db.get_video(video_id)
        if video is None:
            raise HTTPException(status_code=404, detail="Video not found")
        has_file = bool(video.output_path and Path(video.output_path).exists())
        target = Path(video.output_path) if has_file else export_dir(paths, db.get_settings())
        _show_folder(target, select=has_file)
        return {"opened": True, "path": str(target)}

    @app.post("/api/videos/{video_id}/srt")
    def save_srt(video_id: int) -> dict[str, Any]:
        """Write the subtitles as an .SRT file and show it in Explorer/Finder."""
        if db.get_video(video_id) is None:
            raise HTTPException(status_code=404, detail="Video not found")
        try:
            target = orchestrator.save_srt(video_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        try:
            _show_folder(target, select=True)
        except Exception:
            pass  # the file is written: not being able to show it is no failure
        return {"path": str(target)}

    # --- Jobs ---

    @app.get("/api/jobs/{job_id}", response_model=JobState)
    def get_job(job_id: str) -> JobState:
        job = db.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found")
        return job

    # --- Settings & Douyin Connection Test ---

    @app.get("/api/update")
    def update_status(refresh: int = 0) -> dict[str, Any]:
        return _check_and_prefetch(bool(refresh))

    @app.post("/api/update")
    def update_start() -> dict[str, Any]:
        if not updater.status()["can_install"]:
            raise HTTPException(
                status_code=409,
                detail="Bản này không tự cập nhật được: hãy cài bản mới từ trang phát hành trên GitHub.",
            )
        updater.start()
        return updater.status()

    @app.get("/api/components")
    def list_components() -> list[dict[str, Any]]:
        """Models and tools on this machine: which the current settings need, which are missing."""
        return component_manager.status(db.get_settings())

    class ComponentDownload(BaseModel):
        keys: list[str] | None = None  # None: every required component that is missing

    @app.post("/api/components/download")
    def download_components(payload: ComponentDownload = Body(default_factory=ComponentDownload)) -> dict[str, Any]:
        queued = component_manager.download(db.get_settings(), payload.keys)
        return {"queued": queued, "components": component_manager.status(db.get_settings())}

    def _legacy_args() -> tuple[dict[str, str], Path, Path]:
        root = os.environ.get("DOUYIN_THAI_ROOT")
        if not root:
            raise HTTPException(status_code=404, detail="Chỉ có trong bản cài đặt của app.")
        return dict(os.environ), Path.home(), Path(root)

    @app.get("/api/legacy-locations")
    def list_legacy_locations() -> list[dict[str, Any]]:
        if not os.environ.get("DOUYIN_THAI_ROOT"):
            return []
        return legacy_locations(*_legacy_args())

    @app.delete("/api/legacy-locations/{key}", status_code=204)
    def delete_legacy_location(key: str) -> None:
        try:
            remove_location(key, *_legacy_args())
        except KeyError:
            raise HTTPException(status_code=404, detail="Không có thư mục này.") from None

    @app.get("/api/settings", response_model=AppSettings)
    def get_settings() -> AppSettings:
        return db.get_settings()

    @app.get("/api/vision-judge/check")
    def check_vision_judge(model: str = "", base_url: str = "") -> dict[str, Any]:
        """Whether Ollama answers and has the vision model; the form's unsaved values win over saved ones."""
        from backend.pipeline.vision_judge import VisionJudge

        settings = db.get_settings()
        model = model.strip() or settings.vision_model
        judge = VisionJudge(base_url.strip() or settings.ollama_base_url, model)
        ok = judge.available()
        return {"ok": ok, "message": f"Ollama đã sẵn sàng với {model}" if ok else judge.message,
                "pull_command": f"ollama pull {model}"}

    @app.get("/api/output-folder")
    def output_folder() -> dict[str, Any]:
        settings = db.get_settings()
        return {
            "path": str(export_dir(paths, settings)),
            "default": str(paths.outputs_dir),
            "custom": bool(settings.output_dir.strip()),
        }

    @app.get("/media/output/{video_id}")
    def output_media(video_id: int) -> FileResponse:
        video = db.get_video(video_id)
        if video is None or not video.output_path or not Path(video.output_path).is_file():
            raise HTTPException(status_code=404, detail="Chưa có video xuất.")
        return FileResponse(video.output_path, media_type="video/mp4")

    @app.put("/api/settings", response_model=AppSettings)
    def update_settings(payload: dict[str, Any]) -> AppSettings:
        merged = {**db.get_settings().model_dump(), **payload}
        try:
            updated = AppSettings.model_validate(merged)
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=exc.errors()) from exc
        validate_provider_settings(updated)
        if updated.output_dir.strip():
            folder = Path(updated.output_dir.strip())
            if not folder.is_absolute():
                raise HTTPException(422, "Thư mục lưu video phải là đường dẫn đầy đủ, ví dụ D:\\Video Thai.")
            try:
                folder.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise HTTPException(422, f"Không tạo được thư mục {folder}: {exc}") from exc
            updated = updated.model_copy(update={"output_dir": str(folder)})
        if updated.dtk_url:
            from backend.providers.douyin.dtk import Dtk

            try:
                with Dtk(updated.dtk_url, updated.dtk_key, paths.data_dir / "dtk"):
                    pass
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
        db.save_settings(updated)
        return db.get_settings()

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
                return FileResponse(index_file, headers={"Cache-Control": "no-store"})
            raise HTTPException(status_code=404, detail="Frontend build not found")

    return app


app = create_app()
