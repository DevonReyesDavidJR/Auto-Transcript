from contextlib import ExitStack
import logging
from pathlib import Path
import re
import subprocess
import shutil
import time

from PIL import Image

from backend.config import NOTE_FONT, SUBTITLE_FONT, AppPaths, export_dir
from backend.db import Database
from backend.models import AppSettings, CaptionBox, DouyinVideoMeta, ScreenNote, Segment, Video
from backend.pipeline.screen_text import (
    NOTE_ZONE,
    caption_color,
    compose_blur_masks,
    compose_note_strips,
    read_screen,
    scan_screen,
)
from backend.pipeline.subtitles import (
    render_subtitle_png,
    SubtitlePainter,
    glass_card,
)
from backend.pipeline.vision_judge import VisionJudge
from backend.pipeline.srt import to_srt
from backend.pipeline.thermal import wait_until_cool
from backend.pipeline.work_queue import WorkQueue
from backend.pipeline.dub import build_dub_track, voice_for
from backend.pipeline.video import (
    _probe_video_dimensions,
    compute_target_dimensions,
    extract_preview_frame,
    is_disk_full,
    probe_media_duration,
    render_shorts_video,
    text_bands,
)

_REAL_RENDER_SUBTITLE_PNG = render_subtitle_png
# What is left of a line once fillers ("嗯", "啦啦") and non-Chinese noise ("the。") are gone; empty means no speech.
_HAN = re.compile(r"[\u4E00-\u9FFF]")
_FILLER = re.compile(r"[^一-鿿]|[嗯啊哦呃啦哈呀嘿哎唉噢呐]")
from backend.providers.ai import (
    get_asr_provider,
    get_translation_provider,
)
from backend.providers.douyin import get_douyin_provider


# export file names: <douyin id>_thai.mp4, <douyin id>_en.mp4, <douyin id>_vi.mp4
LANG_SUFFIX = {"th": "thai", "en": "en", "vi": "vi"}
_LANG_NAME = {"th": "Thái", "en": "Anh", "vi": "Việt"}


def _lang_name(video: Video | None) -> str:
    return _LANG_NAME[video.subtitle_lang if video is not None else "th"]


def _clean_thai_subtitle(text: str) -> str:
    cleaned = " ".join(text.split())
    if cleaned.endswith(".") and not cleaned.endswith("...") and not re.search(r"\d\.$", cleaned):
        cleaned = cleaned[:-1].rstrip()
    return cleaned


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


def _clock_text(seconds: float) -> str:
    seconds = int(round(seconds))
    return f"{seconds // 60}:{seconds % 60:02d}"


class Stopwatch:
    """How long each stage of a job took, so a slow video shows where its time went."""

    def __init__(self, clock=time.monotonic) -> None:
        self._clock = clock
        self._start = self._mark = clock()
        self._laps: list[tuple[str, float]] = []

    def lap(self, name: str, skip_under: float = 0) -> None:
        now = self._clock()
        if now - self._mark >= skip_under:
            self._laps.append((name, now - self._mark))
        self._mark = now

    def summary(self) -> str:
        parts = ", ".join(f"{name} {_clock_text(sec)}" for name, sec in self._laps)
        return f"Mất {_clock_text(self._mark - self._start)}" + (f" ({parts})" if parts else "")


def _job_error(exc: Exception) -> str:
    if is_disk_full(exc):
        return "Ổ đĩa đã đầy. Hãy giải phóng dung lượng rồi chạy lại."
    if isinstance(exc, subprocess.CalledProcessError):
        # The command line can run to thousands of characters, the cause is at the end of stderr.
        detail = "\n".join(str(exc.stderr or "").strip().splitlines()[-5:])
        return f"{Path(str(exc.cmd[0])).name} lỗi (mã {exc.returncode}): {detail}"
    return str(exc)


_STEM_BYTES = 200


