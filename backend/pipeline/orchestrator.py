from concurrent.futures import ThreadPoolExecutor
import hashlib
from pathlib import Path
import subprocess
import shutil

from PIL import Image

from backend.config import AppPaths, resolve_thai_font
from backend.db import Database
from backend.models import AppSettings, BlurBox, DouyinVideoMeta, Video
from backend.pipeline.audio import (
    mix_dubbed_audio,
    probe_audio_duration,
    separate_vocals_demucs,
)
from backend.pipeline.subtitles import (
    render_subtitle_png,
    render_subtitle_pngs_batch,
    write_srt,
)
from backend.pipeline.timing import (
    SegmentAudioPlacement,
    annotate_estimated_overflow,
    build_alignment_plan,
)
from backend.pipeline.video import (
    _probe_video_dimensions,
    compute_target_dimensions,
    extract_preview_frame,
    render_shorts_video,
    series_resolution,
)

_REAL_RENDER_SUBTITLE_PNG = render_subtitle_png
from backend.providers.ai import (
    get_asr_provider,
    get_translation_provider,
    get_tts_provider,
)
from backend.providers.douyin import get_douyin_provider


def _resolve_frame_dimensions(video: Video, raw_path: Path) -> tuple[int, int]:
    if video.preview_frame_path:
        preview = Path(video.preview_frame_path)
        if preview.is_file():
            try:
                with Image.open(preview) as img:
                    return img.width, img.height
            except OSError:
                pass
    try:
        return _probe_video_dimensions(raw_path)
    except (OSError, ValueError, subprocess.CalledProcessError):
        return 1080, 1920


