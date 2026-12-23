import subprocess
from pathlib import Path

from PIL import Image
import pytest

from backend.config import resolve_thai_font
from backend.models import CaptionBox, Segment
from backend.pipeline.screen_text import compose_blur_masks
from backend.pipeline.subtitles import render_subtitle_png, wrap_thai_text
from backend.pipeline.video import extract_preview_frame, render_shorts_video


def _make_test_media(tmp_path: Path, size: str = "540x960") -> Path:
    raw_vid = tmp_path / "raw.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"testsrc=size={size}:rate=30:duration=2",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=2",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(raw_vid),
        ],
        check=True,
        capture_output=True,
    )
    return raw_vid


def _blur(tmp_path: Path, x: float, y: float, w: float, h: float, size=(540, 960)):
    box = CaptionBox(start_sec=0, end_sec=2, x_pct=x, y_pct=y, w_pct=w, h_pct=h)
    return compose_blur_masks([box], *size, tmp_path)


def test_wrap_thai_text_breaks_on_word_boundaries():
    text = "วันนี้เราจะมาดูคลิปยอดฮิตจากโต่วอินที่มีคนกดหัวใจเกินแสนครั้งเลยทีเดียว"
    lines = wrap_thai_text(text, max_chars_per_line=22)
    assert len(lines) >= 2
    assert "".join(lines).replace(" ", "") == text.replace(" ", "")


def test_render_subtitle_png_has_headroom_for_thai_tone_marks(tmp_path: Path):
    png_path = tmp_path / "sub.png"
    render_subtitle_png(
        "กี้ปึ้ดน้ำผึ้งชั้นดี",
        png_path,
        frame_width=1080,
        font_path=resolve_thai_font(),
        font_size=52,
    )
    img = Image.open(png_path)
    assert img.mode == "RGBA"
    assert img.width <= 1080 and img.height > 60
    # Top row should be transparent padding (tone marks never clipped at y=0)
    top_alpha = [img.getpixel((x, 0))[3] for x in range(img.width)]
    assert max(top_alpha) == 0


def test_render_shorts_video_applies_blur_and_overlay(tmp_path: Path):
    raw_vid = _make_test_media(tmp_path)
    out_mp4 = tmp_path / "final.mp4"
    sub_png = tmp_path / "sub0.png"

    w, h = extract_preview_frame(raw_vid, tmp_path / "preview.jpg", at_sec=0.5)
    assert (w, h) == (540, 960)

    render_subtitle_png(
        "ทดสอบซับไทย",
        sub_png,
        frame_width=w,
        font_path=resolve_thai_font(),
        font_size=32,
    )
    segs = [Segment(index=0, start_sec=0.2, end_sec=1.8, zh_text="测试", th_text="ทดสอบซับไทย")]

    result = render_shorts_video(
        raw_video=raw_vid,
        segments=segs,
        subtitle_pngs=[(sub_png, 0.2, 1.8)],
        blur_masks=_blur(tmp_path, 0.05, 0.72, 0.90, 0.14),
        output_mp4=out_mp4,
    )
    assert result.exists() and result.stat().st_size > 1000
    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "a:0",
            "-show_entries",
            "stream=codec_type",
            "-of",
            "csv=p=0",
            str(result),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    assert probe.stdout.strip() == "audio"


def test_render_shorts_video_with_blur_disabled(tmp_path: Path):
    raw_vid = _make_test_media(tmp_path)
    out_mp4 = tmp_path / "no_blur.mp4"
    sub_png = tmp_path / "sub0.png"

    render_subtitle_png(
        "ไม่มีเบลอ",
        sub_png,
        frame_width=540,
        font_path=resolve_thai_font(),
        font_size=32,
    )
    segs = [Segment(index=0, start_sec=0.2, end_sec=1.5, zh_text="无模糊", th_text="ไม่มีเบลอ")]

    result = render_shorts_video(
        raw_video=raw_vid,
        segments=segs,
        subtitle_pngs=[(sub_png, 0.2, 1.5)],
        output_mp4=out_mp4,
    )
    assert result.exists() and result.stat().st_size > 1000


