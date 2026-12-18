import shutil
import subprocess

import pytest

from backend.pipeline.video import _probe_video_dimensions, pad_to_landscape

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")


def test_portrait_becomes_16_9_with_audio(tmp_path):
    src = tmp_path / "p.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=360x640:r=25:d=2",
                    "-f", "lavfi", "-i", "sine=d=2", "-c:v", "libx264", "-c:a", "aac", "-shortest", str(src)],
                   check=True)
    out = pad_to_landscape(src, tmp_path / "out.mp4")
    assert _probe_video_dimensions(out) == (1280, 720)
    streams = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0",
                              str(out)], capture_output=True, text=True, check=True).stdout.split()
    assert "audio" in streams
