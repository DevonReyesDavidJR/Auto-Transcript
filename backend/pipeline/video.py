import errno
from collections.abc import Callable
from pathlib import Path
import platform
import subprocess
import tempfile

from PIL import Image

from backend.models import Segment


def compute_target_dimensions(
    vid_w: int,
    vid_h: int,
    output_resolution: str = "original",
) -> tuple[int, int]:
    """Compute even target (width, height) preserving native aspect ratio."""
    res = (output_resolution or "original").strip().lower()
    target_short = {"1080p": 1080, "2160p": 2160, "4k": 2160}.get(res)
    if not target_short or min(vid_w, vid_h) <= 0:
        return vid_w, vid_h
    short_side = min(vid_w, vid_h)
    if short_side >= target_short:
        return vid_w, vid_h
    scale = target_short / short_side
    out_w = max(2, int(round(vid_w * scale / 2.0)) * 2)
    out_h = max(2, int(round(vid_h * scale / 2.0)) * 2)
    return out_w, out_h


def portrait_canvas(vid_w: int, vid_h: int) -> tuple[int, int] | None:
    """Even 9:16 canvas for a frame that is not already 9:16, else None."""
    if vid_w <= 0 or vid_h <= 0 or abs(vid_w / vid_h - 9 / 16) < 0.01:
        return None
    width = min(vid_w, vid_h) // 2 * 2
    return width, round(width * 16 / 9 / 2) * 2


def text_bands(vid_w: int, vid_h: int) -> tuple[int, int, int] | None:
    """(canvas_w, canvas_h, band_h) when the 9:16 fill leaves bands above and below tall enough for the Thai text."""
    canvas = portrait_canvas(vid_w, vid_h)
    if not canvas:
        return None
    canvas_w, canvas_h = canvas
    band = (canvas_h - min(canvas_h, round(vid_h * canvas_w / vid_w))) // 2
    # The top band holds the text, under YouTube's top bar (8%): thinner bands leave too little room.
    return (canvas_w, canvas_h, band) if band >= 0.2 * canvas_h else None


def _has_audio(path: Path) -> bool:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True,
    ).stdout
    return bool(out.strip())


def probe_media_duration(path: Path) -> float:
    """Return media duration in seconds via ffprobe."""
    if not path.is_file():
        raise FileNotFoundError(f"Media file not found: {path}")
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    raw = result.stdout.strip()
    if not raw or raw == "N/A":
        raise ValueError(f"Unable to determine duration for {path}")
    return float(raw)


def _probe_video_dimensions(video_path: Path) -> tuple[int, int]:
    proc = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height",
            "-of",
            "csv=s=x:p=0",
            str(video_path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    raw = proc.stdout.strip().splitlines()[0].strip()
    w_str, h_str = raw.split("x", 1)
    return int(w_str), int(h_str)


def extract_preview_frame(
    video_path: Path, output_jpg: Path, at_sec: float = 1.0
) -> tuple[int, int]:
    """Extract a single frame JPEG for UI blur-box preview and return (width, height)."""
    if not video_path.is_file():
        raise FileNotFoundError(f"Video file not found: {video_path}")

    output_jpg.parent.mkdir(parents=True, exist_ok=True)
    timestamps = [max(0.0, at_sec), 0.0] if at_sec > 0 else [0.0]
    for ts in timestamps:
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-ss",
                f"{ts:.3f}",
                "-i",
                str(video_path),
                "-frames:v",
                "1",
                "-q:v",
                "2",
                str(output_jpg),
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        if output_jpg.is_file() and output_jpg.stat().st_size > 0:
            break

    if not output_jpg.is_file() or output_jpg.stat().st_size == 0:
        raise RuntimeError(f"Failed to extract preview frame from {video_path}")

    with Image.open(output_jpg) as img:
        return img.size


def extract_remote_preview_frame(
    video_url: str,
    output_jpg: Path,
    at_sec: float = 5.0,
    user_agent: str | None = None,
) -> tuple[int, int]:
    """Grab a single frame from a remote video URL via HTTP range requests (~1s)."""
    if not video_url:
        raise ValueError("Remote video URL is empty")
    output_jpg.parent.mkdir(parents=True, exist_ok=True)
    timestamps = [max(0.0, at_sec)]
    if timestamps[0] != 1.0:
        timestamps.append(1.0)

    for ts in timestamps:
        output_jpg.unlink(missing_ok=True)
        cmd: list[str] = ["ffmpeg", "-y"]
        if user_agent:
            cmd.extend(["-headers", f"User-Agent: {user_agent}\r\n"])
        cmd.extend(
            [
                "-ss",
                f"{ts:.3f}",
                "-i",
                video_url,
                "-frames:v",
                "1",
                "-q:v",
                "3",
                str(output_jpg),
            ]
        )
        try:
            subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=15)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            continue
        if output_jpg.is_file() and output_jpg.stat().st_size > 0:
            with Image.open(output_jpg) as img:
                return img.size

    raise RuntimeError(f"Failed to extract remote preview frame from {video_url}")