def test_render_shorts_video_with_empty_subtitle_pngs(tmp_path: Path):
    raw_vid = _make_test_media(tmp_path)

    out_with_blur = tmp_path / "blur_only.mp4"
    result_blur = render_shorts_video(
        raw_video=raw_vid,
        segments=[],
        subtitle_pngs=[],
        blur_masks=_blur(tmp_path, 0.1, 0.7, 0.8, 0.15),
        output_mp4=out_with_blur,
    )
    assert result_blur.exists() and result_blur.stat().st_size > 1000

    out_plain = tmp_path / "plain.mp4"
    result_plain = render_shorts_video(
        raw_video=raw_vid,
        segments=[],
        subtitle_pngs=[],
        output_mp4=out_plain,
    )
    assert result_plain.exists() and result_plain.stat().st_size > 1000


def test_render_shorts_video_boxblur_small_and_multiple_of_four_boxes(tmp_path: Path):
    raw_vid = _make_test_media(tmp_path)

    # h_pct=0.05 on 540x960 -> bh=48 (multiple of 4 <= 72), previously crashed yuv420p boxblur
    out_48 = tmp_path / "blur_bh48.mp4"
    result_48 = render_shorts_video(
        raw_video=raw_vid,
        segments=[],
        subtitle_pngs=[],
        blur_masks=_blur(tmp_path, 0.1, 0.8, 0.8, 0.05),
        output_mp4=out_48,
    )
    assert result_48.exists() and result_48.stat().st_size > 1000

    # Tiny box (w_pct=0.01, h_pct=0.01) -> clamped to 6x6 with radius=1
    out_tiny = tmp_path / "blur_tiny.mp4"
    result_tiny = render_shorts_video(
        raw_video=raw_vid,
        segments=[],
        subtitle_pngs=[],
        blur_masks=_blur(tmp_path, 0.5, 0.5, 0.01, 0.01),
        output_mp4=out_tiny,
    )
    assert result_tiny.exists() and result_tiny.stat().st_size > 1000


def test_render_fills_landscape_to_9_16(tmp_path: Path):
    raw_vid = tmp_path / "landscape.mp4"
    out_mp4 = tmp_path / "landscape_out.mp4"
    sub_png = tmp_path / "sub0.png"

    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc=size=960x540:rate=30:duration=1", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(raw_vid)],
        check=True,
        capture_output=True,
    )
    render_subtitle_png("ซับไทยสำหรับวิดีโอแนวนอน 16:9", sub_png, frame_width=960, font_path=resolve_thai_font(), font_size=28)
    segs = [Segment(index=0, start_sec=0.1, end_sec=0.9, zh_text="横屏测试", th_text="ซับไทยสำหรับวิดีโอแนวนอน 16:9")]

    result = render_shorts_video(
        raw_video=raw_vid,
        segments=segs,
        subtitle_pngs=[(sub_png, 0.1, 0.9)],
        blur_masks=_blur(tmp_path, 0.10, 0.80, 0.80, 0.14, size=(960, 540)),
        output_mp4=out_mp4,
    )
    assert result.exists() and result.stat().st_size > 1000
    w, h = extract_preview_frame(result, tmp_path / "out_frame.jpg", at_sec=0.5)
    assert (w, h) == (540, 960)
    with Image.open(tmp_path / "out_frame.jpg") as img:
        assert sum(img.convert("RGB").getpixel((270, 20))) > 60, "top band should be blurred video, not black"

    # 1080p: upscaled to 1920x1080, then filled into a 1080x1920 canvas.
    out_1080 = tmp_path / "landscape_1080.mp4"
    result_1080 = render_shorts_video(
        raw_video=raw_vid,
        segments=segs,
        subtitle_pngs=[(sub_png, 0.1, 0.9)],
        output_mp4=out_1080,
        output_resolution="1080p",
    )
    assert result_1080.exists() and result_1080.stat().st_size > 1000
    w1080, h1080 = extract_preview_frame(result_1080, tmp_path / "out_1080.jpg", at_sec=0.5)
    assert (w1080, h1080) == (1080, 1920)


