from pathlib import Path

from fastapi.testclient import TestClient

from backend.models import DouyinVideoMeta, Segment
from backend.pipeline.srt import to_srt


def test_srt_lines_end_when_the_next_begins_and_skip_untranslated_ones():
    segments = [
        Segment(index=2, start_sec=3725.5, end_sec=3727.0, zh_text="再见", th_text="Goodbye"),
        Segment(index=0, start_sec=0.0, end_sec=2.8, zh_text="你好", th_text="Hello\nthere"),
        Segment(index=1, start_sec=2.5, end_sec=3.0, zh_text="谢谢", th_text="谢谢"),  # left in Chinese
        Segment(index=3, start_sec=3730.0, end_sec=3731.0, zh_text="啊", th_text="  "),
    ]
    assert to_srt(segments) == (
        "1\n00:00:00,000 --> 00:00:02,800\nHello\nthere\n\n"
        "2\n01:02:05,500 --> 01:02:07,000\nGoodbye\n")
    assert to_srt([]) == ""


def test_save_srt_writes_beside_the_export_and_refuses_without_translation(tmp_path, monkeypatch):
    from backend.api.app import create_app

    shown = []
    monkeypatch.setattr("backend.api.app._show_folder", lambda target, select=False: shown.append(target))
    app = create_app(root_dir=tmp_path)
    db = app.state.db
    with TestClient(app) as client:
        vid = db.upsert_video(DouyinVideoMeta(douyin_id="777", title="t", like_count=1, duration_sec=5.0))
        assert client.post(f"/api/videos/{vid}/srt").status_code == 400  # nothing translated yet
        db.replace_segments(vid, [Segment(index=0, start_sec=1.0, end_sec=2.0, zh_text="你好", th_text="สวัสดี")])
        out = tmp_path / "exports" / "ไก่ทอด.mp4"
        out.parent.mkdir(parents=True)
        out.write_bytes(b"mp4")
        db.update_video_status(vid, "exported", output_path=str(out))
        res = client.post(f"/api/videos/{vid}/srt")
        assert res.status_code == 200 and res.json()["path"] == str(out.with_suffix(".srt"))
        assert Path(res.json()["path"]).read_text(encoding="utf-8").startswith("1\n00:00:01,000 --> 00:00:02,000\n")
        assert shown == [out.with_suffix(".srt")]
        assert client.post("/api/videos/999/srt").status_code == 404
