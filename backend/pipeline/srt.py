"""Subtitles as an .SRT file, for YouTube or TikTok captions or another editor."""
import re

from backend.models import Segment

_HAN = re.compile(r"[\u4E00-\u9FFF]")


def _stamp(sec: float) -> str:
    ms = max(0, round(sec * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def to_srt(segments: list[Segment]) -> str:
    """The translated lines as the video shows them: each ends when the next begins, and a line left
    untranslated (empty, or still Chinese) is not a subtitle."""
    lines = [s for s in sorted(segments, key=lambda s: s.start_sec)
             if s.th_text.strip() and not _HAN.search(s.th_text)]
    blocks = []
    for i, seg in enumerate(lines):
        start, end = max(0.0, seg.start_sec), seg.end_sec
        if i + 1 < len(lines):
            end = min(end, lines[i + 1].start_sec)
        if end <= start:
            continue
        text = "\n".join(l.strip() for l in seg.th_text.strip().splitlines() if l.strip())
        blocks.append(f"{len(blocks) + 1}\n{_stamp(start)} --> {_stamp(end)}\n{text}\n")
    return "\n".join(blocks)