def test_portrait_canvas():
    from backend.pipeline.video import portrait_canvas
    assert portrait_canvas(1080, 1920) is None
    assert portrait_canvas(720, 1280) is None
    assert portrait_canvas(1920, 1080) == (1080, 1920)
    assert portrait_canvas(1080, 1080) == (1080, 1920)
    assert portrait_canvas(1080, 2340) == (1080, 1920)


def test_text_bands():
    from backend.pipeline.video import text_bands
    assert text_bands(1080, 1920) is None
    assert text_bands(1080, 2340) is None  # bars at the sides, no room above or below
    assert text_bands(1080, 1440) is None  # 3:4 bands are too thin to hold the text
    assert text_bands(2880, 2160) == (2160, 3840, 1110)
    w, h, band = text_bands(1920, 1080)
    assert (w, h) == (1080, 1920) and 650 < band < 660


def test_render_removes_partial_and_skips_retry_when_disk_is_full(tmp_path: Path, monkeypatch):
    raw_vid = _make_test_media(tmp_path)
    out = tmp_path / "out.mp4"
    calls = []

    def full_disk(cmd, **kwargs):
        calls.append(cmd)
        out.write_bytes(b"partial")
        raise subprocess.CalledProcessError(228, cmd)

    monkeypatch.setattr("backend.pipeline.video._probe_video_dimensions", lambda p: (540, 960))
    monkeypatch.setattr("backend.pipeline.video.subprocess.run", full_disk)
    with pytest.raises(subprocess.CalledProcessError):
        render_shorts_video(raw_vid, [], [], out)
    assert len(calls) == 1
    assert not out.exists()


def test_blur_mask_covers_the_caption_and_fades_out_softly(tmp_path: Path):
    [(mask, _, _)] = _blur(tmp_path, 0.3, 0.7, 0.4, 0.06, size=(1080, 1920))
    with Image.open(mask) as img:
        column = [img.getpixel((540, y))[3] for y in range(1920)]
    top, bottom = round(0.7 * 1920), round(0.76 * 1920)
    assert min(column[top:bottom]) > 215
    assert column[top - 60] == 0 and column[bottom + 60] == 0  # hugs the text
    assert max(abs(a - b) for a, b in zip(column, column[1:])) < 12  # no visible edge


def _encoding(tmp_path, monkeypatch, missing=(), system="Windows", fail_all=False):
    from backend.pipeline import video

    monkeypatch.setattr(video, "_MISSING", set())
    monkeypatch.setattr("backend.pipeline.video.platform.system", lambda: system)
    monkeypatch.setattr("backend.pipeline.video._probe_video_dimensions", lambda p: (540, 960))
    raw_vid = _make_test_media(tmp_path)
    out = tmp_path / "out.mp4"
    codecs = []

    def run(cmd, **kwargs):
        codec = cmd[cmd.index("-c:v") + 1]
        codecs.append(codec)
        out.write_bytes(b"partial")
        if fail_all or codec in missing:
            raise subprocess.CalledProcessError(1, cmd, stderr=f"{codec} not available")
        out.write_bytes(b"ok")

    monkeypatch.setattr("backend.pipeline.video.subprocess.run", run)
    return lambda: render_shorts_video(raw_vid, [], [], out), codecs, out


def test_windows_tries_nvidia_intel_then_amd_encoders_before_the_cpu(tmp_path: Path, monkeypatch):
    render, codecs, _ = _encoding(tmp_path, monkeypatch, missing={"h264_nvenc", "h264_qsv"})
    render()
    assert codecs == ["h264_nvenc", "h264_qsv", "h264_amf"]  # an AMD card
    codecs.clear()
    render()
    assert codecs == ["h264_amf"]  # what this machine lacks is not tried again


