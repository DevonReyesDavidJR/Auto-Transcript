import base64
from functools import lru_cache
import html as html_lib
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from pythainlp.tokenize import word_tokenize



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


def outline_for(fill: str) -> str:
    """Black around light text, white around dark text."""
    r, g, b = (int(fill[i:i + 2], 16) for i in (1, 3, 5))
    return "#000000" if 0.299 * r + 0.587 * g + 0.114 * b >= 110 else "#FFFFFF"


def _rgba(hex_color: str, alpha: int = 255) -> tuple[int, int, int, int]:
    return (int(hex_color[1:3], 16), int(hex_color[3:5], 16), int(hex_color[5:7], 16), alpha)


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


def balanced_thai_lines(text: str, width_of, max_width: float) -> list[str]:
    """Break on Thai word boundaries into as few lines as fit max_width, then make those lines as even as
    possible, so a last line never holds one stray word. width_of measures a string in pixels."""

    def greedy(limit: float) -> list[str]:
        lines: list[str] = []
        for para in text.splitlines():
            current = ""
            for token in word_tokenize(para.strip(), engine="newmm", keep_whitespace=True):
                if current and width_of((current + token).rstrip()) > limit:
                    lines.append(current.rstrip())
                    current = token.lstrip()
                else:
                    current += token
            if current.strip():
                lines.append(current.rstrip())
        return lines

    lines = greedy(max_width)
    low, high = 0.0, max_width
    while high - low > 2:  # the narrowest limit that still needs no extra line
        mid = (low + high) / 2
        if len(greedy(mid)) <= len(lines):
            high = mid
        else:
            low = mid
    balanced = greedy(high) or [text.strip() or " "]
    if len(balanced) == 2 and "\n" not in text.strip():
        # Thai puts a space between clauses: break there when it costs little evenness.
        flat = text.strip()
        splits = [(flat[:i].rstrip(), flat[i:].lstrip()) for i, ch in enumerate(flat) if ch == " "]
        fitting = [pair for pair in splits if all(pair) and max(map(width_of, pair)) <= max_width]
        if fitting:
            best = min(fitting, key=lambda pair: max(map(width_of, pair)))
            if max(map(width_of, best)) <= 1.25 * max(map(width_of, balanced)):
                return list(best)
    return balanced


def subtitle_layout(text: str, font_path: Path, font_size: int, max_width: float) -> tuple[list[str], int]:
    """Lines and font size for a subtitle: balanced lines, shrunk to three quarters at most to stay in two."""
    draw = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    size = font_size
    smallest = max(1, round(font_size * 0.75))  # compared as rounded: 33 * 0.75 = 24.75 would never be reached
    while True:
        font = _load_font(font_path, size)
        stroke = max(2, round(size / 10))
        lines = balanced_thai_lines(text, lambda t: draw.textlength(t, font=font) + 2 * stroke, max_width)
        if len(lines) <= 2 or size <= smallest:
            return lines, size
        size = max(smallest, min(size - 1, round(size * 0.94)))


