"""Vietnamese subtitles: a third language next to Thai and English, chosen per video."""
from pathlib import Path

from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.models import DouyinVideoMeta, ScreenNote, Segment
from backend.pipeline import dub, vision_judge
from backend.pipeline.orchestrator import LANG_SUFFIX, PipelineOrchestrator
from backend.providers.ai import local, translate


def _seg(zh, out):
    return Segment(index=0, start_sec=0, end_sec=1, zh_text=zh, th_text=out)


def test_the_translators_ask_for_vietnamese_and_check_they_got_it():
    prompt = translate.llm_prompt("vi")
    assert "Vietnamese" in prompt and "th_text" in prompt
    assert translate.is_translation(_seg("你为什么在这里", "Sao anh lại ở đây"), "vi")
    assert translate.is_translation(_seg("走吧", "Đi thôi"), "vi")
    assert not translate.is_translation(_seg("你为什么在这里", "你为什么在这里"), "vi")
    assert not translate.is_translation(_seg("你为什么在这里", "ทำไมคุณอยู่ที่นี่"), "vi")


def test_the_local_model_is_asked_for_vietnamese(monkeypatch):
    asked = []
    monkeypatch.setattr(local, "_run", lambda prompt: asked.append(prompt) or "Sao anh lại ở đây")
    assert local.translate_text("你为什么在这里", "vi") == "Sao anh lại ở đây"
    assert "越南语" in asked[0]


def test_vietnamese_has_its_voices_judge_prompt_and_file_suffix():
    assert dub.voice_for("vi").startswith("vi-VN-")
    assert {v for v, _ in dub.VOICES["vi"]} == {"vi-VN-HoaiMyNeural", "vi-VN-NamMinhNeural"}
    assert "Vietnamese" in vision_judge.prompt_for("vi")
    assert LANG_SUFFIX["vi"] == "vi"


def _app_with_video(tmp_path: Path):
    app = create_app(root_dir=tmp_path)
    db = app.state.db
    vid = db.upsert_video(DouyinVideoMeta(douyin_id="5", title="菜", like_count=1, duration_sec=2))
    db.replace_segments(vid, [Segment(index=0, start_sec=0, end_sec=1, zh_text="走吧", th_text="ไปกันเถอะ")])
    db.set_thai_title(vid, "ไปกันเถอะ")
    db.update_video_status(vid, "review_ready", notes=[ScreenNote(start_sec=0, end_sec=1, zh_text="出口", th_text="ทางออก")])
    return app, db, vid


def test_switching_a_video_to_vietnamese_retranslates_its_lines_and_notes(tmp_path: Path, monkeypatch):
    app, db, vid = _app_with_video(tmp_path)
    ran = []
    monkeypatch.setattr(app.state.orchestrator, "retranslate_video",
                        lambda video_id, job_id, notes=False: ran.append((video_id, notes)))
    client = TestClient(app)
    r = client.put(f"/api/videos/{vid}/subtitle-lang", json={"lang": "vi"})
    assert r.status_code == 200 and r.json()["job_id"]
    video = db.get_video(vid)
    assert video.subtitle_lang == "vi" and video.th_title == ""  # the Thai name no longer fits
    assert ran == [(vid, True)]
    assert client.put(f"/api/videos/{vid}/subtitle-lang", json={"lang": "fr"}).status_code == 422


def test_a_video_without_lines_just_takes_the_language(tmp_path: Path):
    app = create_app(root_dir=tmp_path)
    vid = app.state.db.upsert_video(DouyinVideoMeta(douyin_id="6", title="菜", like_count=1, duration_sec=2))
    r = TestClient(app).put(f"/api/videos/{vid}/subtitle-lang", json={"lang": "vi"})
    assert r.status_code == 200 and r.json()["job_id"] is None
    assert app.state.db.get_video(vid).subtitle_lang == "vi"


def test_a_series_episode_keeps_the_language_of_its_series(tmp_path: Path):
    from backend.series import SeriesStore

    app, db, vid = _app_with_video(tmp_path)
    store = SeriesStore(db)
    store.register({"mix_id": "m1", "author_id": "a", "author": "a", "title": "剧", "total": 1})
    store.sync("m1", [{"number": 1, "douyin_id": "5", "title": "第1集"}])
    r = TestClient(app).put(f"/api/videos/{vid}/subtitle-lang", json={"lang": "vi"})
    assert r.status_code == 409
    assert db.get_video(vid).subtitle_lang == "th"


def test_retranslating_with_notes_translates_the_notes_into_the_new_language(tmp_path: Path, monkeypatch):
    app, db, vid = _app_with_video(tmp_path)
    db.set_subtitle_lang(vid, "vi")

    class Fake:
        def translate_segments(self, segs):
            return [s.model_copy(update={"th_text": "vi:" + s.zh_text}) for s in segs]

    orch = app.state.orchestrator
    monkeypatch.setattr(orch, "_translator", lambda settings, lang="th": Fake())
    job = db.create_job(vid, "translate")
    orch.retranslate_video(vid, job, notes=True)
    assert db.get_job(job).status == "completed"
    assert [s.th_text for s in db.get_segments(vid)] == ["vi:走吧"]
    assert [n.th_text for n in db.get_video(vid).notes] == ["vi:出口"]
    assert "Việt" in db.get_job(job).step
