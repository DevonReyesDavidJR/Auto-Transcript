import subprocess

from PIL import Image, ImageDraw
import pytest

from backend.models import ScreenNote, Segment
from backend.pipeline.screen_text import (
    compose_blur_masks, compose_note_strips, scan_screen, text_blocks, text_tracks, track_boxes, track_notes,
)
from backend.pipeline.video import render_shorts_video


def line(text, y=0.4, size=0.04, score=0.99, height=0.04, x0=0.2, x1=0.8, color="#FFFFFF"):
    return dict(text=text, han=text, score=score, size=size, x0=x0, y0=y, x1=x1, y1=y + height, color=color)


SAID = [Segment(index=i, start_sec=i * 2, end_sec=i * 2 + 2, zh_text=zh)
        for i, zh in enumerate(("今天去老王面馆", "这家店开了三十年", "味道真的非常好"))]


def test_every_text_is_blurred_and_only_unspoken_text_is_translated_in_place():
    """Captions, small labels on one side, signs: all blurred where they are, one Thai each, in place."""
    frames = [[line(s.zh_text, y=0.8), line("营业时间", y=0.3, x0=0.6, x1=0.9, color="#F7E912"),
               line("抖掉多余的淀粉", y=0.45, size=0.016, height=0.016, x0=0.7, x1=0.95)] for s in SAID for _ in range(4)]
    tracks = text_tracks(frames, 0.5)
    assert len(tracks) == 5  # three captions, the sign, the label
    boxes = track_boxes(tracks, 0.5)
    assert {round(b.y_pct, 2) for b in boxes} == {0.79, 0.29, 0.45}
    notes = track_notes(tracks, 0.5, SAID)
    assert [n.zh_text for n in notes] == ["营业时间", "抖掉多余的淀粉"]  # the captions are said: the subtitle has them
    sign, label = notes
    assert (sign.kind, sign.x_pct, sign.y_pct, sign.color, sign.end_sec) == ("caption", 0.75, 0.32, "#F7E912", 6.0)
    assert label.x_pct == 0.825 and label.size == 0.016


def test_a_stacked_list_is_one_text():
    rows = [line(t, y=0.3 + k * 0.045, x0=0.6, x1=0.7) for k, t in enumerate(("蒜片", "姜片", "生抽2", "耗油1"))]
    block, = text_blocks(rows)
    assert block["text"] == "蒜片 姜片 生抽2 耗油1" and block["y0"] == 0.3
    note, = track_notes(text_tracks([rows] * 3, 0.5), 0.5, [])
    assert note.zh_text == "蒜片 姜片 生抽2 耗油1"


def test_misreads_flickers_and_fine_print_are_left_alone():
    frames = [[line("树叶", score=0.85)], [line("一闪", y=0.6)], [line("小字", size=0.008)], [line("抖音号123")], []]
    tracks = text_tracks(frames, 0.5)
    assert [t["best"]["text"] for t in tracks] == ["一闪"]  # sure enough to blur
    assert track_notes(tracks, 0.5, []) == []  # but half a second is no text to translate


def test_a_caption_that_changes_its_words_starts_a_new_note():
    frames = [[line(t, y=0.8)] for t in STEPS for _ in range(4)]
    notes = track_notes(text_tracks(frames, 0.5), 0.5, [])
    assert [(n.start_sec, n.end_sec, n.zh_text) for n in notes] == [(0.0, 2.0, STEPS[0]), (2.0, 4.0, STEPS[1]), (4.0, 6.0, STEPS[2])]


def test_boxes_follow_the_text_and_start_one_sample_early():
    frames = [[], [], [line("上面", y=0.1)], [line("上面", y=0.1)], [line("下面", y=0.8)], [line("下面", y=0.8)]]
    first, second = track_boxes(text_tracks(frames, 0.5), 0.5)
    assert (first.start_sec, first.end_sec, second.start_sec, second.end_sec) == (0.5, 2.0, 1.5, 3.0)
    assert first.y_pct < 0.1 < 0.14 < first.y_pct + first.h_pct and second.y_pct > 0.75