def test_a_pc_with_no_hardware_encoder_falls_back_to_the_cpu(tmp_path: Path, monkeypatch):
    render, codecs, _ = _encoding(tmp_path, monkeypatch, missing={"h264_nvenc", "h264_qsv", "h264_amf"})
    render()
    assert codecs == ["h264_nvenc", "h264_qsv", "h264_amf", "libx264"]


def test_a_job_that_fails_on_every_encoder_marks_none_missing(tmp_path: Path, monkeypatch):
    from backend.pipeline import video

    render, codecs, out = _encoding(tmp_path, monkeypatch, fail_all=True)
    with pytest.raises(subprocess.CalledProcessError):
        render()
    assert video._MISSING == set() and not out.exists()  # no partial left behind


def test_mac_exports_on_videotoolbox(tmp_path: Path, monkeypatch):
    render, codecs, _ = _encoding(tmp_path, monkeypatch, system="Darwin")
    render()
    assert codecs == ["h264_videotoolbox"]


def test_intel_and_amd_encoders_get_their_own_pixel_format():
    from backend.pipeline.video import _video_codec_args

    for encoder in ("h264_qsv", "h264_amf"):
        args = _video_codec_args(1080, 1920, encoder)
        assert args[1] == encoder and args[args.index("-pix_fmt") + 1] == "nv12" and "10M" in args


def test_caption_blur_is_light_just_enough_to_hide_the_chinese():
    from backend.pipeline.video import caption_blur
    # 1080x1920: radius 18 applied twice (was 27 three times), never wider than the blurred patch allows
    # Blurred at a quarter of the size, then scaled back: the same look as radius 18 at full size, ~3x faster.
    assert caption_blur(1080, 1920, 600, 200) == "scale=150:50,boxblur=5:2,scale=600:200:flags=bicubic"
    # A patch too small to shrink is blurred as it is.
    assert caption_blur(1080, 1920, 20, 20) == "boxblur=4:2"
    # A thin strip: the radius never exceeds what the small copy allows.
    assert caption_blur(1080, 1920, 1080, 64) == "scale=270:16,boxblur=3:2,scale=1080:64:flags=bicubic"


def test_upscale_sharpens_before_scaling(tmp_path, monkeypatch):
    raw_vid = tmp_path / "raw.mp4"
    raw_vid.write_bytes(b"x")
    seen = []
    monkeypatch.setattr("backend.pipeline.video._probe_video_dimensions", lambda p: (720, 1280))
    monkeypatch.setattr("backend.pipeline.video.platform.system", lambda: "Linux")
    monkeypatch.setattr("backend.pipeline.video.subprocess.run", lambda cmd, **k: seen.append(cmd))
    render_shorts_video(raw_vid, [], [], tmp_path / "out.mp4", output_resolution="1080p")
    graph = seen[0][seen[0].index("-filter_complex") + 1]
    # Sharpening the small source then scaling costs half of sharpening the upscaled frame.
    assert "[0:v]unsharp=3:3:0.6:3:3:0.0,scale=1080:1920:flags=lanczos[vscaled]" in graph


def test_full_size_overlays_are_used_as_they_are(tmp_path):
    from backend.pipeline.video import _build_subtitle_concat_file
    full = tmp_path / "mask.png"
    Image.new("RGBA", (64, 32), (255, 255, 255, 128)).save(full)
    small = tmp_path / "sub.png"
    Image.new("RGBA", (40, 32), (255, 255, 255, 255)).save(small)
    staging = tmp_path / "staging"
    staging.mkdir()
    manifest = _build_subtitle_concat_file([(full, 0.0, 1.0), (small, 1.0, 2.0)], 64, staging).read_text()
    # A PNG already the stream's size is not decoded and saved again (seconds on a 1080x1920 mask).
    assert str(full.resolve()) in manifest
    assert "sub_pad_0000.png" not in manifest
    assert "sub_pad_0001.png" in manifest


def test_blur_mask_hugs_the_text():
    from backend.pipeline import screen_text
    assert screen_text._BLUR_SOFTNESS <= 0.01


