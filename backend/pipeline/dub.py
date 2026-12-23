"""Dubbing: read each subtitle line aloud, place it on the video's timeline, and duck the original sound under it.

The voices are Microsoft Edge's read-aloud voices (the edge-tts library), free but online. How a line is
fitted to its slot follows AI Editor's voice workflow (github.com/tungbeo12111/AI-Editor, Apache-2.0):
speed a long line up a little, never past what still sounds natural, and cut what is left rather than
run over the next line.
"""

from __future__ import annotations

import asyncio
import subprocess
import wave
from collections.abc import Callable
from pathlib import Path

import numpy as np

from backend.models import Segment

SAMPLE_RATE = 24_000
# Edge voices read slowly for subtitles: every line is read a little faster (BASE_SPEED), a long one faster
# still to end SLOT_MARGIN before the next line, never past MAX_SPEED; what is left after that is cut.
# The numbers are the ones the Zestly browser extension reads its dubbing at.
BASE_SPEED = 1.18
MAX_SPEED = 1.52
SLOT_MARGIN = 0.08
# The original sound under a dubbed line: 0.15 is about -16 dB, the Chinese voice a murmur under it.
DUCK_VOLUME = 0.15
# Pauses shorter than this between dubbed lines keep the original down: pumping up and down is worse.
_MERGE_GAP = 0.4
# A last line may run this far past its own end when nothing follows it.
_TAIL = 1.5

VOICES: dict[str, list[tuple[str, str]]] = {
    "th": [("th-TH-PremwadeeNeural", "Premwadee (nữ)"), ("th-TH-NiwatNeural", "Niwat (nam)")],
    "en": [
        ("en-US-AriaNeural", "Aria (nữ, Mỹ)"),
        ("en-US-GuyNeural", "Guy (nam, Mỹ)"),
        ("en-US-JennyNeural", "Jenny (nữ, Mỹ)"),
        ("en-GB-RyanNeural", "Ryan (nam, Anh)"),
        ("en-GB-SoniaNeural", "Sonia (nữ, Anh)"),
    ],
    "vi": [("vi-VN-HoaiMyNeural", "Hoài My (nữ)"), ("vi-VN-NamMinhNeural", "Nam Minh (nam)")],
}


class DubError(RuntimeError):
    pass


def voice_for(lang: str, chosen: str = "") -> str:
    """The chosen voice when it reads this language, else the language's first voice."""
    voices = [v for v, _ in VOICES.get(lang, VOICES["th"])]
    return chosen if chosen in voices else voices[0]


def edge_synthesize(text: str, voice: str, dest_mp3: Path) -> Path:
    """One line read aloud by an Edge voice, saved as MP3. Raises DubError when Microsoft does not answer."""
    import edge_tts

    async def _run() -> None:
        await edge_tts.Communicate(text=text, voice=voice).save(str(dest_mp3))

    last: Exception | None = None
    for _ in range(3):
        try:
            asyncio.run(_run())
            if dest_mp3.is_file() and dest_mp3.stat().st_size > 0:
                return dest_mp3
            last = DubError("Edge TTS không trả về âm thanh.")
        except Exception as exc:  # network, refused voice: tried again, then reported
            last = exc
    raise DubError(f"Không tạo được giọng đọc (Edge TTS, cần mạng): {last}")


def _decode(path: Path, speed: float, max_sec: float) -> np.ndarray:
    """The clip as mono 16-bit samples at SAMPLE_RATE, sped up by `speed` and cut at max_sec."""
    filters = f"atempo={speed:.4f}," if speed > 1.001 else ""
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-af", f"{filters}atrim=0:{max_sec:.3f}",
         "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "s16le", "-"],
        check=True, capture_output=True,
    ).stdout
    return np.frombuffer(raw, dtype=np.int16)


def _duration(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    return float(out or 0)


def speed_for(clip_sec: float, slot_sec: float) -> float:
    """How fast to read a clip: BASE_SPEED, or as fast as it takes to end SLOT_MARGIN before its slot ends,
    never past MAX_SPEED."""
    room = max(0.55, slot_sec - SLOT_MARGIN)
    speed = BASE_SPEED if slot_sec <= 0 or clip_sec <= 0 else max(BASE_SPEED, clip_sec / room)
    return round(min(MAX_SPEED, speed), 2)


def build_dub_track(
    segments: list[Segment],
    voice: str,
    work_dir: Path,
    duration_sec: float,
    synthesize: Callable[[str, str, Path], Path] = edge_synthesize,
    on_line: Callable[[int, int], None] | None = None,
) -> tuple[Path, list[tuple[float, float]]]:
    """A WAV as long as the video with each translated line read at its time, and when voice is heard.

    Each line gets the time up to the next line's start; it is read at speed_for (MAX_SPEED at most)
    and then cut there, so two lines never talk over each other."""
    work_dir.mkdir(parents=True, exist_ok=True)
    lines = sorted((s for s in segments if s.th_text.strip()), key=lambda s: s.start_sec)
    track = np.zeros(int(duration_sec * SAMPLE_RATE) + 1, dtype=np.int32)
    spoken: list[tuple[float, float]] = []
    for i, seg in enumerate(lines):
        if on_line is not None:
            on_line(i + 1, len(lines))
        start = max(0.0, seg.start_sec)
        limit = lines[i + 1].start_sec if i + 1 < len(lines) else min(duration_sec, seg.end_sec + _TAIL)
        slot = max(0.0, min(limit, duration_sec) - start)
        if slot < 0.2:
            continue
        clip = synthesize(seg.th_text.strip(), voice, work_dir / f"line_{seg.index:04d}.mp3")
        samples = _decode(clip, speed_for(_duration(clip), slot), slot)
        at = int(start * SAMPLE_RATE)
        samples = samples[: max(0, len(track) - at)]
        track[at : at + len(samples)] += samples
        if len(samples):
            spoken.append((start, start + len(samples) / SAMPLE_RATE))
    out = work_dir / "dub.wav"
    with wave.open(str(out), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SAMPLE_RATE)
        wav.writeframes(np.clip(track, -32768, 32767).astype(np.int16).tobytes())
    return out, merge_ranges(spoken)


def merge_ranges(ranges: list[tuple[float, float]], gap: float = _MERGE_GAP) -> list[tuple[float, float]]:
    merged: list[tuple[float, float]] = []
    for start, end in sorted(ranges):
        if merged and start - merged[-1][1] < gap:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


DUCK_FADE_SEC = 0.3


def duck_filter(ranges: list[tuple[float, float]], volume: float = DUCK_VOLUME, fade: float = DUCK_FADE_SEC) -> str:
    """An FFmpeg volume filter that lowers the original sound while a dubbed line is heard: it slides down
    over the fade before the line and back up over the fade after it, instead of dropping at once."""
    if not ranges:
        return "anull"
    # Each line's share of the dip: 0 outside, rising to 1 over the fade before it, falling after it.
    dips = "+".join(f"clip((t-{a - fade:.3f})/{fade},0,1)*clip(({b + fade:.3f}-t)/{fade},0,1)" for a, b in ranges)
    return f"volume='1-{1 - volume:.3f}*min(1,{dips})':eval=frame"