def test_notes_are_placed_where_their_text_was_and_never_on_each_other(tmp_path):
    pngs = []
    for i in range(3):
        pngs.append(tmp_path / f"n{i}.png")
        Image.new("RGBA", (100, 40), (255, 255, 255, 255)).save(pngs[-1])
    notes = [ScreenNote(start_sec=0, end_sec=1, zh_text="字", th_text="ก", kind="caption", x_pct=x, y_pct=y)
             for x, y in ((0.2, 0.3), (0.25, 0.31), (0.8, 0.3))]
    (strip, _, _), = compose_note_strips(notes, pngs, 500, 1000, tmp_path)
    with Image.open(strip) as img:
        alpha = img.getchannel("A")
    assert alpha.getpixel((100, 300)) and alpha.getpixel((400, 300))  # in place, left and right
    assert alpha.getpixel((125, 345))  # the one that would cover the first moves just below it


def frame_at(video, at, tmp_path):
    path = tmp_path / "f.png"
    subprocess.run(["ffmpeg", "-y", "-ss", str(at), "-i", str(video), "-frames:v", "1", str(path)],
                   check=True, capture_output=True)
    with Image.open(path) as img:
        return img.convert("L")


def test_rendered_blur_and_notes_appear_only_in_their_window(tmp_path):
    raw = tmp_path / "raw.mp4"
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i",
                    "color=black:size=540x960:rate=10:duration=4,drawbox=x=208:y=708:w=4:h=4:color=white:t=fill",
                    str(raw)], check=True, capture_output=True)
    pngs = []
    for i in range(2):
        pngs.append(tmp_path / f"n{i}.png")
        Image.new("RGBA", (200, 60), (255, 255, 255, 255)).save(pngs[-1])
    notes = [ScreenNote(start_sec=1, end_sec=2 + i, zh_text="字", th_text="ก") for i in range(2)]
    strips = compose_note_strips(notes, pngs, 540, 960, tmp_path)
    assert [(s, e) for _, s, e in strips] == [(1, 2), (2, 3)]
    boxes = track_boxes(text_tracks([[], [], [], [line("字幕", y=0.72)], [], [], [], []], 0.5), 0.5)  # 1.0 to 2.0
    masks = compose_blur_masks(boxes, 540, 960, tmp_path)
    subtitle = tmp_path / "sub.png"
    Image.new("RGBA", (300, 30), (255, 255, 255, 255)).save(subtitle)
    for subs in ([], [(subtitle, 0.0, 4.0)]):
        out = render_shorts_video(raw, [], subs, tmp_path / "out.mp4", sub_y_pct=0.9, note_pngs=strips, blur_masks=masks)
        shot = {at: frame_at(out, at, tmp_path) for at in (0.5, 1.5, 2.5, 3.6)}
        lit = lambda at, y, x=270: shot[at].getpixel((x, y)) > 128
        assert [lit(at, 100) for at in shot] == [False, True, True, False]
        assert [lit(at, 170) for at in shot] == [False, True, False, False]
        assert [lit(at, 710, 210) for at in shot] == [True, False, True, True]  # blurred only while captioned
        assert lit(1.5, 850) is bool(subs)  # sub_y_pct=0.9 is its bottom edge (864), 30 px tall


def test_scan_reads_a_real_frame(tmp_path):
    """Runs the bundled OCR model, so a broken install on Windows fails here."""
    from pathlib import Path
    from PIL import ImageFont

    font = next((f for f in ("/System/Library/Fonts/STHeiti Medium.ttc", "C:/Windows/Fonts/msyh.ttc",
                             "C:/Windows/Fonts/simsun.ttc") if Path(f).is_file()), None)
    if font is None:
        pytest.skip("no Chinese font")
    img = Image.new("RGB", (540, 960), "white")
    draw = ImageDraw.Draw(img)
    draw.text((100, 300), "欢迎光临", font=ImageFont.truetype(font, 70), fill="black")
    draw.text((100, 800), "今天我们来吃面", font=ImageFont.truetype(font, 40), fill="black")
    img.save(tmp_path / "f.png")
    raw = tmp_path / "raw.mp4"
    subprocess.run(["ffmpeg", "-y", "-loop", "1", "-i", str(tmp_path / "f.png"), "-t", "3", "-pix_fmt", "yuv420p",
                    str(raw)], check=True, capture_output=True)
    captions, notes = scan_screen(raw, [Segment(index=0, start_sec=0, end_sec=3, zh_text="今天我们来吃面")])
    assert [n.zh_text for n in notes] == ["欢迎光临"]
    assert len(captions) == 2 and any(c.y_pct < 800 / 960 < c.y_pct + c.h_pct for c in captions)


