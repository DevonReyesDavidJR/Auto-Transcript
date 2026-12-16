import os
from pathlib import Path
import subprocess
import sys

from backend.pipeline.timing import SegmentAudioPlacement

LOUDNORM_FILTER = "loudnorm=I=-14:TP=-1.5:LRA=11"
DEMUCS_MODEL = "htdemucs"


def probe_audio_duration(path: Path) -> float:
    """Return audio/media duration in seconds via ffprobe."""
    if not path.is_file():
        raise FileNotFoundError(f"Audio file not found: {path}")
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


def separate_vocals_demucs(video_path: Path, work_dir: Path) -> tuple[Path, Path]:
    """Extract 44.1kHz stereo WAV and separate vocals/no_vocals with Demucs htdemucs."""
    if not video_path.is_file():
        raise FileNotFoundError(f"Source video not found: {video_path}")

    work_dir.mkdir(parents=True, exist_ok=True)
    extracted_wav = work_dir / "source_audio.wav"
    demucs_out = work_dir / "demucs"
    stem_dir = demucs_out / DEMUCS_MODEL / extracted_wav.stem
    vocals_wav = stem_dir / "vocals.wav"
    no_vocals_wav = stem_dir / "no_vocals.wav"

    # Reuse already-separated stems on re-prepare
    if (
        vocals_wav.is_file()
        and vocals_wav.stat().st_size > 0
        and no_vocals_wav.is_file()
        and no_vocals_wav.stat().st_size > 0
    ):
        return vocals_wav, no_vocals_wav

    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(video_path),
            "-vn",
            "-acodec",
            "pcm_s16le",
            "-ar",
            "44100",
            "-ac",
            "2",
            str(extracted_wav),
        ],
        check=True,
        capture_output=True,
        text=True,
    )

    base_cmd = [
        sys.executable,
        "-m",
        "demucs",
        "--two-stems=vocals",
        "-n",
        DEMUCS_MODEL,
        "-o",
        str(demucs_out),
    ]
    model_env = {**os.environ, "HF_HUB_OFFLINE": "1", "PYTORCH_ENABLE_MPS_FALLBACK": "1"}

    try:
        subprocess.run(
            [*base_cmd, "-d", "mps", str(extracted_wav)],
            check=True,
            capture_output=True,
            text=True,
            env=model_env,
        )
    except subprocess.CalledProcessError:
        subprocess.run(
            [*base_cmd, "-d", "cpu", str(extracted_wav)],
            env=model_env,
            check=True,
            capture_output=True,
            text=True,
        )

    if not vocals_wav.is_file() or not no_vocals_wav.is_file():
        raise FileNotFoundError(
            f"Demucs did not produce expected stems in {stem_dir}"
        )
    return vocals_wav, no_vocals_wav


def _merge_intervals(
    intervals: list[tuple[float, float]], min_gap: float
) -> list[tuple[float, float]]:
    cleaned = sorted(
        (max(0.0, start), end) for start, end in intervals if end > max(0.0, start)
    )
    if not cleaned:
        return []

    merged: list[tuple[float, float]] = [cleaned[0]]
    for start, end in cleaned[1:]:
        prev_start, prev_end = merged[-1]
        if start <= prev_end + min_gap:
            merged[-1] = (prev_start, max(prev_end, end))
        else:
            merged.append((start, end))
    return merged


def build_ducking_volume_expr(
    intervals: list[tuple[float, float]],
    duck_db: float = -12.0,
    ramp_sec: float = 0.15,
) -> str:
    """Build an FFmpeg volume expression that ducks only during speech intervals."""
    ramp = max(0.0, ramp_sec)
    merged = _merge_intervals(intervals, min_gap=2.0 * ramp)
    if not merged:
        return "1.0"

    gain = 10.0 ** (duck_db / 20.0)
    depth = 1.0 - gain
    if depth <= 0.0:
        return "1.0"

    terms: list[str] = []
    for start, end in merged:
        terms.append(f"between(t,{start:.3f},{end:.3f})*{depth:.6f}")
        if ramp >= 0.001:
            r_start = max(0.0, start - ramp)
            r_dur = start - r_start
            if r_dur >= 0.001:
                terms.append(
                    f"gte(t,{r_start:.3f})*lt(t,{start:.3f})"
                    f"*({depth:.6f}*(t-{r_start:.3f})/{r_dur:.3f})"
                )
            r_end = end + ramp
            terms.append(
                f"gt(t,{end:.3f})*lte(t,{r_end:.3f})"
                f"*({depth:.6f}*({r_end:.3f}-t)/{ramp:.3f})"
            )

    return f"clip(1.0-({'+'.join(terms)}),{gain:.6f},1.0)"