def test_a_landscape_film_kept_in_its_own_frame_stays_16_9(tmp_path: Path):
    raw_vid = _make_test_media(tmp_path, "640x360")
    sub_png = tmp_path / "sub0.png"
    render_subtitle_png("Don't go", sub_png, frame_width=640, font_path=resolve_thai_font(), font_size=28)
    out = render_shorts_video(raw_video=raw_vid, segments=[], subtitle_pngs=[(sub_png, 0.2, 1.8)],
                              output_mp4=tmp_path / "film.mp4", vertical=False)
    size = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                           "stream=width,height", "-of", "csv=p=0", str(out)],
                          check=True, capture_output=True, text=True).stdout.strip()
    assert size == "640,360"


def _loudness(path: Path, start: float, end: float) -> float:
    out = subprocess.run(["ffmpeg", "-v", "info", "-ss", str(start), "-t", str(end - start), "-i", str(path),
                          "-af", "volumedetect", "-vn", "-f", "null", "-"], capture_output=True, text=True).stderr
    return float(out.split("mean_volume:")[1].split("dB")[0])


def test_a_dubbed_export_lowers_the_original_while_a_line_is_read(tmp_path: Path):
    import wave

    raw_vid = _make_test_media(tmp_path, "640x360")
    silent = tmp_path / "dub.wav"  # a silent dub: what is heard is only the ducked original
    with wave.open(str(silent), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(24000)
        w.writeframes(b"\0\0" * 48000)
    out = render_shorts_video(raw_video=raw_vid, segments=[], subtitle_pngs=[], output_mp4=tmp_path / "dub.mp4",
                              vertical=False, dub_track=silent, duck_ranges=[(0.8, 1.6)])
    assert _loudness(out, 0.1, 0.7) - _loudness(out, 0.9, 1.5) > 12


def test_glass_card_darkens_and_blurs_only_the_picture_behind_the_subtitle(tmp_path: Path):
    import numpy as np

    from backend.pipeline.subtitles import glass_card

    raw_vid = _make_test_media(tmp_path)
    sub_png = tmp_path / "sub0.png"
    render_subtitle_png("ทดสอบ", sub_png, frame_width=540, font_path=resolve_thai_font(), font_size=32,
                        color="#FFFFFF")
    mask = glass_card(sub_png, tmp_path / "glass0.png", opacity=60, font_size=32)
    with Image.open(sub_png) as card, Image.open(mask) as shape:
        assert card.size == shape.size
        cw, ch = card.size
        assert card.getpixel((cw // 2, 3))[3] == round(60 * 2.55)  # the card's own darkness at its top edge
        assert shape.getpixel((cw // 2, ch // 2)) == (255, 255, 255, 255) and shape.getpixel((0, 0))[3] < 255

    def frame(out: Path, **glass) -> np.ndarray:
        render_shorts_video(raw_video=raw_vid, segments=[], subtitle_pngs=[(sub_png, 0.0, 2.0)],
                            output_mp4=out, vertical=False, sub_y_pct=0.7, **glass)
        still = tmp_path / f"{out.stem}.png"
        subprocess.run(["ffmpeg", "-y", "-ss", "1", "-i", str(out), "-frames:v", "1", str(still)],
                       check=True, capture_output=True)
        return np.asarray(Image.open(still).convert("L"), dtype=np.float32)

    plain = frame(tmp_path / "plain.mp4")
    frosted = frame(tmp_path / "frosted.mp4", glass_masks=[(mask, 0.0, 2.0)], glass_blur=40)
    bottom, left = round(960 * 0.7), (540 - cw) // 2
    # A strip of the card's padding, above the text: the picture there is blurred under the card.
    pad = (slice(bottom - ch + 3, bottom - ch + 9), slice(left + 20, left + cw - 20))
    # The sharp stripe edge behind it is spread out: no big jump from one pixel to the next.
    assert np.abs(np.diff(frosted[pad], axis=1)).max() < 0.25 * np.abs(np.diff(plain[pad], axis=1)).max()
    # Away from the card nothing changes.
    assert np.abs(frosted[:300] - plain[:300]).mean() < 2.0
