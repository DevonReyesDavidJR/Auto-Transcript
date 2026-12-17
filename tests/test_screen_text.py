import subprocess

from PIL import Image, ImageDraw
import pytest

from backend.models import ScreenNote, Segment
from backend.pipeline.screen_text import (
    build_notes, caption_boxes, caption_texts, compose_blur_masks, compose_note_strips, scan_screen,
    split_captions,
)
from backend.pipeline.video import render_shorts_video


def line(text, y=0.4, size=0.08, score=0.99, height=0.04):
    return dict(text=text, han=text, score=score, size=size, x0=0.2, y0=y, x1=0.8, y1=y + height)


SAID = [Segment(index=i, start_sec=i * 2, end_sec=i * 2 + 2, zh_text=zh)
        for i, zh in enumerate(("今天去老王面馆", "这家店开了三十年", "味道真的非常好"))]


def test_captions_are_split_from_signs_even_when_the_sign_is_spoken():
    frames = [[line(s.zh_text, y=0.8), line("老王面馆")] for s in SAID for _ in range(4)]
    frames[1][0] = line("误读", y=0.8)  # a misheard caption still sits in the caption row
    captions, rest = split_captions(frames, 0.5, SAID)
    assert all(len(c) == 1 and c[0]["y0"] == 0.8 for c in captions)
    assert {l["text"] for lines in rest for l in lines} == {"老王面馆"}
    assert split_captions([[line("老王面馆")]] * 4, 0.5, SAID)[0] == [[]] * 4  # nothing to blur


def test_caption_boxes_follow_the_text_and_start_one_sample_early():
    frames = [[], [], [line("上面", y=0.1)], [line("上面", y=0.1)], [line("下面", y=0.8)], []]
    first, second = caption_boxes(frames, 0.5)
    assert (first.start_sec, first.end_sec, second.start_sec, second.end_sec) == (0.5, 2.0, 1.5, 2.5)
    assert first.y_pct < 0.1 < 0.14 < first.y_pct + first.h_pct and second.y_pct > 0.75


def test_only_text_the_video_wants_seen_gets_a_note():
    frames = [[line("欢迎光临", y=0.3), line("粤强胶带", y=0.5, size=0.04), line("老王面馆", y=0.6, size=0.04),
               line("刘器昆", y=0.2, score=0.91), line("抖音精选", y=0.05)]] * 4 + [[line("一闪而过")]] + [[]] * 20
    notes = build_notes(frames, 0.5, SAID)
    assert {n.zh_text for n in notes} == {"欢迎光临", "老王面馆"}  # large and held, or small but spoken


def test_note_length_is_capped_and_never_covers_a_sign_at_the_top():
    note, = build_notes([[line("欢迎光临", y=0.05, height=0.1)]] * 40, 0.5, [])
    assert note.end_sec == 8.0
    assert note.y_pct == pytest.approx(0.16)
    crowd = [[line(w, y=0.3 + i / 10) for i, w in enumerate(("牛肉拉面", "营业时间", "禁止吸烟"))]] * 4
    assert len(build_notes(crowd, 0.5, [])) == 2


def frame_at(video, at, tmp_path):
    path = tmp_path / "f.png"
    subprocess.run(["ffmpeg", "-y", "-ss", str(at), "-i", str(video), "-frames:v", "1", str(path)],
                   check=True, capture_output=True)
    with Image.open(path) as img:
        return img.convert("L")


def test_rendered_blur_and_notes_appear_only_in_their_window(tmp_path):
    raw = tmp_path / "raw.mp4"
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i",
                    "color=black:size=540x960:rate=10:duration=4,drawbox=x=200:y=700:w=20:h=20:color=white:t=fill",
                    str(raw)], check=True, capture_output=True)
    pngs = []
    for i in range(2):
        pngs.append(tmp_path / f"n{i}.png")
        Image.new("RGBA", (200, 60), (255, 255, 255, 255)).save(pngs[-1])
    notes = [ScreenNote(start_sec=1, end_sec=2 + i, zh_text="字", th_text="ก") for i in range(2)]
    strips = compose_note_strips(notes, pngs, 540, 960, tmp_path)
    assert [(s, e) for _, s, e in strips] == [(1, 2), (2, 3)]
    boxes = caption_boxes([[], [], [], [line("字幕", y=0.72)], [], [], [], []], 0.5)  # 1.0 to 2.0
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
    captions, notes, _ = scan_screen(raw, [Segment(index=0, start_sec=0, end_sec=3, zh_text="今天我们来吃面")])
    assert [n.zh_text for n in notes] == ["欢迎光临"]
    assert len(captions) == 1 and captions[0].y_pct < 800 / 960 < captions[0].y_pct + captions[0].h_pct


STEPS = ("黑虎虾去头去脚", "再用刀开深一点", "加少许黑胡椒和盐")


def test_unspoken_captions_are_blurred_and_read():
    """ASMR and music videos: caption text that keeps changing in one row is a caption, said aloud or not."""
    frames = [[line(t, y=0.8), line("老王面馆")] for t in STEPS for _ in range(4)]
    captions, rest = split_captions(frames, 0.5, [])
    assert all(len(c) == 1 and c[0]["y0"] == 0.8 for c in captions)
    assert {l["text"] for lines in rest for l in lines} == {"老王面馆"}  # a sign keeps its words
    assert caption_texts(captions, 0.5, []) == [(0.0, 2.0, STEPS[0]), (2.0, 4.0, STEPS[1]), (4.0, 6.0, STEPS[2])]


def test_caption_texts_skip_what_is_spoken_and_flickers():
    frames = [[line(s.zh_text, y=0.8)] for s in SAID for _ in range(4)]
    frames.append([line("一闪而过", y=0.8)])
    assert caption_texts(frames, 0.5, SAID[:2]) == [(4.0, 6.0, SAID[2].zh_text)]
