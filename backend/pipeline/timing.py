from dataclasses import dataclass
import re

from backend.models import Segment

MAX_ATEMPO = 1.30
THAI_CHARS_PER_SEC = 13.0
MIN_GAP_SEC = 0.15

_THAI_COMBINING_RE = re.compile(r"[\u0e31\u0e34-\u0e3a\u0e47-\u0e4e]")


@dataclass(frozen=True)
class SegmentAudioPlacement:
    index: int
    target_start_sec: float
    target_end_sec: float
    atempo: float
    overflow: bool


def _count_base_chars(text: str) -> int:
    """Count non-whitespace characters excluding Thai combining vowels and tone marks."""
    stripped = "".join(ch for ch in text if not ch.isspace())
    return len(_THAI_COMBINING_RE.sub("", stripped))


def estimate_thai_duration_sec(text: str) -> float:
    """Estimate spoken Thai duration at ~13 base characters per second."""
    base_chars = _count_base_chars(text)
    if base_chars == 0:
        return 0.0
    return base_chars / THAI_CHARS_PER_SEC


def compute_available_slot(
    segments: list[Segment], index: int, video_duration_sec: float
) -> float:
    """Return available seconds for segment[index], borrowing silence up to 0.15s before next."""
    seg = segments[index]
    if index < len(segments) - 1:
        next_start = segments[index + 1].start_sec
        if next_start >= seg.end_sec:
            slot_end = max(seg.end_sec, next_start - MIN_GAP_SEC)
        else:
            slot_end = max(seg.start_sec, next_start)
    else:
        slot_end = max(seg.end_sec, video_duration_sec)
    return max(0.0, slot_end - seg.start_sec)


def annotate_estimated_overflow(
    segments: list[Segment], video_duration_sec: float
) -> list[Segment]:
    """Return segments annotated with estimated_overflow and max_recommended_chars."""
    annotated: list[Segment] = []
    for idx, seg in enumerate(segments):
        slot = compute_available_slot(segments, idx, video_duration_sec)
        max_duration = slot * MAX_ATEMPO
        est_duration = estimate_thai_duration_sec(seg.th_text)
        max_chars = max(0, int(round(max_duration * THAI_CHARS_PER_SEC, 6)))
        overflow = est_duration > max_duration + 1e-9
        annotated.append(
            seg.model_copy(
                update={
                    "estimated_overflow": overflow,
                    "max_recommended_chars": max_chars,
                }
            )
        )
    return annotated


def build_alignment_plan(
    segments: list[Segment],
    actual_durations_sec: list[float],
    video_duration_sec: float,
) -> list[SegmentAudioPlacement]:
    """Build per-segment TTS placement and atempo plan capped at MAX_ATEMPO (1.30x)."""
    if len(actual_durations_sec) != len(segments):
        raise ValueError(
            f"actual_durations_sec length ({len(actual_durations_sec)}) "
            f"must match segments length ({len(segments)})"
        )

    plan: list[SegmentAudioPlacement] = []
    for idx, (seg, actual_dur) in enumerate(zip(segments, actual_durations_sec)):
        if actual_dur <= 0.0:
            plan.append(
                SegmentAudioPlacement(
                    index=seg.index,
                    target_start_sec=seg.start_sec,
                    target_end_sec=seg.start_sec,
                    atempo=1.0,
                    overflow=False,
                )
            )
            continue

        slot = compute_available_slot(segments, idx, video_duration_sec)
        if slot <= 0.0:
            atempo = MAX_ATEMPO
            overflow = True
        else:
            needed_atempo = actual_dur / slot
            if needed_atempo <= 1.0:
                atempo = 1.0
                overflow = False
            elif needed_atempo <= MAX_ATEMPO:
                atempo = needed_atempo
                overflow = False
            else:
                atempo = MAX_ATEMPO
                overflow = True

        target_end = seg.start_sec + (actual_dur / atempo)
        plan.append(
            SegmentAudioPlacement(
                index=seg.index,
                target_start_sec=seg.start_sec,
                target_end_sec=target_end,
                atempo=atempo,
                overflow=overflow,
            )
        )
    return plan