STEPS = ("黑虎虾去头去脚", "再用刀开深一点", "加少许黑胡椒和盐")


def _judged(verdict, y=0.4, score=0.9):
    frames = [[line("营业时间", y=y, score=score)]] * 4
    track, = text_tracks(frames, 0.5)
    track["verdict"] = verdict
    return track


def test_judge_can_drop_misreads_and_watermarks_but_not_captions():
    from backend.pipeline.vision_judge import Verdict
    assert track_boxes([_judged(Verdict("not_text", False, False, "in_place", 0.9))], 0.5) == []
    assert track_boxes([_judged(Verdict("watermark", False, False, "in_place", 0.8))], 0.5) == []
    assert len(track_boxes([_judged(Verdict("not_text", False, False, "in_place", 0.5))], 0.5)) == 1
    box, = track_boxes([_judged(Verdict("caption", False, True, "in_place", 0.9))], 0.5)  # blur wins
    assert box.role == "caption"


def test_text_the_ocr_is_sure_of_stays_blurred_whatever_the_judge_calls_it():
    from backend.pipeline.vision_judge import Verdict
    # 是梦 on screen for 0.4 s: one frame for the judge, who calls it a pattern; the OCR read it at 1.0
    assert len(track_boxes([_judged(Verdict("not_text", False, False, "in_place", 0.95), score=0.99)], 0.4)) == 1
    assert track_boxes([_judged(Verdict("watermark", False, False, "in_place", 0.9), score=0.99)], 0.4) == []


def test_captions_shown_for_under_a_second_are_sampled(tmp_path):
    from backend.pipeline import screen_text

    assert screen_text._EVERY_SEC <= 0.4  # a 0.4 s caption is always seen at least once
    assert screen_text._MAX_FRAMES * screen_text._EVERY_SEC >= 600  # at that pace up to 10 minutes


def test_judge_decides_translation_and_placement():
    from backend.pipeline.vision_judge import Verdict
    assert track_notes([_judged(Verdict("label", True, False, "in_place", 0.9))], 0.5, []) == []
    note, = track_notes([_judged(Verdict("title", True, True, "above", 0.9))], 0.5, [])
    assert (note.role, note.placement) == ("title", "above") and note.h_pct > 0


def test_no_text_means_no_judge_call(tmp_path, monkeypatch):
    import backend.pipeline.screen_text as st

    class Boom:
        message = ""

        def judge(self, *a):
            raise AssertionError("judge called with no text")

    monkeypatch.setattr(st, "read_frame", lambda p: [])
    monkeypatch.setattr(st, "probe_media_duration", lambda v: 2.0)
    monkeypatch.setattr(st, "sample_frames", lambda v, d, e: [d / "a.jpg", d / "b.jpg"])
    assert scan_screen(tmp_path / "v.mp4", [], judge=Boom()) == ([], [])


def test_spoken_subtitles_are_not_sent_to_the_judge(tmp_path, monkeypatch):
    import backend.pipeline.screen_text as st
    from backend.models import Segment

    def line(text, y):
        return dict(text=text, score=0.99, size=0.04, x0=0.2, y0=y, x1=0.8, y1=y + 0.04, color="", han=text)

    spoken, sign = "今天教大家做红烧肉", "老王饭店"
    monkeypatch.setattr(st, "read_frame", lambda p: [line(spoken, 0.8), line(sign, 0.1)])
    monkeypatch.setattr(st, "probe_media_duration", lambda v: 3.0)
    monkeypatch.setattr(st, "sample_frames", lambda v, d, e: [d / f"{i}.jpg" for i in range(6)])
    seen = []

    class Judge:
        message = ""

        def judge(self, tracks, frames):
            seen.extend(t["best"]["han"] for t in tracks)
            return {}

    segments = [Segment(index=0, start_sec=0, end_sec=3, zh_text=spoken)]
    boxes, _ = scan_screen(tmp_path / "v.mp4", segments, judge=Judge())
    # The spoken line is already decided (blur, no Thai note): only the sign costs a model call.
    assert seen == [sign]
    assert len({round(b.y_pct, 1) for b in boxes}) == 2  # both still blurred


