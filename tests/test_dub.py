import subprocess
import wave
from pathlib import Path

import numpy as np
import pytest

from backend.models import Segment
from backend.pipeline import dub


def _tone(path: Path, seconds: float) -> Path:
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"sine=frequency=300:duration={seconds}",
                    str(path)], check=True)
    return path


def _samples(path: Path) -> np.ndarray:
    with wave.open(str(path)) as w:
        assert w.getframerate() == dub.SAMPLE_RATE and w.getnchannels() == 1
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)


def test_a_long_reading_is_sped_up_a_little_never_slowed():
    assert dub.speed_for(2.0, 2.5) == 1.18  # fits: read at the base pace
    assert dub.speed_for(2.6, 2.08) == 1.3  # ends 0.08 s before the next line
    assert dub.speed_for(5.0, 2.0) == 1.52  # never faster
    assert dub.speed_for(1.0, 0.3) == 1.52 and dub.speed_for(2.0, 0) == 1.18


def test_lines_are_placed_at_their_time_and_never_run_into_the_next(tmp_path):
    readings = {"one": 1.0, "two": 4.0}  # "two" is far too long for its slot
    asked = []

    def synth(text, voice, dest):
        asked.append((text, voice))
        return _tone(dest, readings[text])

    segs = [Segment(index=0, start_sec=1.0, end_sec=2.0, zh_text="一", th_text="one"),
            Segment(index=1, start_sec=3.0, end_sec=4.0, zh_text="二", th_text="two"),
            Segment(index=2, start_sec=4.5, end_sec=5.0, zh_text="三", th_text=" "),  # nothing to say
            Segment(index=3, start_sec=6.0, end_sec=7.0, zh_text="四", th_text="")]
    track, spoken = dub.build_dub_track(segs, "v1", tmp_path, 8.0, synthesize=synth)
    samples = _samples(track)
    assert abs(len(samples) / dub.SAMPLE_RATE - 8.0) < 0.01
    assert asked == [("one", "v1"), ("two", "v1")]
    sound = lambda a, b: np.abs(samples[int(a * dub.SAMPLE_RATE):int(b * dub.SAMPLE_RATE)]).max()  # noqa: E731
    assert sound(0, 0.95) == 0 and sound(1.05, 1.9) > 1000
    # the last line has until its end + 1.5 s: 2.5 s for a 4 s reading, sped up to 1.3x and then cut
    assert sound(3.1, 5.4) > 1000 and sound(5.55, 8.0) == 0
    assert spoken[0][0] == 1.0 and abs(spoken[-1][1] - 5.5) < 0.05


def test_close_lines_keep_the_original_down_between_them():
    assert dub.merge_ranges([(3.5, 4), (1, 2), (2.2, 2.8)]) == [(1, 2.8), (3.5, 4)]
    assert dub.duck_filter([]) == "anull"


def test_the_original_sound_slides_down_and_back_up_around_a_line(tmp_path):
    import subprocess

    import numpy as np

    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=8000:cl=mono", "-t", "4",
         "-af", "volume=0,aeval=1," + dub.duck_filter([(1.5, 2.5)]), "-f", "f32le", "-"],
        check=True, capture_output=True).stdout
    gain = np.frombuffer(raw, dtype=np.float32)
    at = lambda sec: float(gain[int(sec * 8000)])
    assert at(0.5) == pytest.approx(1.0) and at(3.5) == pytest.approx(1.0)  # untouched away from the line
    assert at(2.0) == pytest.approx(dub.DUCK_VOLUME, abs=0.01)  # low while it is read
    assert 0.3 < at(1.35) < 0.9 and 0.3 < at(2.65) < 0.9  # halfway through each fade, not a jump


def test_a_voice_that_does_not_read_the_language_falls_back():
    assert dub.voice_for("th", "th-TH-NiwatNeural") == "th-TH-NiwatNeural"
    assert dub.voice_for("th", "en-US-GuyNeural") == "th-TH-PremwadeeNeural"
    assert dub.voice_for("en", "") == "en-US-AriaNeural"


def test_edge_voice_is_asked_for_the_line_and_retried(tmp_path, monkeypatch):
    import edge_tts

    calls = []

    class Communicate:
        def __init__(self, text, voice):
            calls.append((text, voice))

        async def save(self, path):
            if len(calls) == 1:
                raise ConnectionError("reset")
            _tone(Path(path), 0.5)

    monkeypatch.setattr(edge_tts, "Communicate", Communicate)
    out = dub.edge_synthesize("สวัสดี", "th-TH-NiwatNeural", tmp_path / "a.mp3")
    assert out.stat().st_size > 0 and calls == [("สวัสดี", "th-TH-NiwatNeural")] * 2


def test_no_internet_is_said_plainly(tmp_path, monkeypatch):
    import edge_tts
    import pytest

    class Communicate:
        def __init__(self, text, voice):
            pass

        async def save(self, path):
            raise ConnectionError("no route")

    monkeypatch.setattr(edge_tts, "Communicate", Communicate)
    with pytest.raises(dub.DubError, match="cần mạng"):
        dub.edge_synthesize("hi", "en-US-AriaNeural", tmp_path / "a.mp3")
