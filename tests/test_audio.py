import subprocess
import wave
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from backend.pipeline.audio import (
    build_ducking_volume_expr,
    mix_dubbed_audio,
    probe_audio_duration,
    separate_vocals_demucs,
)
from backend.pipeline.timing import SegmentAudioPlacement


def test_ducking_expr_only_ducks_during_speech_intervals():
    expr = build_ducking_volume_expr([(1.0, 2.5), (4.0, 5.0)], duck_db=-12.0, ramp_sec=0.15)
    assert "between(t," in expr
    assert "1.000" in expr and "2.500" in expr
    assert "4.000" in expr and "5.000" in expr


def test_ducking_expr_empty_intervals_returns_unity():
    assert build_ducking_volume_expr([], duck_db=-12.0, ramp_sec=0.15) == "1.0"
    assert build_ducking_volume_expr([(2.0, 1.0)], duck_db=-12.0, ramp_sec=0.15) == "1.0"


def test_ducking_expr_merges_overlapping_and_close_intervals():
    # (1.0, 2.0) and (2.1, 3.0) are closer than 2*ramp_sec (0.30s) -> merged to (1.0, 3.0)
    # (2.5, 3.5) overlaps -> merged to (1.0, 3.5)
    # (5.0, 6.0) is separate (gap 1.5s > 0.30s)
    expr = build_ducking_volume_expr(
        [(2.5, 3.5), (1.0, 2.0), (5.0, 6.0), (2.1, 3.0)],
        duck_db=-12.0,
        ramp_sec=0.15,
    )
    assert expr.count("between(t,") == 2
    assert "between(t,1.000,3.500)" in expr
    assert "between(t,5.000,6.000)" in expr


def test_ducking_expr_avoids_submillisecond_division_by_zero():
    expr_near_zero = build_ducking_volume_expr([(0.0004, 1.5)], duck_db=-12.0, ramp_sec=0.15)
    assert "/0.000" not in expr_near_zero
    assert "between(t,0.000,1.500)" in expr_near_zero

    expr_tiny_ramp = build_ducking_volume_expr([(1.0, 2.0)], duck_db=-12.0, ramp_sec=0.0004)
    assert "/0.000" not in expr_tiny_ramp
    assert "between(t,1.000,2.000)" in expr_tiny_ramp


def test_mix_dubbed_audio_with_real_ffmpeg(tmp_path: Path):
    bgm = tmp_path / "no_vocals.wav"
    tts = tmp_path / "seg0.wav"
    out = tmp_path / "mixed.m4a"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=4", str(bgm)],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=880:duration=1.5", str(tts)],
        check=True,
        capture_output=True,
    )

    placement = SegmentAudioPlacement(
        index=0, target_start_sec=1.0, target_end_sec=2.25, atempo=1.2, overflow=False
    )
    result = mix_dubbed_audio(bgm, [(tts, placement)], out, duck_db=-12.0)
    assert result.exists()
    dur = probe_audio_duration(result)
    assert 3.8 <= dur <= 4.3


def test_mix_dubbed_audio_empty_tts_clips(tmp_path: Path):
    bgm = tmp_path / "no_vocals.wav"
    out = tmp_path / "mixed_empty.m4a"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=3", str(bgm)],
        check=True,
        capture_output=True,
    )

    result = mix_dubbed_audio(bgm, [], out, duck_db=-12.0)
    assert result.exists()
    dur = probe_audio_duration(result)
    assert 2.8 <= dur <= 3.3


def test_mix_dubbed_audio_ducks_only_during_speech_window(tmp_path: Path):
    bgm = tmp_path / "no_vocals.wav"
    silent_tts = tmp_path / "silent_tts.wav"
    out = tmp_path / "mixed.wav"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=4", str(bgm)],
        check=True,
        capture_output=True,
    )
    # Silent TTS clip so we can directly measure BGM ducking during [1.5, 2.5] vs [0.2, 0.8] and [3.2, 3.8]
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo", "-t", "1.0", str(silent_tts)],
        check=True,
        capture_output=True,
    )

    placement = SegmentAudioPlacement(
        index=0, target_start_sec=1.5, target_end_sec=2.5, atempo=1.0, overflow=False
    )
    result = mix_dubbed_audio(bgm, [(silent_tts, placement)], out, duck_db=-12.0)
    assert result.exists()

    with wave.open(str(result), "rb") as wf:
        sr = wf.getframerate()
        nch = wf.getnchannels()
        raw = wf.readframes(wf.getnframes())
    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float64).reshape(-1, nch)

    def rms(start_s: float, end_s: float) -> float:
        sl = samples[int(start_s * sr) : int(end_s * sr)]
        return float(np.sqrt(np.mean(sl**2)))

    before_rms = rms(0.2, 0.8)
    ducked_rms = rms(1.7, 2.3)
    after_rms = rms(3.2, 3.8)

    # -12 dB is ~0.25x amplitude; allow generous tolerance for loudnorm
    assert ducked_rms < before_rms * 0.45
    assert ducked_rms < after_rms * 0.45
    assert abs(before_rms - after_rms) / max(before_rms, after_rms) < 0.2


def test_separate_vocals_demucs_falls_back_from_mps_to_cpu(tmp_path: Path):
    video = tmp_path / "input.mp4"
    video.write_bytes(b"fake")
    work_dir = tmp_path / "work"

    calls: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        calls.append(list(cmd))
        if cmd[0] == "ffmpeg":
            Path(cmd[-1]).write_bytes(b"RIFF")
            return MagicMock(returncode=0)
        if "-d" in cmd and "mps" in cmd:
            raise subprocess.CalledProcessError(1, cmd, stderr="MPS backend error")
        if "-d" in cmd and "cpu" in cmd:
            out_dir = Path(cmd[cmd.index("-o") + 1]) / "htdemucs" / "source_audio"
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / "vocals.wav").write_bytes(b"vocals")
            (out_dir / "no_vocals.wav").write_bytes(b"no_vocals")
            return MagicMock(returncode=0)
        raise AssertionError(f"Unexpected command: {cmd}")

    with patch("backend.pipeline.audio.subprocess.run", side_effect=fake_run):
        vocals, no_vocals = separate_vocals_demucs(video, work_dir)

    assert vocals.is_file() and vocals.name == "vocals.wav"
    assert no_vocals.is_file() and no_vocals.name == "no_vocals.wav"
    assert len(calls) == 3
    assert calls[0][0] == "ffmpeg"
    assert "-d" in calls[1] and "mps" in calls[1]
    assert "-d" in calls[2] and "cpu" in calls[2]


def test_probe_audio_duration_missing_file_raises(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        probe_audio_duration(tmp_path / "does_not_exist.wav")


def test_mix_dubbed_audio_chunked_for_long_videos(tmp_path: Path):
    bgm = tmp_path / "bgm.wav"
    tts = tmp_path / "clip.wav"
    out = tmp_path / "chunked.m4a"
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=20", str(bgm)], check=True, capture_output=True)
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=880:duration=0.2", str(tts)], check=True, capture_output=True)
    # 65 clips (> _AUDIO_MIX_CHUNK_SIZE=60) exercises the chunked sidechain path
    clips = [
        (tts, SegmentAudioPlacement(index=i, target_start_sec=i * 0.25, target_end_sec=i * 0.25 + 0.2, atempo=1.0, overflow=False))
        for i in range(65)
    ]
    result = mix_dubbed_audio(bgm, clips, out, duck_db=-12.0)
    assert result.exists()
    assert 19.0 <= probe_audio_duration(result) <= 21.0
