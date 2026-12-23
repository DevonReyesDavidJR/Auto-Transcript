"""Read Chinese text in the picture: blur every piece of it, and put its Thai in its place."""
from difflib import SequenceMatcher
from functools import lru_cache
import logging
from pathlib import Path
import platform
import re
import tempfile
import time
from typing import TYPE_CHECKING

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from backend.models import CaptionBox, ScreenNote, Segment
from backend.pipeline.video import probe_media_duration, sample_frames

if TYPE_CHECKING:
    from backend.pipeline.vision_judge import VisionJudge

# Film captions can stay up for under half a second (还好, 是梦): a sample every 0.4 s still sees them.
_EVERY_SEC = 0.4
_MAX_FRAMES = 1500  # 10 minutes at that pace; longer videos are sampled more sparsely
_MIN_SCORE = 0.8
_HAN = re.compile(r"[一-鿿]")
_WATERMARK = re.compile(r"抖音|剪映|西瓜视频|douyin", re.I)

_MIN_SIZE = 0.012  # character size as a share of the frame's short side: smaller is fine print
_SURE_SCORE = 0.93  # Korean signs misread as Chinese score 0.85 to 0.91
_BLUR_SOFTNESS = 0.01  # fade width as a share of the frame's short side: a short fade hugging the text
_STRIP = 0.62  # notes live above this line, the main subtitle below it
NOTE_ZONE = _STRIP


def _seconds(engine, image) -> float:
    engine(image)  # the first call warms up (DirectML compiles its kernels then)
    start = time.perf_counter()
    engine(image)
    return time.perf_counter() - start


@lru_cache(maxsize=1)
def _engine():
    """RapidOCR on the CPU, or on the graphics card (DirectML, Windows) when that is measurably faster."""
    from rapidocr import RapidOCR

    params = {"Global.log_level": "error"}
    cpu = RapidOCR(params=params)
    if platform.system() != "Windows":
        return cpu
    try:
        gpu = RapidOCR(params={**params, "EngineConfig.onnxruntime.use_dml": True})
        sample = Image.new("RGB", (720, 1280), "white")
        draw = ImageDraw.Draw(sample)
        for row in range(6):  # strokes for the text detector to find
            draw.rectangle((80, 200 + row * 160, 640, 240 + row * 160), fill="black")
        image = np.asarray(sample)
        if _seconds(gpu, image) < 0.8 * _seconds(cpu, image):
            return gpu
    except Exception:
        logging.getLogger(__name__).info("OCR stays on the CPU", exc_info=True)
    return cpu


def _han(text: str) -> str:
    return "".join(_HAN.findall(text))


def _overlap(text: str, other: str) -> float:
    """Share of text found, in order, in other."""
    blocks = SequenceMatcher(None, text, other, autojunk=False).get_matching_blocks()
    return sum(b.size for b in blocks) / max(1, len(text))


def _spoken(segments: list[Segment], at: float, margin: float) -> str:
    return _han("".join(s.zh_text for s in segments if s.start_sec - margin <= at <= s.end_sec + margin))


