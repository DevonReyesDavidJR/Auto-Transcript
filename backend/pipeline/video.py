from pathlib import Path
import subprocess

from PIL import Image

from backend.models import BlurBox, Segment


def _probe_video_dimensions(video_path: Path) -> tuple[int, int]:
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height",
            "-of",
            "csv=p=0:s=x",
            str(video_path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    raw = result.stdout.strip().splitlines()[0]
    w_str, h_str = raw.split("x", 1)
    return int(w_str), int(h_str)


def extract_preview_frame(
    video_path: Path,
    output_jpg: Path,
    at_sec: float = 1.0,
) -> tuple[int, int]:
    """Extract a single JPEG preview frame and return its (width, height)."""
    if not video_path.is_file():
        raise FileNotFoundError(f"Source video not found: {video_path}")

    output_jpg.parent.mkdir(parents=True, exist_ok=True)
    seek_sec = max(0.0, at_sec)

    for candidate_sec in (seek_sec, 0.0):
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-ss",
                f"{candidate_sec:.3f}",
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
        return img.width, img.height


def render_shorts_video(
    raw_video: Path,
    mixed_audio: Path,
    segments: list[Segment],
    subtitle_pngs: list[tuple[Path, float, float]],
    blur_box: BlurBox,
    output_mp4: Path,
    sub_y_pct: float | None = None,
) -> Path:
    """Composite optional region boxblur, timed Thai PNG subtitles, and mixed audio into H.264 MP4."""
    if not raw_video.is_file():
        raise FileNotFoundError(f"Raw video not found: {raw_video}")
    if not mixed_audio.is_file():
        raise FileNotFoundError(f"Mixed audio not found: {mixed_audio}")

    for png_path, _, _ in subtitle_pngs:
        if not png_path.is_file():
            raise FileNotFoundError(f"Subtitle PNG not found: {png_path}")

    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    vid_w, vid_h = _probe_video_dimensions(raw_video)
    resolved_sub_y = sub_y_pct if sub_y_pct is not None else (0.86 if vid_w > vid_h else 0.75)

    cmd: list[str] = ["ffmpeg", "-y", "-i", str(raw_video), "-i", str(mixed_audio)]
    for png_path, _, _ in subtitle_pngs:
        cmd.extend(["-i", str(png_path)])

    filter_parts: list[str] = []
    current_v = "0:v"

    if blur_box.enabled and vid_w >= 6 and vid_h >= 6:
        bx = max(0, min(vid_w - 6, round(blur_box.x_pct * vid_w)))
        by = max(0, min(vid_h - 6, round(blur_box.y_pct * vid_h)))
        bw = max(6, min(vid_w - bx, round(blur_box.w_pct * vid_w)))
        bh = max(6, min(vid_h - by, round(blur_box.h_pct * vid_h)))
        # Keep boxblur radius strictly below half the truncated yuv420p chroma plane
        radius = max(1, min(18, (bw // 2 - 1) // 2, (bh // 2 - 1) // 2))
        filter_parts.append(
            f"[0:v]split[base][blursrc];"
            f"[blursrc]crop={bw}:{bh}:{bx}:{by},boxblur={radius}:2[blurred];"
            f"[base][blurred]overlay={bx}:{by}[v0]"
        )
        current_v = "v0"

    for idx, (_, start_sec, end_sec) in enumerate(subtitle_pngs):
        start = max(0.0, start_sec)
        end = max(start, end_sec)
        next_v = f"v{idx + 1}"
        filter_parts.append(
            f"[{current_v}][{idx + 2}:v]overlay=(W-w)/2:H*{resolved_sub_y:.4f}-h/2:"
            f"enable='between(t,{start:.3f},{end:.3f})'[{next_v}]"
        )
        current_v = next_v

    if filter_parts:
        cmd.extend(["-filter_complex", ";".join(filter_parts)])
        video_map = f"[{current_v}]"
    else:
        video_map = "0:v"

    cmd.extend(
        [
            "-map",
            video_map,
            "-map",
            "1:a",
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-movflags",
            "+faststart",
            "-shortest",
            str(output_mp4),
        ]
    )

    subprocess.run(cmd, check=True, capture_output=True, text=True)
    return output_mp4
