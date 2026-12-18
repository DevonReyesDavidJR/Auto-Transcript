from pathlib import Path


def test_painter_launches_chromium_once_for_every_group(tmp_path, monkeypatch):
    from backend.pipeline import subtitles

    launches = []

    class Page:
        def set_default_timeout(self, ms): pass
        def set_content(self, html): pass
        def evaluate(self, js, arg=None): pass
        def locator(self, sel): return self
        def screenshot(self, path, omit_background): Path(path).write_bytes(b"png")
        def close(self): pass

    class Browser:
        def new_page(self, **kw): return Page()
        def close(self): pass

    class Chromium:
        def launch(self, **kw):
            launches.append(kw)
            return Browser()

    class PW:
        chromium = Chromium()
        def stop(self): pass

    class Starter:
        def start(self): return PW()

    monkeypatch.setattr(subtitles, "_playwright_starter", lambda: Starter())
    monkeypatch.setattr(subtitles, "_pillow_shapes_thai", lambda: False)
    font = subtitles.Path(subtitles.__file__)  # any file: the fake page never reads it
    seen = []
    painter = subtitles.SubtitlePainter(on_item=lambda: seen.append(1))
    try:
        for size in (30, 40, 50):
            out = tmp_path / f"n{size}.png"
            painter.paint([("สวัสดี", out)], frame_width=600, font_path=font, font_size=size)
            assert out.read_bytes() == b"png"
    finally:
        painter.close()
    assert len(launches) == 1
    assert len(seen) == 3


def test_painter_draws_with_pillow_when_chromium_cannot_start(tmp_path, monkeypatch):
    from backend.pipeline import subtitles

    class Broken:
        def start(self): raise RuntimeError("no browser")

    monkeypatch.setattr(subtitles, "_playwright_starter", lambda: Broken())
    monkeypatch.setattr(subtitles, "_pillow_shapes_thai", lambda: False)
    drawn = []
    monkeypatch.setattr(subtitles, "render_subtitle_png", lambda text, out, **kw: drawn.append(text) or out)
    painter = subtitles.SubtitlePainter()
    painter.paint([("ก", tmp_path / "a.png"), ("ข", tmp_path / "b.png")], frame_width=600,
                  font_path=tmp_path / "f.ttf", font_size=40)
    painter.paint([("ค", tmp_path / "c.png")], frame_width=600, font_path=tmp_path / "f.ttf", font_size=40)
    painter.close()
    assert drawn == ["ก", "ข", "ค"]


def test_pillow_with_harfbuzz_draws_without_starting_chromium(tmp_path, monkeypatch):
    from backend.pipeline import subtitles

    def no_browser():
        raise AssertionError("Chromium started")

    monkeypatch.setattr(subtitles, "_playwright_starter", no_browser)
    monkeypatch.setattr(subtitles, "_pillow_shapes_thai", lambda: True)
    drawn = []
    monkeypatch.setattr(subtitles, "render_subtitle_png", lambda text, out, **kw: drawn.append(text) or out)
    seen = []
    painter = subtitles.SubtitlePainter(on_item=lambda: seen.append(1))
    painter.paint([("ก", tmp_path / "a.png")], frame_width=600, font_path=tmp_path / "f.ttf", font_size=40)
    painter.close()
    assert drawn == ["ก"] and seen == [1]


def test_long_text_shrinks_and_stops_at_every_font_size():
    import threading
    from backend.config import SUBTITLE_FONT
    from backend.pipeline.subtitles import subtitle_layout

    text = "วันนี้เราจะมาสอนทำหมูสามชั้นตุ๋นซีอิ๊วแบบง่ายๆ ที่บ้านกันนะครับ ใส่น้ำตาลกรวดสองช้อน"
    sizes = {}

    def run():
        for size in range(16, 80):
            sizes[size] = subtitle_layout(text, SUBTITLE_FONT, size, 200)[1]

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(30)
    assert not worker.is_alive(), f"stuck after size {max(sizes, default=None)}"
    assert all(round(size * 0.75) <= got <= size for size, got in sizes.items())