def test_thai_always_sits_on_the_blurred_text_whatever_the_placement(tmp_path):
    png = tmp_path / "n.png"
    Image.new("RGBA", (100, 40), (255, 255, 255, 255)).save(png)

    def top_of(placement, y=0.5):
        note = ScreenNote(start_sec=0, end_sec=1, zh_text="字", th_text="ก", kind="caption", y_pct=y,
                          h_pct=0.04, placement=placement)
        (strip, _, _), = compose_note_strips([note], [png], 500, 1000, tmp_path)
        with Image.open(strip) as img:
            return img.getchannel("A").getbbox()[1]

    # The owner wants the Thai on the blurred Chinese, never moved off it (it ran off the picture).
    assert top_of("above") == top_of("below") == top_of("in_place") == 480


def test_ocr_uses_the_graphics_card_on_windows_only_when_it_is_faster(monkeypatch):
    import time
    from backend.pipeline import screen_text

    made = []

    class Fake:
        def __init__(self, params):
            self.dml = params.get("EngineConfig.onnxruntime.use_dml", False)
            if self.dml and made and made[0] == "broken":
                raise RuntimeError("no DirectML")
            self.delay = 0.0 if self.dml == (made[0] == "fast") else 0.02

        def __call__(self, image):
            time.sleep(self.delay)

    monkeypatch.setattr("rapidocr.RapidOCR", Fake)
    monkeypatch.setattr(screen_text.platform, "system", lambda: "Windows")
    for case, gpu in (("fast", True), ("slow", False), ("broken", False)):
        made[:] = [case]
        screen_text._engine.cache_clear()
        assert screen_text._engine().dml is gpu, case
    monkeypatch.setattr(screen_text.platform, "system", lambda: "Linux")
    made[:] = ["fast"]
    screen_text._engine.cache_clear()
    assert screen_text._engine().dml is False
    screen_text._engine.cache_clear()


def test_unchanged_frames_are_read_once_and_a_new_subtitle_is_read_again(tmp_path, monkeypatch):
    import numpy as np
    from PIL import Image, ImageDraw
    import backend.pipeline.screen_text as st

    rng = np.random.default_rng(1)
    base = Image.fromarray(rng.integers(40, 200, (1280, 720, 3), dtype=np.uint8))

    def frame(name, subtitle=None, noise=0):
        img = base.copy()
        if noise:  # what JPEG and a still camera add between two frames of the same picture
            arr = np.asarray(img).astype(int) + rng.integers(-noise, noise + 1, (1280, 720, 3))
            img = Image.fromarray(arr.clip(0, 255).astype(np.uint8))
        if subtitle:
            ImageDraw.Draw(img).rectangle(subtitle, fill="white")
        path = tmp_path / name
        img.save(path, quality=90)
        return path

    paths = [frame("0.jpg"), frame("1.jpg", noise=3), frame("2.jpg", noise=3),
             frame("3.jpg", subtitle=(300, 1050, 420, 1090)), frame("4.jpg", subtitle=(300, 1050, 420, 1090))]
    read = []
    monkeypatch.setattr(st, "read_frame", lambda p: read.append(p.name) or [dict(text=p.name)])
    frames = st.read_frames(paths)
    assert read == ["0.jpg", "3.jpg"]
    assert [f[0]["text"] for f in frames] == ["0.jpg", "0.jpg", "0.jpg", "3.jpg", "3.jpg"]
    frames[1][0]["text"] = "changed"  # each frame owns its lines
    assert frames[0][0]["text"] == "0.jpg"


