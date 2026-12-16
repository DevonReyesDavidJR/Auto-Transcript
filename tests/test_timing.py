import pytest

from backend.models import Segment
from backend.pipeline.timing import (
    MAX_ATEMPO,
    SegmentAudioPlacement,
    annotate_estimated_overflow,
    build_alignment_plan,
    compute_available_slot,
    estimate_thai_duration_sec,
)


def test_alignment_borrows_silence_and_caps_atempo_at_1_30():
    segs = [
        Segment(index=0, start_sec=0.0, end_sec=2.0, zh_text="你好", th_text="สวัสดีครับ"),
        Segment(index=1, start_sec=3.0, end_sec=5.0, zh_text="再见", th_text="ลาก่อน"),
    ]
    # Segment 0 actual TTS is 3.2s; slot = 2.0 + 0.85 (leaving 0.15s gap) = 2.85s -> atempo ~ 1.12 <= 1.30
    plan = build_alignment_plan(segs, actual_durations_sec=[3.2, 1.8], video_duration_sec=6.0)
    assert plan[0].overflow is False
    assert 1.0 < plan[0].atempo <= MAX_ATEMPO
    assert plan[0].target_end_sec <= 2.85 + 1e-3
    assert plan[1].overflow is False
    assert plan[1].atempo == 1.0


def test_alignment_flags_overflow_when_exceeding_1_30x_slot():
    segs = [
        Segment(index=0, start_sec=0.0, end_sec=2.0, zh_text="快", th_text="ประโยคภาษาไทยที่ยาวมากๆ"),
        Segment(index=1, start_sec=2.1, end_sec=4.0, zh_text="好", th_text="ดี"),
    ]
    # Available slot is ~2.0s; 4.0s TTS requires 2.0x > 1.30x -> must flag overflow
    plan = build_alignment_plan(segs, actual_durations_sec=[4.0, 1.5], video_duration_sec=5.0)
    assert plan[0].overflow is True
    assert plan[0].atempo == MAX_ATEMPO
    assert plan[1].overflow is False


def test_annotate_estimated_overflow_flags_long_thai_text():
    segs = [
        Segment(
            index=0,
            start_sec=0.0,
            end_sec=1.0,
            zh_text="走",
            th_text="นี่คือข้อความภาษาไทยที่ยาวเกินไปมากสำหรับหนึ่งวินาที",
        ),
    ]
    annotated = annotate_estimated_overflow(segs, video_duration_sec=1.2)
    assert annotated[0].estimated_overflow is True
    assert annotated[0].max_recommended_chars > 0


def test_estimate_thai_duration_ignores_combining_marks_and_empty_text():
    assert estimate_thai_duration_sec("") == 0.0
    assert estimate_thai_duration_sec("   \n\t ") == 0.0
    # "ก" vs "ก็" vs "กิ้" all have 1 base char
    assert estimate_thai_duration_sec("ก") == pytest.approx(estimate_thai_duration_sec("กิ้"))
    assert estimate_thai_duration_sec("ก" * 13) == pytest.approx(1.0)


def test_last_segment_borrows_silence_up_to_video_duration():
    segs = [
        Segment(index=0, start_sec=0.0, end_sec=1.5, zh_text="一", th_text="หนึ่ง"),
        Segment(index=1, start_sec=2.0, end_sec=3.0, zh_text="二", th_text="สองสามสี่"),
    ]
    # Last segment own duration is 1.0s, but video ends at 4.5s -> slot = 2.5s
    assert compute_available_slot(segs, 1, video_duration_sec=4.5) == pytest.approx(2.5)
    # 3.0s TTS fits inside 2.5s slot at atempo = 1.2 <= 1.30
    plan = build_alignment_plan(segs, actual_durations_sec=[1.2, 3.0], video_duration_sec=4.5)
    assert plan[1] == SegmentAudioPlacement(
        index=1,
        target_start_sec=2.0,
        target_end_sec=pytest.approx(4.5),
        atempo=pytest.approx(1.2),
        overflow=False,
    )


def test_empty_text_and_zero_or_tiny_slots():
    segs = [
        Segment(index=0, start_sec=1.0, end_sec=1.0, zh_text="", th_text=""),
        Segment(index=1, start_sec=1.05, end_sec=1.05, zh_text="啊", th_text="อ๊ะ"),
    ]
    # Gap after seg 0 is 0.05s (< 0.15s) -> slot = 0.0s; video_duration_sec = 1.05 -> seg 1 slot = 0.0s
    assert compute_available_slot(segs, 0, video_duration_sec=1.05) == 0.0
    assert compute_available_slot(segs, 1, video_duration_sec=1.05) == 0.0

    annotated = annotate_estimated_overflow(segs, video_duration_sec=1.05)
    assert annotated[0].estimated_overflow is False
    assert annotated[0].max_recommended_chars == 0
    assert annotated[1].estimated_overflow is True
    assert annotated[1].max_recommended_chars == 0

    plan = build_alignment_plan(segs, actual_durations_sec=[0.0, 0.4], video_duration_sec=1.05)
    assert plan[0].overflow is False
    assert plan[0].atempo == 1.0
    assert plan[0].target_start_sec == 1.0
    assert plan[0].target_end_sec == 1.0

    assert plan[1].overflow is True
    assert plan[1].atempo == MAX_ATEMPO
    assert plan[1].target_start_sec == 1.05
    assert plan[1].target_end_sec > 1.05


def test_empty_segments_and_length_mismatch():
    assert annotate_estimated_overflow([], video_duration_sec=5.0) == []
    assert build_alignment_plan([], actual_durations_sec=[], video_duration_sec=5.0) == []

    segs = [Segment(index=0, start_sec=0.0, end_sec=1.0, zh_text="你好", th_text="สวัสดี")]
    with pytest.raises(ValueError, match="length"):
        build_alignment_plan(segs, actual_durations_sec=[], video_duration_sec=2.0)
