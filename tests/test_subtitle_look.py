"""Subtitle look: the original caption's colour, the Thai of a caption in its place, Thai-only
translations and balanced line breaks."""
import io

import numpy as np
from PIL import Image, ImageDraw, ImageFont
import pytest

from backend.config import SUBTITLE_FONT
from backend.models import CaptionBox, Segment
from backend.pipeline.orchestrator import _caption_note
from backend.pipeline.screen_text import caption_color, text_color
from backend.pipeline.subtitles import balanced_thai_lines, outline_for
from backend.providers.ai.translate import _retranslate_untranslated


def _caption_frame(fill, stroke, stroke_width, background) -> tuple[np.ndarray, tuple[int, int, int, int]]:
    """A JPEG-compressed frame with one outlined caption over the background, and the caption's box."""
    img = Image.fromarray(background)
    draw = ImageDraw.Draw(img)
    font = ImageFont.truetype(str(SUBTITLE_FONT), 44)
    text = "ภาษาไทยชัดเจนมาก"
    draw.text((40, 90), text, font=font, fill=fill, stroke_width=stroke_width, stroke_fill=stroke)
    box = draw.textbbox((40, 90), text, font=font, stroke_width=stroke_width)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=80)
    return np.asarray(Image.open(buf).convert("RGB")), box


_NOISE = np.random.default_rng(0).integers(0, 255, (240, 640, 3), dtype=np.uint8)


@pytest.mark.parametrize(
    ("fill", "stroke", "width", "background", "expected"),
    [
        ((255, 255, 255), (0, 0, 0), 3, _NOISE, "#FFFFFF"),
        ((0, 0, 0), (255, 255, 255), 3, _NOISE, "#000000"),
        ((255, 255, 255), None, 0, np.full((240, 640, 3), 30, np.uint8), "#FFFFFF"),
    ],
)
def test_text_color_reads_the_fill_not_the_outline(fill, stroke, width, background, expected):
    rgb, box = _caption_frame(fill, stroke, width, background)
    assert text_color(rgb, *box) == expected


def test_text_color_reads_a_coloured_fill_with_a_thick_outline():
    rgb, box = _caption_frame((255, 221, 0), (0, 0, 0), 6, _NOISE)
    r, g, b = (int(text_color(rgb, *box)[i:i + 2], 16) for i in (1, 3, 5))
    assert r > 230 and 200 < g < 240 and b < 40


def test_text_color_ignores_a_white_cup_behind_a_yellow_caption():
    background = np.full((240, 640, 3), 200, np.uint8)
    background[60:200, 300:420] = 255  # the cup reaches into the caption's box
    rgb, box = _caption_frame((247, 233, 17), (0, 0, 0), 4, background)
    assert text_color(rgb, *box).startswith("#F")
    assert text_color(rgb, *box) not in ("#FFFFFF", "#000000")


def _box(start, end, color, y=0.19):
    return CaptionBox(start_sec=start, end_sec=end, x_pct=0.3, y_pct=y, w_pct=0.4, h_pct=0.06, color=color)


def test_caption_color_is_the_colour_seen_longest():
    boxes = [_box(0, 6, "#F7E912"), _box(6, 7, "#000000"), _box(7, 12, "#F5EA11"), _box(12, 13, "")]
    assert caption_color(boxes) in ("#F7E912", "#F5EA11")
    assert caption_color([_box(0, 1, "")]) == ""


def test_unspoken_caption_high_in_the_picture_is_redrawn_in_place():
    note = _caption_note(1.0, 3.0, "蒜末小米辣", [_box(0.5, 3.5, "#F7E912")])
    assert note.kind == "caption"
    assert note.y_pct == pytest.approx(0.22)
    assert note.color == "#F7E912"


def test_unspoken_caption_low_in_the_picture_stays_a_note():
    note = _caption_note(1.0, 3.0, "蒜末小米辣", [_box(0.5, 3.5, "#F7E912", y=0.8)])
    assert note.kind == "note"


def test_outline_contrasts_with_the_fill():
    assert outline_for("#FFE600") == "#000000"
    assert outline_for("#1A1A80") == "#FFFFFF"


def test_lines_are_balanced_and_break_between_clauses():
    width = lambda t: 20.0 * len(t)  # noqa: E731
    assert balanced_thai_lines("วันนี้มาทำปลาผัดกระเทียมกัน เนื้อปลานุ่มละลายในปาก", width, 600) == [
        "วันนี้มาทำปลาผัดกระเทียมกัน",
        "เนื้อปลานุ่มละลายในปาก",
    ]
    lines = balanced_thai_lines("ไม่ต้องคิดเยอะทำตามนี้ได้เลยนะ", width, 400)
    assert len(lines) == 2 and min(map(len, lines)) >= 0.35 * sum(map(len, lines))


def _seg(i, zh, th=""):
    return Segment(index=i, start_sec=i, end_sec=i + 1, zh_text=zh, th_text=th)


def test_lines_left_in_chinese_or_english_are_asked_again_then_dropped(monkeypatch):
    results = [_seg(0, "加入鱼片", "ใส่ปลา"), _seg(1, "切好的蒜末", "切好的蒜末和小米辣"), _seg(2, "水开", "waited for the water")]
    asked = []

    def call_batch(batch):
        asked.append([s.index for s in batch])
        return '[{"index": 1, "th_text": "กระเทียมสับ"}, {"index": 2, "th_text": "the water boils"}]'

    def google_fails(self, segments):
        raise RuntimeError("offline")

    monkeypatch.setattr("backend.providers.ai.translate.FreeGoogleTranslator.translate_segments", google_fails)
    out = _retranslate_untranslated(results, call_batch)
    assert asked == [[1, 2]]
    assert [s.th_text for s in out] == ["ใส่ปลา", "กระเทียมสับ", ""]


def test_a_stray_english_word_in_thai_is_retranslated_or_kept(monkeypatch):
    results = [_seg(0, "翻炒入味", "ผัดให้เข้าflavor"), _seg(1, "炸至金黄", "ทอดจนเป็นสีทองcrispy"),
               _seg(2, "加入500ml水", "เติมน้ำ 500ml"), _seg(3, "KFC同款", "สูตรเดียวกับ KFC")]

    def call_batch(batch):
        assert [s.index for s in batch] == [0, 1]
        return '[{"index": 0, "th_text": "ผัดให้เข้าเนื้อ"}, {"index": 1, "th_text": "ทอดจนกรอบ golden"}]'

    def google_fails(self, segments):
        raise RuntimeError("offline")

    monkeypatch.setattr("backend.providers.ai.translate.FreeGoogleTranslator.translate_segments", google_fails)
    out = _retranslate_untranslated(results, call_batch)
    assert [s.th_text for s in out] == ["ผัดให้เข้าเนื้อ", "ทอดจนเป็นสีทองcrispy", "เติมน้ำ 500ml", "สูตรเดียวกับ KFC"]
