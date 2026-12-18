from backend.models import AppSettings, CaptionBox, ScreenNote


def test_old_saved_notes_and_boxes_still_load():
    note = ScreenNote.model_validate({"start_sec": 0, "end_sec": 1, "zh_text": "字"})
    assert (note.role, note.placement, note.h_pct) == ("", "in_place", 0)
    box = CaptionBox.model_validate(dict(start_sec=0, end_sec=1, x_pct=0, y_pct=0, w_pct=0.1, h_pct=0.1))
    assert box.role == ""
    settings = AppSettings()
    assert settings.vision_judge is True and settings.vision_model == "qwen2.5vl:7b"


import json
from io import BytesIO

import httpx
from PIL import Image

from backend.pipeline.vision_judge import Verdict, VisionJudge, mark_frame, pick_frames


def _block(y=0.4):
    return dict(x0=0.2, y0=y, x1=0.8, y1=y + 0.04, text="字幕", han="字幕", score=0.99, size=0.04, color="", lines=[{}])


def _track(best_frame, y=0.4):
    block = _block(y)
    return dict(first=best_frame, last=best_frame, samples=[(best_frame, block)], best=block)


def _frames(tmp_path, n, size=(540, 960)):
    paths = []
    for i in range(n):
        paths.append(tmp_path / f"f{i:03d}.jpg")
        Image.new("RGB", size, "gray").save(paths[-1])
    return paths


class Reply:
    def __init__(self, items):
        self.items = items

    def raise_for_status(self):
        pass

    def json(self):
        content = self.items if isinstance(self.items, str) else json.dumps(self.items)
        return {"message": {"content": content}}


def test_pick_frames_covers_every_track_once_and_caps_at_limit():
    assert len(pick_frames([_track(i) for i in range(40)], limit=30)) == 30
    assert pick_frames([_track(5, 0.2), _track(5, 0.6)]) == [(5, [0, 1])]


def test_mark_frame_downscales_to_896(tmp_path):
    # Fewer image tokens: the model answers about twice as fast and the marked text stays readable.
    path, = _frames(tmp_path, 1, (2160, 3840))
    with Image.open(BytesIO(mark_frame(path, [(1, (0.2, 0.4, 0.8, 0.44))]))) as img:
        assert max(img.size) == 896


def test_judge_looks_at_12_frames_at_most_and_keeps_the_model_loaded(tmp_path):
    frames = _frames(tmp_path, 20)
    bodies = []

    def post(url, json, timeout):
        bodies.append(json)
        return Reply([])

    VisionJudge("http://x", "m", post=post).judge([_track(i) for i in range(20)], frames)
    assert len(bodies) == 12
    assert bodies[0]["keep_alive"] == "30m"  # 10 videos in a row: load the model once


def test_judge_stops_when_its_time_is_up(tmp_path):
    frames = _frames(tmp_path, 6)
    clock = iter([0, 0, 50, 100, 200, 300, 400, 500])
    calls = []

    def post(*a, **k):
        calls.append(1)
        return Reply([])

    judge = VisionJudge("http://x", "m", post=post, clock=lambda: next(clock))
    judge.judge([_track(i) for i in range(6)], frames)
    assert len(calls) == 3  # started at 0, 50 and 100 s; the 4th would start past the 150 s budget
    assert "hết giờ" in judge.message


def test_judge_maps_numbers_back_to_tracks(tmp_path):
    frames = _frames(tmp_path, 3)
    reply = [{"n": 1, "role": "label", "blur": True, "translate": False, "placement": "above", "confidence": 0.9}]
    judge = VisionJudge("http://x", "m", post=lambda *a, **k: Reply(reply))
    assert judge.judge([_track(2)], frames) == {0: Verdict("label", True, False, "above", 0.9)}
    assert judge.message == "AI đã phán đoán 1 vùng chữ"


def test_malformed_reply_and_unknown_numbers_are_ignored(tmp_path):
    frames = _frames(tmp_path, 2)
    for reply in ("not json", [{"n": 99, "role": "caption", "blur": True, "translate": True,
                                 "placement": "in_place", "confidence": 1}]):
        assert VisionJudge("http://x", "m", post=lambda *a, **k: Reply(reply)).judge([_track(1)], frames) == {}


def test_stops_after_connection_refused_and_keeps_earlier_verdicts(tmp_path):
    frames = _frames(tmp_path, 4)
    calls = []

    def post(*a, **k):
        calls.append(1)
        if len(calls) > 2:
            raise httpx.ConnectError("refused")
        return Reply([{"n": 1, "role": "caption", "blur": True, "translate": True, "placement": "in_place",
                       "confidence": 0.8}])

    judge = VisionJudge("http://x", "m", post=post)
    verdicts = judge.judge([_track(i) for i in range(4)], frames)
    assert sorted(verdicts) == [0, 1] and len(calls) == 3
    assert judge.message.startswith("AI dừng giữa chừng")


def test_available_accepts_latest_tag():
    def tags(names):
        return lambda *a, **k: type("R", (), {"raise_for_status": lambda s: None,
                                              "json": lambda s: {"models": [{"name": n} for n in names]}})()
    assert VisionJudge("http://x", "qwen2.5vl", get=tags(["qwen2.5vl:latest"])).available()
    judge = VisionJudge("http://x", "qwen2.5vl:7b", get=tags(["qwen2.5:7b"]))
    assert not judge.available() and "ollama pull qwen2.5vl:7b" in judge.message


def test_two_timeouts_in_a_row_stop_the_judge(tmp_path):
    frames = _frames(tmp_path, 6)
    calls = []

    def post(*a, **k):
        calls.append(1)
        raise httpx.ReadTimeout("slow")

    judge = VisionJudge("http://x", "m", post=post)
    assert judge.judge([_track(i) for i in range(6)], frames) == {}
    assert len(calls) == 2
    assert judge.message == "AI dừng giữa chừng: quá chậm"


def test_unreadable_frame_does_not_raise(tmp_path):
    frames = _frames(tmp_path, 2)
    frames[1].write_bytes(b"not a jpeg")
    reply = [{"n": 1, "role": "label", "blur": True, "translate": False, "placement": "above", "confidence": 0.9}]
    judge = VisionJudge("http://x", "m", post=lambda *a, **k: Reply(reply))
    assert judge.judge([_track(0), _track(1, 0.6)], frames) == {0: Verdict("label", True, False, "above", 0.9)}