def text_color(rgb: np.ndarray, x0: int, y0: int, x1: int, y1: int) -> str:
    """The fill colour of the text in a box, "#RRGGBB", or "" when it does not stand out from what is around it.

    Text colours are the ones found inside the box and hardly at all in a band around it. Of those, the fill
    is the one that touches the background least: an outline sits between it and the picture.
    """
    height, width = rgb.shape[:2]
    pad = max(2, (y1 - y0) // 2)
    ox0, oy0, ox1, oy1 = max(0, x0 - pad), max(0, y0 - pad), min(width, x1 + pad), min(height, y1 + pad)
    if x1 - x0 < 4 or y1 - y0 < 4:
        return ""
    bins = (rgb[oy0:oy1, ox0:ox1] >> 5).astype(np.int32)
    keys = bins[..., 0] * 64 + bins[..., 1] * 8 + bins[..., 2]
    inside = np.zeros(keys.shape, bool)
    inside[y0 - oy0:y1 - oy0, x0 - ox0:x1 - ox0] = True
    in_count = np.bincount(keys[inside], minlength=512) / inside.sum()
    ring = ~inside
    out_count = np.bincount(keys[ring], minlength=512) / max(1, ring.sum())
    # A thick outline can take more of the box than the fill, so even a small share counts. Text colours are
    # (nearly) absent around the caption: a white cup or a hand reaching into the box is not.
    candidates = [k for k in np.argsort(in_count)[::-1][:10] if in_count[k] >= 0.015 and in_count[k] > 10 * out_count[k]]
    if not candidates:
        return ""
    text = np.isin(keys, candidates)
    background = ~text
    touches = background.copy()  # a pixel touches the background when one of its 4 neighbours is background
    touches[1:] |= background[:-1]
    touches[:-1] |= background[1:]
    touches[:, 1:] |= background[:, :-1]
    touches[:, :-1] |= background[:, 1:]
    edge = {k: (touches & (keys == k) & inside).sum() / max(1, ((keys == k) & inside).sum()) for k in candidates}
    fill = min(edge, key=edge.get)
    r, g, b = (int(v) for v in rgb[oy0:oy1, ox0:ox1][(keys == fill) & inside].mean(axis=0))
    if min(r, g, b) >= 220 and max(r, g, b) - min(r, g, b) < 24:
        r = g = b = 255  # compression tints white, the caption meant white
    elif max(r, g, b) <= 40:
        r = g = b = 0
    return f"#{r:02X}{g:02X}{b:02X}"


def read_frame(path: Path) -> list[dict]:
    """Chinese lines in one frame. Box edges are fractions of the frame, size is the character size."""
    with Image.open(path) as img:
        width, height = img.size
        rgb = np.asarray(img.convert("RGB"))
    result = _engine()(str(path))
    lines, others = [], []
    for box, text, score in zip(result.boxes if result.boxes is not None else (), result.txts or (), result.scores or ()):
        han = _han(text)
        xs, ys = [float(p[0]) for p in box], [float(p[1]) for p in box]
        w, h = max(xs) - min(xs), max(ys) - min(ys)
        edges = dict(x0=min(xs) / width, y0=min(ys) / height, x1=max(xs) / width, y1=max(ys) / height)
        if score < _MIN_SCORE or not han:
            others.append(dict(edges, size=min(w, h) / min(width, height)))
            continue
        lines.append(dict(text=text.strip(), han=han, score=float(score), size=min(w, h) / min(width, height),
                          **edges,
                          color=text_color(rgb, int(min(xs)), int(min(ys)), int(max(xs)) + 1, int(max(ys)) + 1)))
    return with_companions(lines, others)


def _companion(line: dict, other: dict) -> bool:
    """Another script printed right above or under a subtitle (a Korean or English line over the Chinese one):
    the OCR cannot read it, but it is part of the same caption."""
    if (line["y0"] + line["y1"]) / 2 < _STRIP:
        return False
    height = line["y1"] - line["y0"]
    gap = max(other["y0"] - line["y1"], line["y0"] - other["y1"])
    centre, other_centre = (line["x0"] + line["x1"]) / 2, (other["x0"] + other["x1"]) / 2
    return (0.6 <= other["size"] / max(line["size"], 1e-6) <= 1.6 and -0.3 * height <= gap <= 0.8 * height
            and abs(centre - other_centre) <= 0.1)


def with_companions(lines: list[dict], others: list[dict]) -> list[dict]:
    """Each subtitle line's box grown over the unreadable lines that go with it, so the blur hides them too."""
    for line in lines:
        for other in others:
            if _companion(line, other):
                line.update(x0=min(line["x0"], other["x0"]), y0=min(line["y0"], other["y0"]),
                            x1=max(line["x1"], other["x1"]), y1=max(line["y1"], other["y1"]))
    return lines


_CELL = 20  # px of a 720p frame averaged into one cell when comparing frames
_SAME = 8  # largest cell change (0-255) still the same picture: compression noise stays under it, text does not


def _thumb(path: Path):
    """The frame in grey cells, to tell whether anything changed."""
    try:
        with Image.open(path) as img:
            grey = img.convert("L")
            return np.asarray(grey.resize((max(1, grey.width // _CELL), max(1, grey.height // _CELL)),
                                          Image.Resampling.BOX), dtype=np.int16)
    except Exception:
        return None


def read_frames(paths: list[Path]) -> list[list[dict]]:
    """read_frame for every frame, but a frame no different from the last one read reuses its lines:
    a still shot sampled every half second is otherwise read again and again (about 0.4 s each)."""
    frames: list[list[dict]] = []
    seen, lines = None, []
    for path in paths:
        thumb = _thumb(path)
        same = (thumb is not None and seen is not None and thumb.shape == seen.shape
                and int(np.abs(thumb - seen).max()) <= _SAME)
        if not same:
            lines, seen = read_frame(path), thumb
        frames.append([dict(line) for line in lines])
    return frames


def _stacked(block: dict, line: dict) -> bool:
    """A line continues a block when it sits just under it, in the same column, at the same size
    (a two-line caption, or a list such as 蒜片 / 姜片 / 生抽2)."""
    last = block["lines"][-1]
    height = last["y1"] - last["y0"]
    return (0.7 <= line["size"] / max(last["size"], 1e-6) <= 1.4
            and -0.3 * height <= line["y0"] - last["y1"] <= 0.8 * height
            and min(block["x1"], line["x1"]) - max(block["x0"], line["x0"]) > -0.5 * height)


def text_blocks(lines: list[dict]) -> list[dict]:
    """The text pieces of one frame: lines stacked under each other read as one block."""
    blocks: list[dict] = []
    for line in sorted(lines, key=lambda l: l["y0"]):
        block = next((b for b in blocks if _stacked(b, line)), None)
        if block is None:
            blocks.append(dict(lines=[line], x0=line["x0"], y0=line["y0"], x1=line["x1"], y1=line["y1"]))
            continue
        block["lines"].append(line)
        block.update(x0=min(block["x0"], line["x0"]), x1=max(block["x1"], line["x1"]), y1=max(block["y1"], line["y1"]))
    for block in blocks:
        block["text"] = " ".join(l["text"] for l in block["lines"])
        block["han"] = "".join(l["han"] for l in block["lines"])
        block["score"] = min(l["score"] for l in block["lines"])
        block["size"] = sorted(l["size"] for l in block["lines"])[len(block["lines"]) // 2]
        block["color"] = next((l.get("color") for l in block["lines"] if l.get("color")), "")
    return blocks


def _same_place(a: dict, b: dict) -> bool:
    height = max(a["y1"] - a["y0"], b["y1"] - b["y0"])
    return (abs((a["y0"] + a["y1"]) - (b["y0"] + b["y1"])) / 2 <= 0.6 * height
            and min(a["x1"], b["x1"]) > max(a["x0"], b["x0"]))


def text_tracks(frames: list[list[dict]], every: float) -> list[dict]:
    """Follow each piece of Chinese text through the samples: one track per text, from when it shows to when
    it goes. A caption that changes its words in the same place starts a new track."""
    tracks: list[dict] = []
    for i, lines in enumerate(frames):
        kept = [l for l in lines if l["score"] >= _MIN_SCORE and l["size"] >= _MIN_SIZE
                and not _WATERMARK.search(l["text"])]
        for block in text_blocks(kept):
            track = next((t for t in reversed(tracks) if t["last"] >= i - 2 and t["last"] < i
                          and _same_place(t["samples"][-1][1], block)
                          and SequenceMatcher(None, t["best"]["han"], block["han"], autojunk=False).ratio() >= 0.6),
                         None)
            if track is None:
                tracks.append(dict(first=i, last=i, samples=[(i, block)], best=block))
                continue
            track["last"] = i
            track["samples"].append((i, block))
            if block["score"] > track["best"]["score"]:
                track["best"] = block
    # One sample of a low score is a misread (a leaf, a pattern), not text.
    return [t for t in tracks if len(t["samples"]) >= 2 or t["best"]["score"] >= _SURE_SCORE]


_DROP_ROLES = ("not_text", "watermark")
_SURE_VERDICT = 0.7


def _dropped(track: dict) -> bool:
    """The vision judge may only take away a blur when it is sure the text is a misread or a watermark:
    any other disagreement blurs, so no Chinese is left showing."""
    verdict = track.get("verdict")
    if not (verdict and verdict.role in _DROP_ROLES and verdict.confidence >= _SURE_VERDICT):
        return False
    # Text the OCR reads as Chinese with near certainty is no misread, whatever a small vision model
    # makes of a caption it sees in a single frame.
    return not (verdict.role == "not_text" and track["best"]["score"] >= _SURE_SCORE)


def _role(track: dict) -> str:
    verdict = track.get("verdict")
    return verdict.role if verdict else ""


def track_boxes(tracks: list[dict], every: float) -> list[CaptionBox]:
    """The blur for each track, following its text. Each sample reaches to its neighbours, so nothing
    flashes before its blur."""
    boxes: list[CaptionBox] = []
    for track in tracks:
        if _dropped(track):
            continue
        own: list[CaptionBox] = []
        for i, block in track["samples"]:
            start, end = max(0.0, (i - 1) * every), (i + 1) * every
            pad_y = 0.2 * (block["y1"] - block["y0"]) / len(block["lines"])
            x, y = max(0.0, block["x0"] - 0.015), max(0.0, block["y0"] - pad_y)
            box = CaptionBox(start_sec=start, end_sec=end, x_pct=round(x, 4), y_pct=round(y, 4),
                             w_pct=round(min(1.0, block["x1"] + 0.015) - x, 4),
                             h_pct=round(min(1.0, block["y1"] + pad_y) - y, 4), color=block["color"],
                             role=_role(track))
            last = own[-1] if own else None
            if last and last.end_sec >= start and all(
                    abs(getattr(last, k) - getattr(box, k)) < 0.01 for k in ("x_pct", "y_pct", "w_pct", "h_pct")):
                last.end_sec = end
            else:
                own.append(box)
        boxes.extend(own)
    return sorted(boxes, key=lambda b: b.start_sec)


def _median(values):
    values = sorted(values)
    return values[len(values) // 2]


def _is_spoken(track: dict, every: float, segments: list[Segment]) -> bool:
    """Whether the text is what is being said then: the speech subtitle already carries it."""
    start, end = track["first"] * every, (track["last"] + 1) * every
    return _overlap(track["best"]["han"], _spoken(segments, (start + end) / 2, (end - start) / 2 + 1)) >= 0.7


def track_notes(tracks: list[dict], every: float, segments: list[Segment]) -> list[ScreenNote]:
    """The Thai to put in place of each text nobody says aloud (said aloud, the subtitle already carries it).
    Flickers under a second are misreads."""
    notes = []
    for track in tracks:
        start, end = track["first"] * every, (track["last"] + 1) * every
        best, verdict = track["best"], track.get("verdict")
        if end - start < 1.0 or len(best["han"]) < 2 or _dropped(track) or (verdict and not verdict.translate):
            continue
        if _is_spoken(track, every, segments):
            continue
        blocks = [b for _, b in track["samples"]]
        notes.append(ScreenNote(
            start_sec=start, end_sec=end, zh_text=best["text"], kind="caption",
            x_pct=round(_median((b["x0"] + b["x1"]) / 2 for b in blocks), 4),
            y_pct=round(_median((b["y0"] + b["y1"]) / 2 for b in blocks), 4),
            w_pct=round(_median(b["x1"] - b["x0"] for b in blocks), 4),
            size=round(_median(b["size"] for b in blocks), 4), color=best["color"],
            h_pct=round(_median(b["y1"] - b["y0"] for b in blocks), 4), role=_role(track),
            placement=verdict.placement if verdict else "in_place"))
    return sorted(notes, key=lambda n: n.start_sec)


_HEARD = 0.5  # share of a subtitle found in what the speech recogniser heard then: mishearings stay above it
_SUBTITLED = 0.5  # share of the subtitles that must match the speech before they are trusted over it


def caption_segments(tracks: list[dict], every: float, segments: list[Segment]) -> list[Segment]:
    """The Chinese subtitles burned into the video, as the lines to translate, when it has them.

    They are what is said, word for word and to the frame: better than what the speech recogniser hears
    (names, music over the voice) and cut the way the picture shows them, so the translation never drifts
    from the subtitle it covers. They count as subtitles when they sit low in the picture and most of them
    match the speech. Empty when the video has none.
    """
    if not segments:
        return []
    low = [t for t in tracks if not _dropped(t) and len(t["best"]["han"]) >= 2
           and _median((b["y0"] + b["y1"]) / 2 for _, b in t["samples"]) >= _STRIP]
    if len(low) < 3:
        return []
    heard = sum(1 for t in low if _overlap(t["best"]["han"], _spoken(
        segments, (t["first"] + t["last"] + 1) * every / 2, (t["last"] + 1 - t["first"]) * every / 2 + 1)) >= _HEARD)
    if heard < _SUBTITLED * len(low):
        return []
    lines: list[list] = []  # [first, last, track]
    for t in sorted(low, key=lambda t: t["first"]):
        last = lines[-1] if lines else None
        if last and last[2]["best"]["han"] == t["best"]["han"] and t["first"] * every - (last[1] + 1) * every <= 1.0:
            last[1] = max(last[1], t["last"])  # the same subtitle, lost for a moment behind a hand or a flash
        else:
            lines.append([t["first"], t["last"], t])
    return [Segment(index=i, start_sec=round(first * every, 3), end_sec=round((last + 1) * every, 3),
                    zh_text=t["best"]["text"]) for i, (first, last, t) in enumerate(lines)]


_ENDS_SENTENCE = re.compile(r"[。？！…?!]$")
# Words a Chinese line does not end on when the sentence goes on into the next subtitle.
_CONTINUES = re.compile(r"(?:但|但是|可是|而且|还有|所以|因为|如果|虽然|然后|就是|的话|和|跟|与|把|被|给|对|在|让|叫|是|的|，|,|、)$")
_FRAGMENT_HAN = 6  # a subtitle this short is usually half a sentence
_JOINED_HAN = 18  # one line on screen
_JOINED_SEC = 7.5
_JOIN_GAP = 0.5


def join_fragments(segments: list[Segment]) -> list[Segment]:
    """Subtitles that are one sentence cut in two, as one line over both, so it is translated as a sentence.

    Two subtitles join when they follow within _JOIN_GAP, the first does not end a sentence, one of them is
    short (a short second one that ends a sentence is one of its own) or the first ends on a word
    that goes on, and together they fit one line (_JOINED_HAN characters,
    _JOINED_SEC). The same rules as the Zestly extension uses for cut-up captions, for Chinese without
    punctuation."""
    out: list[Segment] = []
    for seg in segments:
        prev = out[-1] if out else None
        if prev is not None:
            text = prev.zh_text.strip()
            a, b = len(_HAN.findall(text)), len(_HAN.findall(seg.zh_text))
            if (seg.start_sec - prev.end_sec <= _JOIN_GAP and not _ENDS_SENTENCE.search(text)
                    and (a <= _FRAGMENT_HAN or _CONTINUES.search(text)
                         or (b <= _FRAGMENT_HAN and not _ENDS_SENTENCE.search(seg.zh_text.strip())))
                    and a + b <= _JOINED_HAN and seg.end_sec - prev.start_sec <= _JOINED_SEC):
                out[-1] = prev.model_copy(update={"end_sec": seg.end_sec, "zh_text": text + seg.zh_text.strip()})
                continue
        out.append(seg.model_copy(update={"index": len(out)}))
    return out


def read_screen(
    video: Path, segments: list[Segment], judge: "VisionJudge | None" = None
) -> tuple[list[CaptionBox], list[ScreenNote], list[Segment]]:
    """scan_screen, and the subtitles burned into the video (caption_segments) when it has them. With
    those, the notes are what nobody says by the subtitles, not by the speech recogniser."""
    # shortcut: past 10 minutes sampling gets sparser to bound OCR time, so brief signs can be missed.
    every = max(_EVERY_SEC, probe_media_duration(video) / _MAX_FRAMES)
    with tempfile.TemporaryDirectory(prefix="screen_") as tmp:
        paths = sample_frames(video, Path(tmp), every)
        frames = read_frames(paths)
        tracks = text_tracks(frames, every)
        subtitles = join_fragments(caption_segments(tracks, every, segments))
        said = subtitles or segments
        # A subtitle of what is said is already decided (blurred, no Thai note): only other text needs the model.
        unsure = [i for i, t in enumerate(tracks) if not _is_spoken(t, every, said)]
        if judge is not None and unsure:  # no text, no model to load
            for index, verdict in judge.judge([tracks[i] for i in unsure], paths).items():
                tracks[unsure[index]]["verdict"] = verdict
    return track_boxes(tracks, every), track_notes(tracks, every, said), subtitles


def scan_screen(
    video: Path, segments: list[Segment], judge: "VisionJudge | None" = None
) -> tuple[list[CaptionBox], list[ScreenNote]]:
    """Every piece of Chinese text in the picture: where to blur it, and, unless it is said aloud, the note
    that puts its Thai in its place. A judge (a local vision model) refines both when given."""
    captions, notes, _ = read_screen(video, segments, judge)
    return captions, notes


def _slices(items):
    """(start, end, items visible throughout) between every change."""
    cuts = sorted({t for item in items for t in (item.start_sec, item.end_sec)})
    for start, end in zip(cuts, cuts[1:]):
        active = [item for item in items if item.start_sec <= start and item.end_sec >= end]
        if active:
            yield start, end, active


def caption_color(boxes: list[CaptionBox]) -> str:
    """The colour the original captions are mostly written in, weighted by time on screen; "" if unknown."""
    votes: dict[str, float] = {}
    for box in boxes:
        if box.color:
            votes[box.color] = votes.get(box.color, 0.0) + max(0.1, box.end_sec - box.start_sec)
    if not votes:
        return ""
    # Near colours (JPEG noise, antialiasing) vote together.
    def near(a: str, b: str) -> bool:
        return all(abs(int(a[i:i + 2], 16) - int(b[i:i + 2], 16)) <= 40 for i in (1, 3, 5))
    return max(votes, key=lambda c: sum(w for other, w in votes.items() if near(c, other)))


def compose_blur_masks(boxes: list[CaptionBox], width: int, height: int, out_dir: Path) -> list[tuple[Path, float, float]]:
    """Full-frame masks, opaque where the original caption is at that moment and fading out softly around it."""
    masks = []
    scale = 8  # the mask is all soft edges, so a small one scales up without loss
    small = (max(1, width // scale), max(1, height // scale))
    soft = min(small) * _BLUR_SOFTNESS
    grow = 1.5 * soft  # keeps the caption itself fully covered, the fade happens outside it
    for i, (start, end, active) in enumerate(_slices(boxes)):
        alpha = Image.new("L", small, 0)
        draw = ImageDraw.Draw(alpha)
        for b in active:
            draw.rounded_rectangle(
                [b.x_pct * small[0] - grow, b.y_pct * small[1] - grow,
                 (b.x_pct + b.w_pct) * small[0] + grow, (b.y_pct + b.h_pct) * small[1] + grow],
                radius=2 * grow, fill=255)
        alpha = alpha.filter(ImageFilter.GaussianBlur(soft)).resize((width, height), Image.Resampling.BICUBIC)
        mask = Image.new("RGBA", (width, height), (255, 255, 255, 0))
        mask.putalpha(alpha)
        path = out_dir / f"blur_mask_{i:04d}.png"
        mask.save(path, compress_level=1)
        masks.append((path, start, end))
    return masks


def compose_note_strips(
    notes: list[ScreenNote], pngs: list[Path], width: int, height: int, out_dir: Path, strip_h: int | None = None
) -> list[tuple[Path, float, float]]:
    """Stack the notes visible in each time slice onto one strip, so FFmpeg needs a single overlay.
    A caption note is centred on the text it replaces; one that would cover another moves just below it.
    strip_h: the strip's height when it is not the whole picture (the top band of a 9:16 fill)."""
    strip_h = max(2, strip_h or height)
    gap = max(4, height // 160)
    image_of = {id(note): png for note, png in zip(notes, pngs, strict=True)}
    strips = []
    for i, (start, end, active) in enumerate(_slices(notes)):
        strip = Image.new("RGBA", (width, strip_h), (0, 0, 0, 0))
        placed: list[tuple[int, int, int, int]] = []
        for note in sorted(active, key=lambda n: n.y_pct):
            with Image.open(image_of[id(note)]) as src:
                img = src.convert("RGBA")
            if note.kind == "caption":
                x = round(note.x_pct * width - img.width / 2)
                # Always on the blurred Chinese it replaces (the judge's above/below is not used).
                y = round(note.y_pct * height - img.height / 2)
            else:
                x, y = (width - img.width) // 2, round(note.y_pct * height)
            x = min(max(0, x), max(0, width - img.width))
            y = max(0, y)
            for px0, py0, px1, py1 in sorted(placed, key=lambda r: r[1]):
                if x < px1 and px0 < x + img.width and y < py1 + gap and py0 < y + img.height:
                    y = py1 + gap
            if y + img.height > strip_h:
                continue  # never run into the main subtitle or off the picture
            strip.paste(img, (x, y), img)
            placed.append((x, y, x + img.width, y + img.height))
        path = out_dir / f"note_strip_{i:04d}.png"
        strip.save(path, compress_level=1)
        strips.append((path, start, end))
    return strips
