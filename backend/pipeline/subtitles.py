from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from pythainlp.tokenize import word_tokenize

from backend.models import Segment


def _load_font(font_path: Path, font_size: int) -> ImageFont.FreeTypeFont:
    if not font_path.is_file():
        raise FileNotFoundError(f"Font file not found: {font_path}")

    if font_path.suffix.lower() == ".ttc":
        bold_index: int | None = None
        semibold_index: int | None = None
        for idx in range(16):
            try:
                candidate = ImageFont.truetype(str(font_path), font_size, index=idx)
            except OSError:
                break
            _, style = candidate.getname()
            style_lower = (style or "").lower()
            if "bold" in style_lower and "semi" not in style_lower:
                bold_index = idx
                break
            if "semi" in style_lower and "bold" in style_lower and semibold_index is None:
                semibold_index = idx
        chosen = bold_index if bold_index is not None else (semibold_index or 0)
        return ImageFont.truetype(str(font_path), font_size, index=chosen)

    return ImageFont.truetype(str(font_path), font_size)


def wrap_thai_text(text: str, max_chars_per_line: int = 24) -> list[str]:
    """Wrap Thai text on word boundaries without splitting syllables or grapheme clusters."""
    if max_chars_per_line < 1:
        raise ValueError("max_chars_per_line must be >= 1")

    lines: list[str] = []
    for raw_para in text.splitlines():
        para = raw_para.strip()
        if not para:
            continue
        tokens = word_tokenize(para, engine="newmm", keep_whitespace=True)
        current = ""
        for token in tokens:
            if not current:
                token = token.lstrip()
                if not token:
                    continue
                current = token
                continue

            if len(current) + len(token) <= max_chars_per_line:
                current += token
            else:
                lines.append(current.rstrip())
                current = token.lstrip()
        if current.strip():
            lines.append(current.rstrip())

    return lines


def render_subtitle_png(
    text: str,
    output_path: Path,
    frame_width: int,
    font_path: Path,
    font_size: int = 48,
) -> Path:
    """Render centered Thai subtitle text on a semi-transparent rounded dark pill RGBA PNG."""
    if frame_width <= 0:
        raise ValueError("frame_width must be > 0")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    outer_margin = 4
    pad_x = max(24, int(font_size * 0.55))
    pad_y = max(20, int(font_size * 0.45))
    max_pill_width = max(64, int(frame_width * 0.92) - 2 * outer_margin)
    max_text_width = max(32, max_pill_width - 2 * pad_x)

    est_chars = max(10, int(max_text_width / max(font_size * 0.55, 1.0)))
    lines = wrap_thai_text(text, max_chars_per_line=est_chars) or [text.strip() or " "]

    current_size = font_size
    dummy_draw = ImageDraw.Draw(Image.new("RGBA", (1, 1), (0, 0, 0, 0)))

    while True:
        font = _load_font(font_path, current_size)
        stroke_width = max(2, round(current_size / 14))
        bboxes = [
            dummy_draw.textbbox((0, 0), line, font=font, stroke_width=stroke_width)
            for line in lines
        ]
        max_line_w = max((b[2] - b[0]) for b in bboxes)
        if max_line_w <= max_text_width or current_size <= 16:
            break
        scale = max_text_width / max_line_w
        current_size = max(16, int(current_size * scale * 0.95))

    line_gap = max(8, int(current_size * 0.22))
    line_heights = [max(1, b[3] - b[1]) for b in bboxes]
    total_text_h = sum(line_heights) + line_gap * (len(lines) - 1)

    pill_w = min(frame_width - 2 * outer_margin, max_line_w + 2 * pad_x)
    pill_h = total_text_h + 2 * pad_y
    img_w = min(frame_width, pill_w + 2 * outer_margin)
    img_h = pill_h + 2 * outer_margin

    img = Image.new("RGBA", (img_w, img_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    radius = min(22, pill_h // 3)
    draw.rounded_rectangle(
        [outer_margin, outer_margin, img_w - outer_margin - 1, img_h - outer_margin - 1],
        radius=radius,
        fill=(0, 0, 0, 175),
    )

    cursor_y = outer_margin + pad_y
    for line, (x0, y0, x1, y1), line_h in zip(lines, bboxes, line_heights):
        line_w = x1 - x0
        draw_x = (img_w - line_w) / 2 - x0
        draw_y = cursor_y - y0
        draw.text(
            (draw_x, draw_y),
            line,
            font=font,
            fill=(255, 255, 255, 255),
            stroke_width=stroke_width,
            stroke_fill=(0, 0, 0, 235),
        )
        cursor_y += line_h + line_gap

    img.save(output_path, format="PNG")
    return output_path


def _format_srt_timestamp(seconds: float) -> str:
    total_ms = round(max(0.0, seconds) * 1000)
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1_000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def write_srt(segments: list[Segment], output_path: Path) -> Path:
    """Write segments as a UTF-8 SubRip (.srt) file."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    blocks: list[str] = []
    for idx, seg in enumerate(segments, start=1):
        start_ts = _format_srt_timestamp(seg.start_sec)
        end_ts = _format_srt_timestamp(seg.end_sec)
        text = (seg.th_text or seg.zh_text).strip()
        blocks.append(f"{idx}\n{start_ts} --> {end_ts}\n{text}")

    content = "\n\n".join(blocks) + ("\n" if blocks else "")
    output_path.write_text(content, encoding="utf-8")
    return output_path