def sample_frames(video_path: Path, out_dir: Path, every_sec: float) -> list[Path]:
    """Write one JPEG per every_sec, short side 720, named in time order."""
    subprocess.run(
        [
            "ffmpeg", "-y", "-i", str(video_path),
            "-vf", f"select='gte(t,selected_n*{every_sec:.3f})',"
                   "scale='if(gt(iw,ih),-2,720)':'if(gt(iw,ih),720,-2)'",
            "-fps_mode", "passthrough",
            "-q:v", "3", str(out_dir / "frame_%05d.jpg"),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return sorted(out_dir.glob("frame_*.jpg"))


def _pad(src: Image.Image, canvas_w: int, canvas_h: int, out: Path) -> None:
    """src centred on a transparent canvas_w x canvas_h, shrunk first if it is wider."""
    src_rgba = src.convert("RGBA")
    if src_rgba.width > canvas_w:
        ratio = canvas_w / src_rgba.width
        src_rgba = src_rgba.resize((canvas_w, max(1, round(src_rgba.height * ratio))), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    paste_x = max(0, (canvas_w - src_rgba.width) // 2)
    paste_y = max(0, (canvas_h - src_rgba.height) // 2)
    canvas.paste(src_rgba, (paste_x, paste_y), src_rgba)
    canvas.save(out, format="PNG", compress_level=1)  # read once by FFmpeg: speed over size


def _build_subtitle_concat_file(
    subtitle_pngs: list[tuple[Path, float, float]],
    target_w: int,
    staging_dir: Path,
) -> Path:
    """Normalize all subtitle PNGs to a uniform strip canvas and emit an FFmpeg concat manifest."""
    ordered = sorted(
        [(p, max(0.0, s), max(s, e)) for p, s, e in subtitle_pngs if e > s],
        key=lambda item: item[1],
    )
    max_h = 2
    for png_path, _, _ in ordered:
        with Image.open(png_path) as im:
            max_h = max(max_h, im.height)
    canvas_w = max(2, target_w)
    canvas_h = max_h + (max_h % 2)

    blank_path = staging_dir / "blank.png"
    Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0)).save(blank_path, format="PNG")

    def _quote(p: Path) -> str:
        return str(p.resolve()).replace("'", "'\\''")

    lines: list[str] = ["ffconcat version 1.0"]
    cursor = 0.0

    for idx, (png_path, start_sec, end_sec) in enumerate(ordered):
        start = max(cursor, start_sec)
        end = max(start, end_sec)
        if end - start < 0.02:
            continue
        if start - cursor > 0.01:
            lines.append(f"file '{_quote(blank_path)}'")
            lines.append(f"duration {start - cursor:.3f}")

        padded_path = staging_dir / f"sub_pad_{idx:04d}.png"
        with Image.open(png_path) as src:
            if src.size == (canvas_w, canvas_h) and src.mode == "RGBA":
                padded_path = png_path  # already the stream's size: no need to decode and save it again
            else:
                _pad(src, canvas_w, canvas_h, padded_path)
        lines.append(f"file '{_quote(padded_path)}'")
        lines.append(f"duration {end - start:.3f}")
        cursor = end

    # Trailing blank frame so the last subtitle clears cleanly at end_sec
    lines.append(f"file '{_quote(blank_path)}'")
    lines.append("duration 0.100")
    lines.append(f"file '{_quote(blank_path)}'")

    manifest = staging_dir / "subs_concat.txt"
    manifest.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return manifest


def _masked_area(masks: list[Path]) -> tuple[int, int, int, int]:
    """Even (x, y, width, height) of at least 16 px holding every visible pixel of the masks."""
    boxes = []
    for path in masks:
        with Image.open(path) as img:
            boxes.append(img.getchannel("A").getbbox() or (0, 0, 16, 16))
            width, height = img.size

    def span(low: int, high: int, limit: int) -> tuple[int, int]:
        size = max(16, high - low + 2) // 2 * 2
        start = max(0, min(low, limit - size)) // 2 * 2
        return start, min(size, (limit - start) // 2 * 2)

    x, w = span(min(b[0] for b in boxes), max(b[2] for b in boxes), width)
    y, h = span(min(b[1] for b in boxes), max(b[3] for b in boxes), height)
    return x, y, w, h


# Encoders tried in order. Each hardware one is a separate chip (NVIDIA NVENC, Intel Quick Sync, AMD AMF,
# Apple VideoToolbox): it encodes several times faster than libx264 and leaves the CPU free for the
# next video's speech recognition. libx264 is the last resort, on every system.
_ENCODERS = {
    "Windows": ("h264_nvenc", "h264_qsv", "h264_amf", "libx264"),
    "Darwin": ("h264_videotoolbox", "libx264"),
}
_MISSING: set[str] = set()  # hardware encoders this machine lacks: not tried again until the app restarts


def encoders() -> list[str]:
    """The encoders to try on this machine, best first."""
    return [e for e in _ENCODERS.get(platform.system(), ("libx264",)) if e not in _MISSING]


def run_encode(build: Callable[[str], list[str]], dest: Path) -> None:
    """Run build(encoder) with each encoder in turn until one works. An encoder that fails while a later one
    works is missing on this machine and is skipped from then on; when every one fails the cause lies in the
    job (a bad input, a full disk), so nothing is marked and the last error is raised."""
    failed: list[str] = []
    chain = encoders()
    for encoder in chain:
        try:
            subprocess.run(build(encoder), check=True, capture_output=True, text=True)
        except subprocess.CalledProcessError as exc:
            if is_disk_full(exc) or encoder == chain[-1]:
                dest.unlink(missing_ok=True)  # An unplayable partial can be gigabytes.
                raise
            failed.append(encoder)
            continue
        _MISSING.update(failed)
        return


def _video_codec_args(target_w: int, target_h: int, encoder: str) -> list[str]:
    short_side = min(target_w, target_h)
    if short_side >= 2160:
        bitrate, maxrate, bufsize = "12M", "16M", "24M"
    elif short_side >= 1080:
        bitrate, maxrate, bufsize = "10M", "14M", "20M"
    else:
        bitrate, maxrate, bufsize = "6M", "8M", "12M"
    rate = ["-b:v", bitrate, "-maxrate", maxrate, "-bufsize", bufsize]
    if encoder == "h264_nvenc":
        return ["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "21", *rate, "-pix_fmt", "yuv420p"]
    if encoder == "h264_qsv":
        return ["-c:v", "h264_qsv", "-preset", "medium", *rate, "-pix_fmt", "nv12"]
    if encoder == "h264_amf":
        return ["-c:v", "h264_amf", "-quality", "quality", "-rc", "vbr_peak", *rate, "-pix_fmt", "nv12"]
    if encoder == "h264_videotoolbox":
        return ["-c:v", "h264_videotoolbox", *rate, "-allow_sw", "1", "-pix_fmt", "yuv420p"]
    return [
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "20",
        "-maxrate",
        maxrate,
        "-bufsize",
        bufsize,
        "-pix_fmt",
        "yuv420p",
    ]


def is_disk_full(exc: Exception) -> bool:
    if isinstance(exc, subprocess.CalledProcessError):
        # FFmpeg exits with the low byte of -ENOSPC.
        return exc.returncode == 256 - errno.ENOSPC or "No space left on device" in str(exc.stderr or "")
    return isinstance(exc, OSError) and exc.errno == errno.ENOSPC


def caption_blur(vid_w: int, vid_h: int, w: int, h: int) -> str:
    """A light blur: just enough that the Chinese cannot be read, the picture still shows through."""
    radius = max(1, min(min(vid_w, vid_h) // 60, w // 4 - 1, h // 4 - 1))
    if min(w, h) < 64:
        return f"boxblur={radius}:2"
    # Blurred at a quarter of the size and scaled back: the same look, a fraction of the work.
    sw, sh = max(2, w // 4 // 2 * 2), max(2, h // 4 // 2 * 2)
    small = max(1, min(-(-radius // 4), sw // 4 - 1, sh // 4 - 1))
    return f"scale={sw}:{sh},boxblur={small}:2,scale={w}:{h}:flags=bicubic"


def render_shorts_video(
    raw_video: Path,
    segments: list[Segment],
    subtitle_pngs: list[tuple[Path, float, float]],
    output_mp4: Path,
    sub_y_pct: float | None = None,
    output_resolution: str = "original",
    note_pngs: list[tuple[Path, float, float]] | None = None,
    blur_masks: list[tuple[Path, float, float]] | None = None,
    vertical: bool = True,
    dub_track: Path | None = None,
    duck_ranges: list[tuple[float, float]] | None = None,
    glass_masks: list[tuple[Path, float, float]] | None = None,
    glass_blur: int = 0,
) -> Path:
    """Composite optional upscale, blur that follows the original captions, notes, and single-pass Thai subtitle stream over original audio."""
    if not raw_video.is_file():
        raise FileNotFoundError(f"Raw video not found: {raw_video}")

    for png_path, _, _ in subtitle_pngs:
        if not png_path.is_file():
            raise FileNotFoundError(f"Subtitle PNG not found: {png_path}")

    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    src_w, src_h = _probe_video_dimensions(raw_video)
    vid_w, vid_h = compute_target_dimensions(src_w, src_h, output_resolution)
    needs_upscale = (vid_w != src_w) or (vid_h != src_h)
    # sub_y_pct is where the subtitle's bottom edge sits. 0.70 keeps it above the channel name, title and
    # buttons YouTube Shorts lays over the lower part of the screen.
    # A frame kept as it is plays on a wide screen with nothing laid over it: the subtitle sits low.
    resolved_sub_y = sub_y_pct if sub_y_pct is not None else (0.92 if not vertical and vid_w > vid_h else 0.70)

    with tempfile.TemporaryDirectory(prefix="subs_stream_") as tmp_dir:
        cmd_inputs: list[str] = ["ffmpeg", "-y", "-i", str(raw_video)]
        next_input = 1

        def _add_stream(name: str, pngs: list[tuple[Path, float, float]], width: int) -> str:
            nonlocal next_input
            staging = Path(tmp_dir) / name
            staging.mkdir()
            manifest = _build_subtitle_concat_file(pngs, width, staging)
            cmd_inputs.extend(["-f", "concat", "-safe", "0", "-i", str(manifest)])
            next_input += 1
            return f"[{next_input - 1}:v]"

        filter_parts: list[str] = []
        current_v = "0:v"

        if needs_upscale:
            filter_parts.append(
                # Sharpening the small source costs half of sharpening the upscaled frame.
                f"[{current_v}]unsharp=3:3:0.6:3:3:0.0,"
                f"scale={vid_w}:{vid_h}:flags=lanczos[vscaled]"
            )
            current_v = "vscaled"

        if blur_masks:
            mask = _add_stream("masks", blur_masks, vid_w)
            # Blurring the whole 4K frame takes four times as long as the rest of the export.
            x, y, w, h = _masked_area([png for png, _, _ in blur_masks])
            filter_parts.append(
                f"[{current_v}]split[base][blursrc];"
                f"[blursrc]crop={w}:{h}:{x}:{y},{caption_blur(vid_w, vid_h, w, h)}[blurred];"
                f"{mask}crop={w}:{h}:{x}:{y},format=rgba,alphaextract[mask];"
                f"[blurred][mask]alphamerge[patch];"
                f"[base][patch]overlay={x}:{y}[vblur]"
            )
            current_v = "vblur"

        def _add_text(width: int, sub_bottom: str) -> None:
            nonlocal current_v
            if any(e > s for _, s, e in subtitle_pngs):
                subs = _add_stream("subs", subtitle_pngs, width)
                filter_parts.append(f"[{current_v}]{subs}overlay=0:{sub_bottom}-h:eof_action=pass[vout]")
                current_v = "vout"
            if note_pngs:
                notes = _add_stream("notes", note_pngs, width)
                filter_parts.append(f"[{current_v}]{notes}overlay=0:0:eof_action=pass[vnotes]")
                current_v = "vnotes"

        out_w, out_h = vid_w, vid_h
        canvas = portrait_canvas(vid_w, vid_h) if vertical else None
        bands = text_bands(vid_w, vid_h) if vertical else None
        if not bands:
            if glass_masks and glass_blur > 0:
                # Frosted glass: the picture behind each subtitle card blurred, the card's shape as the mask.
                # Only the rows the cards can cover are blurred.
                bottom = round(vid_h * resolved_sub_y)
                card_h = 2
                for png, _, _ in glass_masks:
                    with Image.open(png) as im:
                        card_h = max(card_h, im.height)
                card_h += card_h % 2
                top = max(0, bottom - card_h)
                rows = bottom - top
                sigma = max(0.5, glass_blur * min(vid_w, vid_h) / 1080 / 2)
                masks = _add_stream("glass", glass_masks, vid_w)
                filter_parts.append(
                    f"[{current_v}]split=3[gbase][gsrc][gorig];"
                    f"[gsrc]crop={vid_w}:{rows}:0:{top},gblur=sigma={sigma:.2f},format=gbrp[gblur];"
                    f"[gorig]crop={vid_w}:{rows}:0:{top},format=gbrp,split[gkeep][gcanvas];"
                    f"[gcanvas]drawbox=c=black:t=fill[gblack];"
                    f"[gblack]{masks}overlay=0:{rows}-h:eof_action=pass,format=gbrp[gmask];"
                    f"[gkeep][gblur][gmask]maskedmerge[gpatch];"
                    f"[gbase][gpatch]overlay=0:{top}[vglass]"
                )
                current_v = "vglass"
            _add_text(vid_w, f"H*{resolved_sub_y:.4f}")
        if canvas:
            # Fill to 9:16 with a blurred copy of the frame. The caption blur is already in place.
            # shortcut: a landscape source is first upscaled to vid_w then shrunk into the canvas; size it once if export time matters.
            out_w, out_h = canvas
            small_w, small_h = out_w // 8 // 2 * 2, out_h // 8 // 2 * 2
            filter_parts.append(
                f"[{current_v}]split[fg][bgsrc];"
                f"[bgsrc]scale={small_w}:{small_h}:force_original_aspect_ratio=increase,"
                f"crop={small_w}:{small_h},boxblur=8:2,scale={out_w}:{out_h}[bg];"
                f"[fg]scale={out_w}:{out_h}:force_original_aspect_ratio=decrease:force_divisible_by=2[fit];"
                f"[bg][fit]overlay=(W-w)/2:(H-h)/2[vcanvas]"
            )
            current_v = "vcanvas"
        if bands:
            # Text goes in the top band, off the picture and clear of YouTube's overlay at the bottom:
            # notes at its top, the subtitle resting just above the picture.
            _add_text(out_w, str(bands[2] - out_h // 80))

        audio_map, audio_codec = "0:a?", ["-c:a", "copy"]
        if dub_track is not None:
            # The dubbed voice over the original sound, which drops to a murmur while a line is read.
            from backend.pipeline.dub import duck_filter

            cmd_inputs.extend(["-i", str(dub_track)])
            dub_in = next_input
            next_input += 1
            if _has_audio(raw_video):
                filter_parts.append(
                    f"[0:a]{duck_filter(duck_ranges or [])}[bgaudio];"
                    f"[{dub_in}:a]aresample=48000[dubaudio];"
                    f"[bgaudio][dubaudio]amix=inputs=2:duration=first:normalize=0[aout]"
                )
                audio_map = "[aout]"
            else:
                audio_map = f"{dub_in}:a"
            audio_codec = ["-c:a", "aac", "-b:a", "192k"]

        common_tail: list[str] = []
        if filter_parts:
            common_tail.extend(["-filter_complex", ";".join(filter_parts)])
            video_map = f"[{current_v}]" if current_v != "0:v" else "0:v"
        else:
            video_map = "0:v"

        def _build_cmd(encoder: str) -> list[str]:
            return [
                *cmd_inputs,
                *common_tail,
                "-map",
                video_map,
                *_video_codec_args(out_w, out_h, encoder),
                "-map",
                audio_map,
                *audio_codec,
                "-movflags",
                "+faststart",
                str(output_mp4),
            ]

        run_encode(_build_cmd, output_mp4)

    return output_mp4


def pad_to_landscape(src: Path, dest: Path) -> Path:
    """A portrait or square video in a 16:9 frame at its own height (720 at least): centred, on a blurred
    copy of itself filling the frame. Audio is copied."""
    _, src_h = _probe_video_dimensions(src)
    out_h = max(720, src_h // 2 * 2)
    out_w = round(out_h * 16 / 9 / 2) * 2
    small_w, small_h = out_w // 4 // 2 * 2, out_h // 4 // 2 * 2  # blurring a quarter-size copy is 16x cheaper
    graph = (
        "[0:v]split[bgsrc][fgsrc];"
        f"[bgsrc]scale={small_w}:{small_h}:force_original_aspect_ratio=increase,"
        f"crop={small_w}:{small_h},boxblur=20:2,scale={out_w}:{out_h}[bg];"
        f"[fgsrc]scale={out_w}:{out_h}:force_original_aspect_ratio=decrease:force_divisible_by=2[fg];"
        "[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1[v]"
    )

    def _cmd(encoder: str) -> list[str]:
        return ["ffmpeg", "-y", "-i", str(src), "-filter_complex", graph, "-map", "[v]", "-map", "0:a?",
                *_video_codec_args(out_w, out_h, encoder), "-c:a", "copy", "-movflags", "+faststart",
                str(dest)]

    run_encode(_cmd, dest)
    return dest