def test_frames_that_cannot_be_compared_are_all_read(tmp_path, monkeypatch):
    import backend.pipeline.screen_text as st

    read = []
    monkeypatch.setattr(st, "read_frame", lambda p: read.append(p.name) or [])
    st.read_frames([tmp_path / "a.jpg", tmp_path / "b.jpg"])
    assert read == ["a.jpg", "b.jpg"]


DIALOGUE = ("我叫林雨", "来韩国的第一天", "我遇见了我的室友", "大家都叫她冰山美人")


def test_burned_in_subtitles_become_the_lines_to_translate():
    """Subtitles low in the picture that the speech matches are the lines, at their own times: the speech
    recogniser's mishearing (浴室有 for 室友) and its own cuts are left behind."""
    from backend.pipeline.screen_text import caption_segments

    frames = []
    for text in DIALOGUE:
        frames += [[line(text, y=0.85), line("营业时间", y=0.2)]] * 5
    frames[17] = []  # a hand passes over the third subtitle for one sample
    heard = [Segment(index=0, start_sec=0.1, end_sec=4.2, zh_text="我叫林雨来韩国的第一天"),
             Segment(index=1, start_sec=4.3, end_sec=8.0, zh_text="我遇见了我的浴室有大家都叫她冰山美人")]
    lines = caption_segments(text_tracks(frames, 0.4), 0.4, heard)
    assert [(s.index, s.start_sec, s.end_sec, s.zh_text) for s in lines] == [
        (0, 0.0, 2.0, DIALOGUE[0]), (1, 2.0, 4.0, DIALOGUE[1]), (2, 4.0, 6.0, DIALOGUE[2]), (3, 6.0, 8.0, DIALOGUE[3])]


def test_without_burned_in_subtitles_the_speech_stays_the_source():
    from backend.pipeline.screen_text import caption_segments

    said = [Segment(index=0, start_sec=0, end_sec=8, zh_text="今天给大家做一道红烧肉")]
    signs = [[line(t, y=0.85)] * 1 for t in ("黑虎虾去头去脚", "再用刀开深一点", "加少许黑胡椒和盐") for _ in range(5)]
    assert caption_segments(text_tracks(signs, 0.4), 0.4, said) == []  # low text, but not what is said
    top = [[line(t, y=0.3)] for t in DIALOGUE for _ in range(5)]
    assert caption_segments(text_tracks(top, 0.4), 0.4, [Segment(
        index=0, start_sec=0, end_sec=8, zh_text="".join(DIALOGUE))]) == []  # said, but titles up top
    two = [[line(t, y=0.85)] for t in DIALOGUE[:2] for _ in range(5)]
    assert caption_segments(text_tracks(two, 0.4), 0.4, [Segment(
        index=0, start_sec=0, end_sec=4, zh_text="".join(DIALOGUE[:2]))]) == []  # two lines are no subtitles
    assert caption_segments(text_tracks(top, 0.4), 0.4, []) == []  # silence is handled elsewhere


def test_the_korean_line_over_a_chinese_subtitle_is_blurred_with_it():
    from backend.pipeline.screen_text import with_companions

    korean = dict(x0=0.35, y0=0.80, x1=0.65, y1=0.84, size=0.04)
    sign = dict(x0=0.05, y0=0.80, x1=0.15, y1=0.84, size=0.04)  # elsewhere on the same row
    up_top = dict(x0=0.35, y0=0.20, x1=0.65, y1=0.24, size=0.04)
    chinese, title = line("崔阿姨吗", y=0.85, x0=0.4, x1=0.6), line("宿舍", y=0.25, x0=0.4, x1=0.6)
    with_companions([chinese, title], [korean, sign, dict(up_top, y0=0.15, y1=0.19)])
    assert (chinese["x0"], chinese["y0"], chinese["x1"], chinese["y1"]) == (0.35, 0.80, 0.65, 0.89)
    assert (title["y0"], title["y1"]) == (0.25, 0.29)  # only subtitles low in the picture take their neighbours