def _atempo_filter_chain(atempo: float) -> list[str]:
    """Return FFmpeg atempo filter(s), chaining if outside [0.5, 2.0]."""
    if atempo <= 0.0:
        raise ValueError(f"atempo must be positive, got {atempo}")
    if abs(atempo - 1.0) <= 1e-4:
        return []
    filters: list[str] = []
    remaining = atempo
    while remaining > 2.0:
        filters.append("atempo=2.0")
        remaining /= 2.0
    while remaining < 0.5:
        filters.append("atempo=0.5")
        remaining /= 0.5
    filters.append(f"atempo={remaining:.4f}")
    return filters


def _audio_codec_args(output_path: Path) -> list[str]:
    suffix = output_path.suffix.lower()
    if suffix == ".wav":
        return ["-c:a", "pcm_s16le"]
    if suffix == ".mp3":
        return ["-c:a", "libmp3lame", "-b:a", "192k"]
    return ["-c:a", "aac", "-b:a", "192k"]


def mix_dubbed_audio(
    no_vocals_path: Path,
    tts_clips: list[tuple[Path, SegmentAudioPlacement]],
    output_audio_path: Path,
    duck_db: float = -12.0,
) -> Path:
    """Mix ducked no_vocals track with speed-adjusted, delayed TTS clips and loudnorm."""
    if not no_vocals_path.is_file():
        raise FileNotFoundError(f"Background audio not found: {no_vocals_path}")
    for clip_path, _ in tts_clips:
        if not clip_path.is_file():
            raise FileNotFoundError(f"TTS clip not found: {clip_path}")

    output_audio_path.parent.mkdir(parents=True, exist_ok=True)
    codec_args = _audio_codec_args(output_audio_path)

    if not tts_clips:
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-i",
                str(no_vocals_path),
                "-af",
                LOUDNORM_FILTER,
                "-ar",
                "44100",
                "-ac",
                "2",
                *codec_args,
                str(output_audio_path),
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        return output_audio_path

    intervals = [
        (placement.target_start_sec, placement.target_end_sec)
        for _, placement in tts_clips
    ]
    duck_expr = build_ducking_volume_expr(intervals, duck_db=duck_db)

    filter_lines = [
        f"[0:a]volume='{duck_expr}':eval=frame,"
        f"aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo[bgm]"
    ]
    mix_inputs = ["[bgm]"]

    cmd = ["ffmpeg", "-y", "-i", str(no_vocals_path)]
    for idx, (clip_path, placement) in enumerate(tts_clips, start=1):
        cmd.extend(["-i", str(clip_path)])
        delay_ms = max(0, int(round(placement.target_start_sec * 1000.0)))
        chain = [
            *_atempo_filter_chain(placement.atempo),
            f"adelay={delay_ms}:all=1",
            "aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo",
        ]
        filter_lines.append(f"[{idx}:a]{','.join(chain)}[tts{idx}]")
        mix_inputs.append(f"[tts{idx}]")

    filter_lines.append(
        f"{''.join(mix_inputs)}amix=inputs={len(mix_inputs)}:duration=first:normalize=0,"
        f"{LOUDNORM_FILTER}[outa]"
    )
    filter_graph = ";".join(filter_lines)
    cmd.extend(
        [
            "-filter_complex",
            filter_graph,
            "-map",
            "[outa]",
            "-ar",
            "44100",
            "-ac",
            "2",
            *codec_args,
            str(output_audio_path),
        ]
    )
    subprocess.run(cmd, check=True, capture_output=True, text=True)

    return output_audio_path