class PipelineOrchestrator:
    def __init__(self, db: Database, paths: AppPaths) -> None:
        self.db = db
        self.paths = paths

    def _local_settings(self) -> AppSettings:
        return self.db.get_settings().model_copy(update={
            "asr_provider": "faster_whisper", "translation_provider": "local",
            "tts_provider": "local", "tts_voice": "Kanya",
        })

    def _check_disk(self, raw_path: Path, duration: float) -> None:
        # Reserve space for stereo PCM stems, intermediate audio and encoded output.
        required = (1 << 30) + max(raw_path.stat().st_size * 3, duration * 5_000_000)
        if shutil.disk_usage(self.paths.data_dir).free < required:
            raise OSError(f"Insufficient disk space, need {required / 2**30:.1f} GiB")

    def prepare_video(self, video_id: int, job_id: str, *, automatic: bool = False) -> None:
        progress = 0
        step = "Starting prepare job"
        video: Video | None = None
        try:
            self.paths.ensure_dirs()
            video = self.db.get_video(video_id)
            if video is None:
                raise ValueError(f"Video {video_id} not found")
            settings = self._local_settings()

            progress = 10
            step = "Downloading source video"
            self.db.update_video_status(video_id, "preparing")
            self.db.update_job(job_id, "running", progress, step)

            if video.raw_path and Path(video.raw_path).is_file():
                raw_path = Path(video.raw_path)
            else:
                douyin = get_douyin_provider(settings)
                meta = DouyinVideoMeta(
                    douyin_id=video.douyin_id,
                    title=video.title,
                    like_count=video.like_count,
                    duration_sec=video.duration_sec,
                    cover_url=video.cover_url,
                    video_url=video.video_url,
                )
                raw_dest = self.paths.raw_dir / f"{video.douyin_id}.mp4"
                result = douyin.download_video(meta, raw_dest)
                raw_path = result if isinstance(result, Path) else raw_dest

            if automatic:
                self._check_disk(raw_path, probe_audio_duration(raw_path))
            progress = 30
            step = "Extracting preview frame and separating vocals"
            self.db.update_job(job_id, "running", progress, step)

            work_dir = self.paths.work_dir / str(video_id)
            work_dir.mkdir(parents=True, exist_ok=True)
            preview_path = work_dir / "preview.jpg"
            extract_preview_frame(raw_path, preview_path)
            vocals_path, no_vocals_path = separate_vocals_demucs(raw_path, work_dir)

            progress = 55
            step = "Transcribing Chinese speech"
            self.db.update_job(job_id, "running", progress, step)

            if automatic:
                settings = settings.model_copy(update={"whisper_model": "large-v3-turbo"})
            asr = get_asr_provider(settings)
            segments = asr.transcribe(vocals_path)

            progress = 80
            step = "Translating to Thai and checking timing"
            self.db.update_job(job_id, "running", progress, step)

            translator = get_translation_provider(settings)
            translated = translator.translate_segments(segments)
            duration_sec = (
                video.duration_sec
                if video.duration_sec > 0
                else probe_audio_duration(no_vocals_path)
            )
            annotated = annotate_estimated_overflow(translated, duration_sec)
            self.db.replace_segments(video_id, annotated)
            self.db.update_video_status(
                video_id,
                "review_ready",
                raw_path=str(raw_path),
                no_vocals_path=str(no_vocals_path),
                preview_frame_path=str(preview_path),
                overflow_segment_ids=[],
            )

            self.db.update_job(job_id, "completed", 100, "Ready for review")
        except Exception as exc:
            self.db.update_job(job_id, "failed", progress, step, error=str(exc))
            if video is not None:
                self.db.update_video_status(video_id, "error")

    def render_video(
        self, video_id: int, job_id: str, allow_overflow: bool = False, *, automatic: bool = False
    ) -> None:
        progress = 0
        step = "Starting render job"
        video: Video | None = None
        try:
            self.paths.ensure_dirs()
            video = self.db.get_video(video_id)
            if video is None:
                raise ValueError(f"Video {video_id} not found")
            if not video.raw_path or not Path(video.raw_path).is_file():
                raise FileNotFoundError(f"Raw video missing for video {video_id}")
            if not video.no_vocals_path or not Path(video.no_vocals_path).is_file():
                raise FileNotFoundError(
                    f"Separated background audio missing for video {video_id}"
                )

            raw_path = Path(video.raw_path)
            no_vocals_path = Path(video.no_vocals_path)
            settings = self._local_settings()
            segments = self.db.get_segments(video_id)

            if automatic:
                duration_sec = probe_audio_duration(raw_path)
                self._check_disk(raw_path, duration_sec)
                if not segments:
                    raise ValueError("No translated speech")
                resolution = series_resolution(duration_sec)
            else:
                duration_sec = video.duration_sec or probe_audio_duration(no_vocals_path)
                resolution = settings.output_resolution

            progress = 10
            step = "Synthesizing Thai voiceover"
            self.db.update_video_status(video_id, "rendering")
            self.db.update_job(job_id, "running", progress, step)

            work_dir = self.paths.work_dir / str(video_id)
            tts_dir = work_dir / "tts"
            tts_dir.mkdir(parents=True, exist_ok=True)
            tts = get_tts_provider(settings)

            def _synth_one(seg):
                text = seg.th_text.strip()
                if not text:
                    return None, 0.0
                digest = hashlib.sha256(
                    f"{settings.tts_provider}|{settings.tts_voice}|{text}".encode("utf-8")
                ).hexdigest()[:16]
                out_path = tts_dir / f"seg_{seg.index:04d}_{digest}.mp3"
                if out_path.is_file() and out_path.stat().st_size > 0:
                    clip_path = out_path
                else:
                    result = tts.synthesize(text, out_path)
                    clip_path = result if isinstance(result, Path) else out_path
                return clip_path, probe_audio_duration(clip_path)

            if len(segments) <= 1:
                synth_results = [_synth_one(seg) for seg in segments]
            else:
                with ThreadPoolExecutor(max_workers=2) as pool:
                    synth_results = list(pool.map(_synth_one, segments))

            clip_paths: list[Path | None] = [c for c, _ in synth_results]
            actual_durations: list[float] = [d for _, d in synth_results]

            progress = 30
            step = "Checking speech timing alignment"
            self.db.update_job(job_id, "running", progress, step)

            placements = build_alignment_plan(segments, actual_durations, duration_sec)
            if automatic:
                translator = get_translation_provider(settings)
                for attempt in (1, 2):
                    if not any(p.overflow for p in placements):
                        break
                    for i, placement in enumerate(placements):
                        if placement.overflow:
                            text = translator.shorten(segments[i], attempt)
                            segments[i] = segments[i].model_copy(update={"th_text": text})
                            clip_paths[i], actual_durations[i] = _synth_one(segments[i])
                    placements = build_alignment_plan(segments, actual_durations, duration_sec)
                    self.db.replace_segments(video_id, segments)
            overflow_ids = [p.index for p in placements if p.overflow]
            if overflow_ids and (automatic or not allow_overflow):
                self.db.update_video_status(
                    video_id,
                    "overflow_blocked",
                    overflow_segment_ids=overflow_ids,
                )
                self.db.update_job(
                    job_id,
                    "blocked",
                    progress,
                    "Thai voiceover exceeds available timing slots",
                )
                return

            progress = 55
            step = "Mixing ducked background audio"
            self.db.update_job(job_id, "running", progress, step)

            tts_clips: list[tuple[Path, SegmentAudioPlacement]] = [
                (clip_path, placement)
                for clip_path, placement in zip(clip_paths, placements)
                if clip_path is not None
                and placement.target_end_sec > placement.target_start_sec
            ]
            mixed_audio_path = work_dir / "mixed_audio.m4a"
            mix_dubbed_audio(
                no_vocals_path,
                tts_clips,
                mixed_audio_path,
                duck_db=settings.ducking_db,
            )

            progress = 80
            step = "Rendering Thai subtitles and final video"
            self.db.update_job(job_id, "running", progress, step)

            src_w, src_h = _resolve_frame_dimensions(video, raw_path)
            frame_width, frame_height = compute_target_dimensions(
                src_w, src_h, resolution
            )
            sub_font_size = max(28, min(110, round(min(frame_width, frame_height) * 0.044)))
            font_path = resolve_thai_font()
            subs_dir = work_dir / "subtitles"
            subs_dir.mkdir(parents=True, exist_ok=True)
            render_items: list[tuple[str, Path]] = []
            subtitle_pngs: list[tuple[Path, float, float]] = []
            for seg, placement in zip(segments, placements):
                text = seg.th_text.strip()
                if not text:
                    continue
                png_path = subs_dir / f"sub_{seg.index:04d}.png"
                render_items.append((text, png_path))
                start_sec = placement.target_start_sec
                end_sec = max(seg.end_sec, placement.target_end_sec)
                subtitle_pngs.append((png_path, start_sec, end_sec))

            if render_items:
                if render_subtitle_png is _REAL_RENDER_SUBTITLE_PNG:
                    render_subtitle_pngs_batch(
                        render_items,
                        frame_width=frame_width,
                        font_path=font_path,
                        font_size=sub_font_size,
                    )
                else:
                    for text, png_path in render_items:
                        render_subtitle_png(
                            text,
                            png_path,
                            frame_width=frame_width,
                            font_path=font_path,
                            font_size=sub_font_size,
                        )

            output_mp4 = self.paths.outputs_dir / f"{video.douyin_id}_thai.mp4"
            output_srt = self.paths.outputs_dir / f"{video.douyin_id}_thai.srt"
            write_srt(segments, output_srt)
            render_shorts_video(
                raw_video=raw_path,
                mixed_audio=mixed_audio_path,
                segments=segments,
                subtitle_pngs=subtitle_pngs,
                blur_box=BlurBox(enabled=False) if automatic else video.blur_box,
                output_mp4=output_mp4,
                output_resolution=resolution,
            )

            if automatic and resolution == "portrait":
                if _probe_video_dimensions(output_mp4) != (1080, 1920):
                    raise ValueError("Unexpected portrait video dimensions")
                if probe_audio_duration(output_mp4) > 180:
                    raise ValueError("Rendered Short exceeds 180 seconds")

            self.db.update_video_status(
                video_id,
                "exported",
                output_path=str(output_mp4),
                overflow_segment_ids=[],
            )
            self.db.update_job(job_id, "completed", 100, "Export complete")
        except Exception as exc:
            self.db.update_job(job_id, "failed", progress, step, error=str(exc))
            if video is not None:
                self.db.update_video_status(video_id, "error")