def render_subtitle_png(
    text: str,
    output_path: Path,
    frame_width: int,
    font_path: Path,
    font_size: int = 48,
    color: str | None = None,
) -> Path:
    """Render centered Thai text as an RGBA PNG: with color, outlined text in that colour and no box (the
    subtitle); without, white text on a semi-transparent rounded dark pill (a note)."""
    if frame_width <= 0:
        raise ValueError("frame_width must be > 0")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    outer_margin = 4
    pad_x = max(24, int(font_size * 0.55))
    pad_y = max(20, int(font_size * 0.45))
    max_pill_width = max(64, int(frame_width * 0.92) - 2 * outer_margin)
    max_text_width = max(32, max_pill_width - 2 * pad_x)

    current_size = font_size
    dummy_draw = ImageDraw.Draw(Image.new("RGBA", (1, 1), (0, 0, 0, 0)))

    if color:
        lines, current_size = subtitle_layout(text, font_path, font_size, max_text_width)
    while True:
        font = _load_font(font_path, current_size)
        stroke_width = max(2, round(current_size / (10 if color else 14)))
        if not color:
            lines = balanced_thai_lines(
                text, lambda t: dummy_draw.textlength(t, font=font) + 2 * stroke_width, max_text_width
            )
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

    if not color:
        radius = min(22, pill_h // 3)
        draw.rounded_rectangle(
            [outer_margin, outer_margin, img_w - outer_margin - 1, img_h - outer_margin - 1],
            radius=radius,
            fill=(0, 0, 0, 175),
        )
    fill = _rgba(color) if color else (255, 255, 255, 255)
    stroke = _rgba(outline_for(color)) if color else (0, 0, 0, 235)

    cursor_y = outer_margin + pad_y
    for line, (x0, y0, x1, y1), line_h in zip(lines, bboxes, line_heights):
        line_w = x1 - x0
        draw_x = (img_w - line_w) / 2 - x0
        draw_y = cursor_y - y0
        draw.text(
            (draw_x, draw_y),
            line,
            font=font,
            fill=fill,
            stroke_width=stroke_width,
            stroke_fill=stroke,
        )
        cursor_y += line_h + line_gap

    img.save(output_path, format="PNG")
    return output_path


_CAPTION_CSS = """
#pill {{
  display: inline-block; max-width: {max_w}px; padding: 0.22em 0.32em;
  font: 700 {size}px/1.3 {family}; text-align: center; text-wrap: balance;
  color: {fill}; -webkit-text-stroke: {stroke_w}em {stroke}; paint-order: stroke fill;
  text-shadow: {shadow};
}}"""

_NOTE_CSS = """
#pill {{
  display: inline-block; max-width: {max_w}px; padding: {pad_y}px {pad_x}px; border-radius: {radius}px;
  background: rgba(12,16,24,0.78);
  font: {weight} {size}px/1.4 {family}; text-align: center; text-wrap: balance;
  color: #ffffff; -webkit-text-stroke: {stroke_px}px #000000; paint-order: stroke fill;
  text-shadow: 0 2px 6px rgba(0,0,0,0.85);
}}"""

_SET_JS = """([html, size]) => {
  const el = document.getElementById('pill');
  el.innerHTML = html;
  el.style.fontSize = size + 'px';
}"""


def _break_points(text: str) -> str:
    """HTML for one subtitle with a break opportunity between Thai words only, so no line splits a word."""
    lines = []
    for para in text.splitlines():
        tokens = word_tokenize(para.strip(), engine="newmm", keep_whitespace=True)
        lines.append("\u200b".join(html_lib.escape(t) for t in tokens if t))
    return "<br/>".join(line for line in lines if line) or " "


@lru_cache(maxsize=1)
def _pillow_shapes_thai() -> bool:
    """Whether Pillow places Thai marks with HarfBuzz (raqm), as Chromium does, in a fraction of the time.
    Checked by drawing: a build whose raqm cannot shape draws them exactly as the basic layout does."""
    try:
        from PIL import ImageChops, features

        from backend.config import SUBTITLE_FONT

        if not features.check_feature("raqm"):
            return False

        def draw(engine):
            font = ImageFont.truetype(str(SUBTITLE_FONT), 48, layout_engine=engine)
            img = Image.new("L", (300, 90))
            ImageDraw.Draw(img).text((5, 5), "ป่ ปั้น ฟ้า ญู ที่", font=font, fill=255)
            return img

        return ImageChops.difference(draw(ImageFont.Layout.BASIC), draw(ImageFont.Layout.RAQM)).getbbox() is not None
    except Exception:
        return False


def _playwright_starter():
    from playwright.sync_api import sync_playwright

    return sync_playwright()


class SubtitlePainter:
    """Draws Thai subtitle PNGs with HarfBuzz Thai shaping: Pillow when it has raqm, else one Chromium page.

    Chromium starts on the first paint and serves every later one until close(): starting it takes
    seconds on Windows, and an export with many on-screen texts paints dozens of groups. If it cannot
    start or fails, Pillow (`render_subtitle_png`) draws instead. on_item is called after each PNG.
    """

    def __init__(self, on_item=None) -> None:
        self._on_item = on_item or (lambda: None)
        self._pw = None
        self._browser = None
        self._failed = False
        self._fonts: dict[Path, str] = {}

    def _start(self):
        if self._browser is None and not self._failed and _pillow_shapes_thai():
            self._failed = True  # Pillow draws the same shapes: no browser to start or to hang
        if self._browser is None and not self._failed:
            try:
                from backend.providers.douyin.cookie_provider import _find_playwright_chromium

                exe = _find_playwright_chromium()
                kwargs: dict[str, object] = {"headless": True, "timeout": 60_000}
                if exe:
                    kwargs["executable_path"] = exe
                self._pw = _playwright_starter().start()
                self._browser = self._pw.chromium.launch(**kwargs)
            except Exception:
                self._failed = True
                self.close()
        return self._browser

    def close(self) -> None:
        for thing, stop in ((self._browser, "close"), (self._pw, "stop")):
            if thing is not None:
                try:
                    getattr(thing, stop)()
                except Exception:
                    pass
        self._browser = self._pw = None

    def paint(
        self,
        items: list[tuple[str, Path]],
        frame_width: int,
        font_path: Path,
        font_size: int = 48,
        embed_font: bool = False,
        color: str | None = None,
    ) -> list[Path]:
        """color: outlined text in that colour with no box, at most two balanced lines (the subtitle);
        without it, white text on a dark pill (a note). embed_font draws with font_path itself instead of
        the system's Thai fonts."""
        if not items:
            return []
        for _, out_path in items:
            out_path.parent.mkdir(parents=True, exist_ok=True)
        done = 0
        browser = self._start()
        if browser is not None:
            try:
                self._paint_chromium(browser, items, frame_width, font_path, font_size, embed_font, color)
                return [out_path for _, out_path in items]
            except Exception:
                self._failed = True  # a broken browser would fail the next group too
                self.close()
                done = sum(1 for _, out in items if out.is_file())
        for text, out_path in items[done:]:
            render_subtitle_png(text, out_path, frame_width=frame_width, font_path=font_path,
                                font_size=font_size, color=color)
            self._on_item()
        return [out_path for _, out_path in items]

    def _paint_chromium(self, browser, items, frame_width, font_path, font_size, embed_font, color) -> None:
        for _, out_path in items:
            out_path.unlink(missing_ok=True)  # what is on disk after a failure is what was drawn now
        face, family, weight = "", "'Sukhumvit Set','Thonburi','Noto Sans Thai','Leelawadee UI',sans-serif", 700
        if embed_font:
            if font_path not in self._fonts:
                self._fonts[font_path] = base64.b64encode(font_path.read_bytes()).decode()
            face = (f"@font-face{{font-family:Embedded;font-weight:{700 if color else 400};"
                    f"src:url(data:font/ttf;base64,{self._fonts[font_path]})}}")
            family, weight = "Embedded", 400
        if color:
            outline = outline_for(color)
            css = _CAPTION_CSS.format(
                max_w=int(frame_width * 0.88), size=font_size, family=family, fill=color, stroke=outline,
                stroke_w=0.16,  # drawn under the fill, so 0.08em shows around each letter
                shadow="0 0.05em 0.16em rgba(0,0,0,0.45)" if outline == "#000000" else "none",
            )
        else:
            css = _NOTE_CSS.format(
                max_w=max(120, int(frame_width * 0.90)), size=font_size, family=family, weight=weight,
                pad_x=max(24, int(font_size * 0.55)), pad_y=max(18, int(font_size * 0.42)),
                radius=max(12, int(font_size * 0.35)), stroke_px=max(1.5, round(font_size * 0.045, 1)),
            )
        page = browser.new_page(
            viewport={"width": max(frame_width, 640), "height": max(600, font_size * 12)},
            device_scale_factor=1,
        )
        try:
            page.set_default_timeout(30_000)
            page.set_content(
                f"""<!doctype html><html lang="th"><style>{face}{css}
                body{{margin:0;padding:8px;background:transparent;display:flex;justify-content:center}}
                </style><body><div id="pill"></div></body></html>"""
            )
            if embed_font:
                page.evaluate("document.fonts.load('700 16px Embedded', 'ก')")
                page.evaluate("document.fonts.load('16px Embedded', 'ก')")
            pill = page.locator("#pill")
            for text, out_path in items:
                if color and embed_font:
                    # Lines are chosen with the same font's metrics, so both renderers break alike.
                    lines, size = subtitle_layout(text, font_path, font_size, frame_width * 0.88)
                    html = "<br/>".join(_break_points(line) for line in lines)
                else:
                    html, size = _break_points(text), font_size
                page.evaluate(_SET_JS, [html, size])
                pill.screenshot(path=str(out_path), omit_background=True)
                self._on_item()
        finally:
            page.close()


def render_subtitle_pngs_batch(
    items: list[tuple[str, Path]],
    frame_width: int,
    font_path: Path,
    font_size: int = 48,
    embed_font: bool = False,
    color: str | None = None,
) -> list[Path]:
    """One batch of subtitle PNGs in its own Chromium (see SubtitlePainter)."""
    painter = SubtitlePainter()
    try:
        return painter.paint(items, frame_width, font_path, font_size, embed_font, color)
    finally:
        painter.close()


def glass_card(png: Path, mask: Path, opacity: int, font_size: int) -> Path:
    """Put a frosted card behind a subtitle PNG, in place: a dark rounded card (opacity percent) with a
    faint edge, the text centred on it. mask gets the card's shape (white), where the export blurs the
    picture behind it."""
    with Image.open(png) as src:
        text = src.convert("RGBA")
    box = text.getchannel("A").getbbox()
    if box is None:
        return mask
    text = text.crop(box)
    pad_x, pad_y = max(12, round(font_size * 0.45)), max(8, round(font_size * 0.28))
    width, height = text.width + 2 * pad_x, text.height + 2 * pad_y
    radius = max(8, round(font_size * 0.35))
    card = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(card)
    draw.rounded_rectangle([0, 0, width - 1, height - 1], radius=radius,
                           fill=(15, 13, 13, round(opacity * 2.55)),
                           outline=(255, 255, 255, 36), width=max(1, font_size // 40))
    card.alpha_composite(text, (pad_x, pad_y))
    card.save(png, format="PNG")
    shape = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    ImageDraw.Draw(shape).rounded_rectangle([0, 0, width - 1, height - 1], radius=radius, fill=(255, 255, 255, 255))
    mask.parent.mkdir(parents=True, exist_ok=True)
    shape.save(mask, format="PNG")
    return mask
