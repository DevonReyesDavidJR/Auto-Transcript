from unittest.mock import Mock

from backend.config import AppPaths
from backend.db import Database
from backend.models import DouyinVideoMeta, Segment
from backend.pipeline import orchestrator
from backend.pipeline.subtitles import balanced_thai_lines
from backend.pipeline.vision_judge import PROMPT, VisionJudge, prompt_for


def _english_video(tmp_path):
    paths = AppPaths(tmp_path)
    paths.ensure_dirs()
    db = Database(paths.db_path)
    db.init_db()
    vid = db.upsert_video(DouyinVideoMeta(douyin_id="999", title="别走 #AI短剧", like_count=1, duration_sec=4),
                          lang="en")
    return paths, db, vid


def _translator_spy(monkeypatch, text="Don't go"):
    langs = []

    def provider(settings, lang="th"):
        langs.append(lang)
        t = Mock()
        t.translate_segments.side_effect = lambda segs: [s.model_copy(update={"th_text": text}) for s in segs]
        return t

    monkeypatch.setattr(orchestrator, "get_translation_provider", provider)
    return langs


def test_english_video_translates_lines_and_title_in_english(tmp_path, monkeypatch):
    paths, db, vid = _english_video(tmp_path)
    langs = _translator_spy(monkeypatch)
    orch = orchestrator.PipelineOrchestrator(db, paths)
    video = db.get_video(vid)
    orch._translate(video, [Segment(index=0, start_sec=0, end_sec=1, zh_text="别走")], db.get_settings())
    assert orch.ensure_title(vid) == "Don't go"
    assert langs == ["en", "en"] and db.get_segments(vid)[0].th_text == "Don't go"


def test_thai_video_still_calls_the_translator_the_old_way(tmp_path, monkeypatch):
    paths = AppPaths(tmp_path)
    paths.ensure_dirs()
    db = Database(paths.db_path)
    db.init_db()
    vid = db.upsert_video(DouyinVideoMeta(douyin_id="1", title="好吃", like_count=1, duration_sec=4))
    t = Mock()
    t.translate_segments.side_effect = lambda segs: [s.model_copy(update={"th_text": "อร่อย"}) for s in segs]
    monkeypatch.setattr(orchestrator, "get_translation_provider", lambda settings: t)  # one argument only
    assert orchestrator.PipelineOrchestrator(db, paths).ensure_title(vid) == "อร่อย"


def _render(tmp_path, monkeypatch, text, automatic=True):
    paths, db, vid = _english_video(tmp_path)
    raw = paths.raw_dir / "input.mp4"
    raw.touch()
    db.update_video_status(vid, "review_ready", raw_path=str(raw), captions=[])
    db.replace_segments(vid, [Segment(index=0, start_sec=0, end_sec=2, zh_text="别走", th_text=text)])
    drawn, render = [], Mock()

    def png(text, path, frame_width, font_path, font_size=48, color=None):
        drawn.append(text)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"png")
        return path

    _translator_spy(monkeypatch)
    monkeypatch.setattr(orchestrator, "render_subtitle_png", png)
    monkeypatch.setattr(orchestrator, "probe_media_duration", lambda path: 4)
    monkeypatch.setattr(orchestrator, "_probe_video_dimensions", lambda path: (1920, 1080))
    monkeypatch.setattr(orchestrator, "render_shorts_video", render)
    monkeypatch.setattr(orchestrator, "scan_screen", lambda *a, **k: ([], []))
    job = db.create_job(vid, "render")
    orchestrator.PipelineOrchestrator(db, paths).render_video(vid, job, automatic=automatic)
    assert db.get_job(job).status == "completed", db.get_job(job).error
    return paths, render, drawn


def test_automatic_english_export_is_named_en(tmp_path, monkeypatch):
    paths, render, drawn = _render(tmp_path, monkeypatch, "Don't go")
    assert render.call_args.kwargs["output_mp4"].name == "999_en.mp4"
    assert drawn == ["Don't go"]


def test_chinese_left_in_an_english_line_is_not_drawn(tmp_path, monkeypatch):
    _, _, drawn = _render(tmp_path, monkeypatch, "Hello 你好")
    assert drawn == []


def test_english_wraps_only_at_spaces():
    text = "I will never leave you again tonight, I promise"
    lines = balanced_thai_lines(text, lambda t: len(t) * 10, 200)
    assert len(lines) > 1 and " ".join(lines) == text
    assert all(w in text.split() for line in lines for w in line.split())


def test_judge_prompt_for_english_is_a_film():
    assert "Thai" not in prompt_for("en") and "film" in prompt_for("en")
    assert prompt_for("th") == PROMPT
    assert VisionJudge("http://x", "m", lang="en").prompt == prompt_for("en")


def test_a_film_exported_by_hand_goes_to_the_phim_folder(tmp_path, monkeypatch):
    paths, render, _ = _render(tmp_path, monkeypatch, "Don't go", automatic=False)
    out = render.call_args.kwargs["output_mp4"]
    assert out.parent.name == "Phim" and out.name == "Don't go.mp4" and out.parent.is_dir()


def test_a_film_keeps_its_own_frame_unless_asked_for_9_16(tmp_path, monkeypatch):
    _, render, _ = _render(tmp_path, monkeypatch, "Don't go", automatic=False)
    assert render.call_args.kwargs["vertical"] is False


def test_a_film_set_to_9_16_is_filled_to_a_short(tmp_path, monkeypatch):
    real = Database.get_video

    def as_short(self, vid):
        v = real(self, vid)
        return v and v.model_copy(update={"aspect": "9:16"})

    monkeypatch.setattr(Database, "get_video", as_short)
    _, render, _ = _render(tmp_path, monkeypatch, "Don't go", automatic=False)
    assert render.call_args.kwargs["vertical"] is True


def test_a_thai_short_is_still_vertical_by_default():
    from backend.models import Video

    v = Video(id=1, douyin_id="1", title="", like_count=0, duration_sec=1, created_at="", updated_at="")
    assert v.vertical and not v.model_copy(update={"subtitle_lang": "en"}).vertical
    assert not v.model_copy(update={"aspect": "original"}).vertical


def _with_dub(monkeypatch, voice=""):
    real = Database.get_video

    def dubbed(self, vid):
        v = real(self, vid)
        return v and v.model_copy(update={"dub": True, "dub_voice": voice})

    monkeypatch.setattr(Database, "get_video", dubbed)
    built = []

    def build(segments, voice, work_dir, duration_sec, on_line=None):
        built.append(([s.th_text for s in segments], voice, duration_sec))
        on_line and on_line(1, 1)
        return work_dir / "dub.wav", [(0.0, 1.0)]

    monkeypatch.setattr(orchestrator, "build_dub_track", build)
    return built


def test_a_dubbed_film_reads_its_english_lines_in_an_english_voice(tmp_path, monkeypatch):
    built = _with_dub(monkeypatch, voice="th-TH-NiwatNeural")  # a Thai voice cannot read English
    _, render, _ = _render(tmp_path, monkeypatch, "Don't go", automatic=False)
    assert built == [(["Don't go"], "en-US-AriaNeural", 4)]
    assert render.call_args.kwargs["dub_track"].name == "dub.wav"
    assert render.call_args.kwargs["duck_ranges"] == [(0.0, 1.0)]


def test_without_dubbing_the_original_sound_is_kept(tmp_path, monkeypatch):
    _, render, _ = _render(tmp_path, monkeypatch, "Don't go", automatic=False)
    assert render.call_args.kwargs["dub_track"] is None