class PipelineOrchestrator:
    def __init__(self, db: Database, paths: AppPaths) -> None:
        self.db = db
        self.paths = paths
        # Two lanes: one video is prepared (speech recognition, screen scan, translation: mostly the CPU)
        # while another is exported (the encoder chip, or the CPU when there is none). Each lane takes one
        # video at a time, so neither the CPU nor the graphics card is ever split ten ways.
        self.queue = WorkQueue()
        self.export_queue = WorkQueue()

    def _wait_turn(self, stack: ExitStack, job_id: str, progress: int, lane: WorkQueue | None = None) -> None:
        """Holds the job until its lane is free (see WorkQueue), then until the graphics card is cool."""
        stack.enter_context((lane or self.queue).turn(job_id, on_wait=lambda ahead: self.db.update_job(
            job_id, "running", progress, f"Đang chờ {ahead} video khác xong")))
        wait_until_cool(lambda celsius: self.db.update_job(
            job_id, "running", progress, f"Card đồ hoạ đang {celsius}°C, chờ nguội bớt"))

    def _check_disk(self, raw_path: Path, duration: float, bytes_per_sec: int = 5_000_000) -> None:
        # Reserve space for stereo PCM stems, intermediate audio and encoded output.
        required = (1 << 30) + max(raw_path.stat().st_size * 3, duration * bytes_per_sec)
        free = shutil.disk_usage(self.paths.data_dir).free
        if free < required:
            raise OSError(
                f"Không đủ dung lượng ổ đĩa: cần khoảng {required / 1e9:.1f} GB, còn trống {free / 1e9:.1f} GB."
            )

    def _ensure_thai_title(self, video: Video, settings: AppSettings) -> None:
        if video.th_title:
            return
        source = video.title.split("#")[0].strip() or video.title.replace("#", " ").strip()
        if not source:
            return
        try:
            line = Segment(index=0, start_sec=0, end_sec=0, zh_text=source)
            title = self._translator(settings, video.subtitle_lang).translate_segments([line])[0].th_text
        except Exception:
            # A missing title must not lose a finished translation or export.
            logging.getLogger(__name__).warning("No Thai title for video %s", video.id, exc_info=True)
            return
        title = " ".join(title.split())
        if len(title) > 100:  # YouTube's limit
            title = title[:101].rsplit(" ", 1)[0][:100]
        self.db.set_thai_title(video.id, title)

    def _export_folder(self, video, settings: AppSettings) -> Path:
        """Thai exports at the top of the export folder; English films (Phim lẻ) in its Phim folder."""
        folder = export_dir(self.paths, settings)
        return folder / "Phim" if video.subtitle_lang == "en" else folder

    def _output_stem(self, video_id: int) -> str:
        """Name exports after the Thai title, which YouTube prefills from the file name."""
        video = self.db.get_video(video_id)
        stem = re.sub(r'[/\\:*?"<>|\s\x00-\x1f]+', " ", video.th_title).strip(" .")
        if len(stem.encode()) > _STEM_BYTES:
            # Most disks take 255 bytes a name and Thai takes 3 a letter: 100 letters do not fit.
            # Cut at a space, leaving room for " <douyin id>" and ".mp4"/".srt".
            cut = stem.encode()[:_STEM_BYTES + 1].decode("utf-8", "ignore")
            stem = (cut.rsplit(" ", 1)[0] if " " in cut else cut[:-1]).strip(" .")
        if not stem:
            return f"{video.douyin_id}_{LANG_SUFFIX[video.subtitle_lang]}"
        target = self._export_folder(video, self.db.get_settings()) / f"{stem}.mp4"
        if target.exists() and str(target) != video.output_path:
            return f"{stem} {video.douyin_id}"
        return stem

    def save_srt(self, video_id: int) -> Path:
        """The video's subtitles as an .SRT file: beside its exported video, else in the export folder
        under the name the export will take."""
        video = self.db.get_video(video_id)
        if video is None:
            raise FileNotFoundError("Không tìm thấy video.")
        text = to_srt(self.db.get_segments(video_id))
        if not text:
            raise ValueError("Chưa có câu nào đã dịch để lưu thành .SRT.")
        if video.output_path and Path(video.output_path).exists():
            target = Path(video.output_path).with_suffix(".srt")
        else:
            target = self._export_folder(video, self.db.get_settings()) / f"{self._output_stem(video_id)}.srt"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        return target

    def _translator(self, settings: AppSettings, lang: str = "th"):
        """Thai keeps the one-argument call it always made; English asks for an English target."""
        return get_translation_provider(settings) if lang == "th" else get_translation_provider(settings, lang)

    def ensure_title(self, video_id: int) -> str:
        """The video's title in its subtitle language, made now if it has none yet ("" if it cannot be)."""
        video = self.db.get_video(video_id)
        self._ensure_thai_title(video, self.db.get_settings())
        return self.db.get_video(video_id).th_title

    def _translate(
        self, video: Video, segments: list[Segment], settings: AppSettings
    ) -> None:
        translator = self._translator(settings, video.subtitle_lang)
        translated = translator.translate_segments(segments)
        cleaned = [
            seg.model_copy(
                update={
                    "th_text": _clean_thai_subtitle(seg.th_text),
                    "estimated_overflow": False,
                    "max_recommended_chars": 0,
                }
            )
            for seg in translated
        ]
        self.db.replace_segments(video.id, cleaned)

    def _judge(self, settings: AppSettings, lang: str = "th") -> VisionJudge | None:
        """The local vision model, when it is on and installed. Either way self.judge_message says what happened."""
        if not settings.vision_judge:
            self.judge_message = ""
            return None
        judge = VisionJudge(settings.ollama_base_url, settings.vision_model, lang=lang)
        available = judge.available()
        self.judge_message = judge.message
        if not available:
            return None
        self._last_judge = judge
        return judge

    def _judge_note(self) -> str:
        judge = getattr(self, "_last_judge", None)
        message = judge.message if judge is not None else getattr(self, "judge_message", "")
        self._last_judge, self.judge_message = None, ""
        return f" ({message})" if message else ""

    def _scan_screen(
        self, video_id: int, raw_path: Path, settings: AppSettings, *, with_notes: bool = True, scanned=None
    ) -> list[CaptionBox]:
        """Locate every Chinese text to blur, and store the Thai that goes in place of each one nobody says aloud."""
        video = self.db.get_video(video_id)
        captions, notes = scanned or scan_screen(
            raw_path, self.db.get_segments(video_id), judge=self._judge(settings, video.subtitle_lang))
        self.db.update_video_status(video_id, video.status, captions=captions)
        if not with_notes:
            return captions
        notes = self._translate_notes(video, notes, settings)
        self.db.update_video_status(video_id, video.status, notes=notes)
        return captions

    def _translate_notes(self, video: Video, notes: list, settings: AppSettings) -> list:
        """The notes with their Chinese translated into the video's subtitle language, one by one where
        a batch fails."""
        if not notes:
            return notes
        translator = self._translator(settings, video.subtitle_lang)
        lines = [
            Segment(index=i, start_sec=n.start_sec, end_sec=n.end_sec, zh_text=n.zh_text)
            for i, n in enumerate(notes)
        ]
        try:
            translated = translator.translate_segments(lines)
        except Exception:
            # One unreadable sign must not cost the others their translation.
            translated = []
            for line in lines:
                try:
                    translated.extend(translator.translate_segments([line]))
                except Exception:
                    logging.getLogger(__name__).warning("Note not translated: %s", line.zh_text, exc_info=True)
                    translated.append(line)
        return [
            n.model_copy(update={"th_text": _clean_thai_subtitle(line.th_text)})
            for n, line in zip(notes, translated, strict=True)
        ]

    def scan_video_screen(self, video_id: int, job_id: str) -> None:
        step = "Đang dò vùng chữ & dịch chữ trên hình"
        video = self.db.get_video(video_id)
        try:
            if video is None or not video.raw_path or not Path(video.raw_path).is_file():
                raise FileNotFoundError("Chưa tải video gốc.")
            self.db.update_video_status(video_id, "preparing")
            with ExitStack() as stack:
                self._wait_turn(stack, job_id, 20)
                self.db.update_job(job_id, "running", 20, step)
                self._scan_screen(video_id, Path(video.raw_path), self.db.get_settings())
            self.db.update_job(job_id, "completed", 100, "Đã dò xong chữ trên hình" + self._judge_note())
        except Exception as exc:
            self.db.update_job(job_id, "failed", 20, step, error=_job_error(exc))
        finally:
            if video is not None:
                self.db.update_video_status(video_id, video.status)

    def retranslate_video(self, video_id: int, job_id: str, notes: bool = False) -> None:
        """Rebuild the subtitles from the saved Chinese transcript, in the video's subtitle language;
        with notes, the notes of the text on screen too (after the language changed)."""
        video = self.db.get_video(video_id)
        step = f"Đang dịch lại phụ đề tiếng {_lang_name(video)}"
        try:
            if video is None:
                raise ValueError(f"Video {video_id} not found")
            self.db.update_video_status(video_id, "preparing")
            self.db.update_job(job_id, "running", 20, step)
            settings = self.db.get_settings()
            self._translate(video, self.db.get_segments(video_id), settings)
            fields = {}
            if notes and video.notes:
                fields["notes"] = self._translate_notes(video, video.notes, settings)
            self.db.update_video_status(video_id, "review_ready", overflow_segment_ids=[], **fields)
            self.db.update_job(job_id, "completed", 100, f"Phụ đề tiếng {_lang_name(video)} đã sẵn sàng")
        except Exception as exc:
            self.db.update_job(job_id, "failed", 20, step, error=_job_error(exc))
            if video is not None:
                self.db.update_video_status(video_id, video.status)  # The old subtitles are still intact.

    def prepare_video(self, video_id: int, job_id: str, *, automatic: bool = False) -> None:
        progress = 0
        step = "Starting prepare job"
        video: Video | None = None
        stack = ExitStack()
        try:
            self.paths.ensure_dirs()
            video = self.db.get_video(video_id)
            if video is None:
                raise ValueError(f"Video {video_id} not found")
            settings = self.db.get_settings()
            watch = Stopwatch()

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

                def _on_download_progress(downloaded: int, total: int, speed_bps: float) -> None:
                    nonlocal progress, step
                    mb_done = downloaded / 1_000_000.0
                    mb_speed = speed_bps / 1_000_000.0
                    if total > 0:
                        pct = min(100, int(downloaded * 100 / total))
                        mb_total = total / 1_000_000.0
                        progress = 5 + int(pct * 0.25)
                        step = f"Đang tải video: {pct}% ({mb_done:.1f}/{mb_total:.1f} MB · {mb_speed:.1f} MB/s)"
                    else:
                        step = f"Đang tải video: {mb_done:.1f} MB ({mb_speed:.1f} MB/s)"
                    self.db.update_job(job_id, "running", progress, step)

                try:
                    result = douyin.download_video(meta, raw_dest, on_progress=_on_download_progress)
                except TypeError:
                    result = douyin.download_video(meta, raw_dest)
                raw_path = result if isinstance(result, Path) else raw_dest
            watch.lap("tải")
            self._wait_turn(stack, job_id, 30)
            watch.lap("chờ", skip_under=1)

            if automatic:
                self._check_disk(raw_path, probe_media_duration(raw_path))
            progress = 35
            step = "Đang trích khung hình xem trước"
            self.db.update_job(job_id, "running", progress, step)

            work_dir = self.paths.work_dir / str(video_id)
            work_dir.mkdir(parents=True, exist_ok=True)
            preview_path = work_dir / "preview.jpg"
            extract_preview_frame(raw_path, preview_path)

            progress = 45
            if automatic:
                settings = settings.model_copy(update={"whisper_model": "paraformer-zh"})
            step = f"Đang nhận dạng lời thoại tiếng Trung ({settings.whisper_model})"
            self.db.update_job(job_id, "running", progress, step)

            asr = get_asr_provider(settings)
            segments = [s for s in asr.transcribe(raw_path) if _FILLER.sub("", s.zh_text)]
            segments = [s.model_copy(update={"index": i}) for i, s in enumerate(segments)]
            watch.lap("nhận dạng")
            scanned = None
            if segments:
                progress = 60
                step = "Đang đọc phụ đề tiếng Trung trên hình"
                self.db.update_job(job_id, "running", progress, step)
                try:
                    captions, unspoken, subtitles = read_screen(
                        raw_path, segments, judge=self._judge(settings, video.subtitle_lang))
                    scanned = (captions, unspoken)
                    if subtitles:
                        # Burned-in subtitles say word for word what the speech recogniser only hears, and
                        # translated line by line they stay on the subtitle they cover.
                        segments = subtitles
                except Exception:
                    # The subtitles still come from the speech. The scan runs again below.
                    logging.getLogger(__name__).warning("Screen text read failed for video %s", video_id, exc_info=True)
                watch.lap("đọc chữ trên hình")
            if not segments:
                # No speech (ASMR, music only): the captions burned into the picture become the subtitles.
                progress = 60
                step = "Không có lời nói, đang đọc phụ đề trên hình"
                self.db.update_job(job_id, "running", progress, step)
                captions, unspoken = scan_screen(raw_path, [], judge=self._judge(settings, video.subtitle_lang))
                if not unspoken:
                    raise ValueError("Video không có lời nói và không thấy phụ đề chữ Trung trên hình.")
                segments = [Segment(index=i, start_sec=n.start_sec, end_sec=n.end_sec, zh_text=n.zh_text)
                            for i, n in enumerate(unspoken)]
                scanned = (captions, [])  # their Thai is the subtitle, not a second copy in place
                watch.lap("đọc chữ trên hình")

            progress = 80
            step = f"Đang dịch phụ đề sang tiếng {_lang_name(video)}"
            self.db.update_job(job_id, "running", progress, step)

            self._translate(video, segments, settings)
            self._ensure_thai_title(video, settings)
            watch.lap("dịch")

            done = f"Phụ đề tiếng {_lang_name(video)} đã sẵn sàng"
            progress = 88
            step = "Đang dò vùng chữ & dịch chữ trên hình"
            self.db.update_job(job_id, "running", progress, step)
            try:
                self._scan_screen(video_id, raw_path, settings, scanned=scanned)
            except Exception:
                # Finished subtitles must survive. Export scans again if the captions are still unknown.
                logging.getLogger(__name__).warning("Screen text scan failed for video %s", video_id, exc_info=True)
                done += ". Chưa đọc được chữ trên hình, hãy bấm “Quét lại chữ trên hình”"
            watch.lap("quét chữ & AI")
            self.db.update_video_status(
                video_id,
                "review_ready",
                raw_path=str(raw_path),
                preview_frame_path=str(preview_path),
                overflow_segment_ids=[],
            )

            self.db.update_job(job_id, "completed", 100, f"{done}{self._judge_note()}. {watch.summary()}")
        except Exception as exc:
            self.db.update_job(job_id, "failed", progress, step, error=_job_error(exc))
            if video is not None:
                self.db.update_video_status(video_id, "error")
        finally:
            stack.close()

    def render_video(
        self, video_id: int, job_id: str, *, automatic: bool = False
    ) -> None:
        progress = 0
        step = "Đang chuẩn bị xuất video"
        video: Video | None = None
        painted = [0, 0]  # drawn, to draw

        def _painted() -> None:
            painted[0] += 1
            self.db.update_job(job_id, "running", progress,
                               f"Đang tạo ảnh phụ đề tiếng {_lang_name(video)}: {painted[0]}/{painted[1]}")

        painter = SubtitlePainter(on_item=_painted)
        stack = ExitStack()
        try:
            self.paths.ensure_dirs()
            video = self.db.get_video(video_id)
            if video is None:
                raise ValueError(f"Video {video_id} not found")
            if not video.raw_path or not Path(video.raw_path).is_file():
                raise FileNotFoundError(f"Raw video missing for video {video_id}")

            raw_path = Path(video.raw_path)
            settings = self.db.get_settings()
            segments = self.db.get_segments(video_id)
            watch = Stopwatch()

            if automatic:
                duration_sec = probe_media_duration(raw_path)
                self._check_disk(raw_path, duration_sec)
                if not segments:
                    raise ValueError("No translated speech")
                resolution = "original"
            else:
                duration_sec = video.duration_sec or probe_media_duration(raw_path)
                resolution = settings.output_resolution
                # shortcut: follows the encoder's 10M/12M bitrates, so a 4K source kept "original" is underestimated.
                self._check_disk(raw_path, duration_sec, 1_600_000 if resolution == "2160p" else 1_300_000)

            progress = 15
            step = f"Đang tạo ảnh phụ đề tiếng {_lang_name(video)} (HarfBuzz)"
            self.db.update_video_status(video_id, "rendering")
            self._wait_turn(stack, job_id, progress, self.export_queue)
            watch.lap("chờ", skip_under=1)
            self.db.update_job(job_id, "running", progress, step)

            work_dir = self.paths.work_dir / str(video_id)
            src_w, src_h = _resolve_frame_dimensions(video, raw_path)
            frame_width, frame_height = compute_target_dimensions(
                src_w, src_h, resolution
            )
            captions: list[CaptionBox] = []
            if video.blur_box.enabled:
                captions = video.captions
                if captions is None:
                    step = "Đang dò vùng chữ Trung cần làm mờ"
                    self.db.update_job(job_id, "running", progress, step)
                    captions = self._scan_screen(video_id, raw_path, settings, with_notes=False)
            bands = text_bands(frame_width, frame_height) if video.vertical else None
            text_width = bands[0] if bands else frame_width
            # 5.6% of the short side: 60 px on a 1080 px wide Short, readable on a phone at arm's length.
            sub_font_size = max(30, min(180, round(min(text_width, frame_height) * 0.056 * settings.subtitle_scale)))
            known = video.captions if video.captions is not None else captions
            sub_color = settings.subtitle_color
            if sub_color == "auto":
                sub_color = caption_color(known or []) or "#FFFFFF"
            subs_dir = work_dir / "subtitles"
            subs_dir.mkdir(parents=True, exist_ok=True)

            # A line a translator left in Chinese is not a subtitle (older translations were not checked).
            spoken = segments if video.speech_subtitles else []  # off: the soundtrack is only music
            non_empty = [seg for seg in sorted(spoken, key=lambda s: s.start_sec)
                         if seg.th_text.strip() and not _HAN.search(seg.th_text)]
            render_items: list[tuple[str, Path]] = []
            subtitle_pngs: list[tuple[Path, float, float]] = []
            for idx, seg in enumerate(non_empty):
                start_sec = max(0.0, seg.start_sec)
                end_sec = seg.end_sec
                if idx + 1 < len(non_empty):
                    end_sec = min(end_sec, non_empty[idx + 1].start_sec)
                if end_sec <= start_sec:
                    continue
                png_path = subs_dir / f"sub_{seg.index:04d}.png"
                render_items.append((seg.th_text.strip(), png_path))
                subtitle_pngs.append((png_path, start_sec, end_sec))

            def _draw(
                items: list[tuple[str, Path]], font_size: int, font_path: Path, color: str | None = None,
                width: int | None = None,
            ) -> None:
                if not items:
                    return
                wrap = width or text_width
                if render_subtitle_png is _REAL_RENDER_SUBTITLE_PNG:
                    painter.paint(
                        items,
                        frame_width=wrap,
                        font_path=font_path,
                        font_size=font_size,
                        embed_font=True,
                        color=color,
                    )
                else:
                    for text, png_path in items:
                        render_subtitle_png(
                            text,
                            png_path,
                            frame_width=wrap,
                            font_path=font_path,
                            font_size=font_size,
                            color=color,
                        )

            notes = [n for n in video.notes if n.th_text.strip() and n.end_sec > n.start_sec and not _HAN.search(n.th_text)]
            painted[1] = len(render_items) + len(notes)
            _draw(render_items, sub_font_size, SUBTITLE_FONT, sub_color)
            glass_masks: list[tuple[Path, float, float]] = []
            if settings.subtitle_glass > 0:
                for png_path, start_sec, end_sec in subtitle_pngs:
                    mask = glass_card(png_path, png_path.with_name(f"glass_{png_path.name}"),
                                      settings.subtitle_glass, sub_font_size)
                    if mask.is_file():
                        glass_masks.append((mask, start_sec, end_sec))

            note_pngs: list[tuple[Path, float, float]] = []
            if notes:
                drawn = [subs_dir / f"note_{i:04d}.png" for i in range(len(notes))]
                signs = [(n.th_text.strip(), png) for n, png in zip(notes, drawn) if n.kind == "note"]
                _draw(signs, max(22, round(sub_font_size * 0.8)), NOTE_FONT)
                # A text's Thai replaces it: same place, its colour and about its size, the subtitle's face.
                short_side = min(frame_width, frame_height)
                groups: dict[tuple[str, int, int], list[tuple[str, Path]]] = {}
                for n, png in zip(notes, drawn):
                    if n.kind != "caption":
                        continue
                    own = n.color if settings.subtitle_color == "auto" and n.color else sub_color
                    size = sub_font_size if not n.size else round(
                        min(sub_font_size * 1.15, max(sub_font_size * 0.55, n.size * short_side * 1.05)))
                    # Thai runs longer than Chinese: let it wrap a little wider than the original.
                    width = round(max(0.45 * text_width, min(0.92 * text_width, n.w_pct * frame_width * 1.6)))
                    groups.setdefault((own, size, width), []).append((n.th_text.strip(), png))
                for (own, size, width), items in groups.items():
                    _draw(items, size, SUBTITLE_FONT, own, width=width)
                # Low text shown while someone speaks moves above the subtitle.
                said = [(a, b) for _, a, b in subtitle_pngs]
                notes = [n.model_copy(update={"y_pct": NOTE_ZONE - 0.06})
                         if n.kind == "caption" and n.y_pct > NOTE_ZONE - 0.06
                         and any(a < n.end_sec and n.start_sec < b for a, b in said) else n for n in notes]
                if bands:
                    canvas_w, canvas_h, band = bands
                    note_pngs = compose_note_strips(
                        [n.model_copy(update={"y_pct": 0.08, "kind": "note"}) for n in notes], drawn, canvas_w, canvas_h, subs_dir,
                        strip_h=int(band * 0.6),  # the subtitle takes the lower part of the top band
                    )
                else:
                    note_pngs = compose_note_strips(notes, drawn, frame_width, frame_height, subs_dir)

            painter.close()  # Chromium is not needed while FFmpeg encodes
            watch.lap("chuẩn bị chữ")
            dub_track, duck_ranges = None, None
            if video.dub and non_empty:
                progress = 45
                step = f"Đang lồng tiếng {_lang_name(video)} (Edge TTS, cần mạng)"
                voice = voice_for(video.subtitle_lang, video.dub_voice)

                def _read(done: int, total: int) -> None:
                    self.db.update_job(job_id, "running", progress,
                                       f"Đang lồng tiếng {_lang_name(video)}: {done}/{total} câu")

                dub_track, duck_ranges = build_dub_track(
                    non_empty, voice, work_dir / "dub", duration_sec, on_line=_read)
                watch.lap("lồng tiếng")
            progress = 55
            step = ("Đang ghép phụ đề, giọng lồng & xuất video" if dub_track
                    else "Đang ghép phụ đề & xuất video (giữ âm thanh gốc)")
            self.db.update_job(job_id, "running", progress, step)

            if automatic:
                # The series worker finds its files by Douyin id.
                stem = f"{video.douyin_id}_{LANG_SUFFIX[video.subtitle_lang]}"
            else:
                self._ensure_thai_title(video, settings)
                stem = self._output_stem(video_id)
            # Series files stay in the app's folder, where the series worker looks for them.
            output_mp4 = (self.paths.outputs_dir if automatic else self._export_folder(video, settings)) / f"{stem}.mp4"
            output_mp4.parent.mkdir(parents=True, exist_ok=True)
            render_shorts_video(
                raw_video=raw_path,
                segments=segments,
                subtitle_pngs=subtitle_pngs,
                output_mp4=output_mp4,
                output_resolution=resolution,
                vertical=video.vertical,
                dub_track=dub_track,
                duck_ranges=duck_ranges,
                note_pngs=note_pngs,
                blur_masks=compose_blur_masks(captions, frame_width, frame_height, subs_dir),
                **({"glass_masks": glass_masks, "glass_blur": settings.subtitle_glass_blur} if glass_masks else {}),
            )
            watch.lap("dựng video")
            if not automatic and spoken:
                # The subtitles beside the video, for YouTube or TikTok captions.
                output_mp4.with_suffix(".srt").write_text(to_srt(spoken), encoding="utf-8")

            self.db.update_video_status(
                video_id,
                "exported",
                output_path=str(output_mp4),
                overflow_segment_ids=[],
            )
            self.db.update_job(job_id, "completed", 100, f"Xuất video hoàn tất. {watch.summary()}")
        except Exception as exc:
            self.db.update_job(job_id, "failed", progress, step, error=_job_error(exc))
            if video is not None:
                self.db.update_video_status(video_id, "error")
        finally:
            painter.close()
            stack.close()
