import threading
from datetime import date
from pathlib import Path
import shutil

import pytest

from backend import files
from backend.auto_edit import next_new
from backend.automation import Studio
from backend.config import AppPaths
from backend.db import Database
from backend.models import DouyinVideoMeta, Segment
from backend.series import LOCAL


class Pipeline:
    def __init__(self, db, paths, title="Don't go"):
        self.db, self.paths, self.title = db, paths, title

    def prepare_video(self, vid, job, automatic=False):
        self.db.replace_segments(vid, [Segment(index=0, start_sec=0, end_sec=1, zh_text="别走", th_text="Go")])
        self.db.update_job(job, "completed", 100, "ok")

    def render_video(self, vid, job, automatic=False):
        video = self.db.get_video(vid)
        suffix = "en" if video.subtitle_lang == "en" else "thai"
        (self.paths.outputs_dir / f"{video.douyin_id}_{suffix}.mp4").write_bytes(b"film")
        self.db.update_job(job, "completed", 100, "ok")

    def ensure_title(self, vid):
        return self.title


class Source:
    def __init__(self, mixes=(), episodes=()):
        self.mixes, self.rows = list(mixes), list(episodes)

    def discover(self, seed, **kw):
        return self.mixes

    def episodes(self, mix):
        return self.rows

    def download(self, key, dest):
        dest.write_bytes(b"raw")
        return DouyinVideoMeta(douyin_id=key, title="第1集 别走", like_count=1, duration_sec=60)


def mix(i, title="霸道总裁AI短剧"):
    return dict(mix_id=str(i), author_id="a", author="作者", title=title, total=2)


def setup(tmp_path, title="Don't go", series_title="The CEO: Love?"):
    paths = AppPaths(tmp_path)
    paths.ensure_dirs()
    db = Database(paths.db_path)
    db.init_db()
    db.save_settings(db.get_settings().model_copy(update={"output_dir": str(tmp_path / "out")}))
    pipe = Pipeline(db, paths, title)
    th = Studio(db, paths, pipe)
    en = Studio(db, paths, pipe, lang="en", translate_title=lambda t: series_title)
    return paths, db, th, en


def use(studio, source):
    studio.source = lambda interactive=False: source


def test_english_studio_sees_only_english_collections(tmp_path):
    _, _, th, en = setup(tmp_path)
    use(th, Source([mix(1)]))
    use(en, Source([mix(2)]))
    th.discover(seed="1")
    en.discover(seed="2")
    assert [m["mix_id"] for m in th.status()["mixes"]] == ["1"]
    assert [m["mix_id"] for m in en.status()["mixes"]] == ["2"]
    assert en.status()["mixes"][0]["display_title"] == "The CEO: Love?"


def test_same_collection_cannot_join_the_other_language(tmp_path):
    _, _, th, en = setup(tmp_path)
    th.store.register(mix(1))
    with pytest.raises(ValueError, match="Đã có trong Series"):
        en.store.register(mix(1), "en")
    use(en, Source([mix(1), mix(2)]))
    en.discover(seed="5")
    assert [m["mix_id"] for m in en.status()["mixes"]] == ["2"]
    assert "Đã có trong Series" in en.status()["scan_message"]
    with pytest.raises(ValueError, match="Đã có trong Phim"):
        th.store.register(mix(2))


def test_english_state_is_separate(tmp_path):
    _, _, th, en = setup(tmp_path)
    en.put(enabled="1", message="phim")
    assert th.get("enabled") == "" and en.get("enabled") == "1"
    assert th.status()["message"] == "" and en.status()["message"] == "phim"
    assert en.status()["per_day"] == 10
    en.put(per_day="3")
    assert en.status()["per_day"] == 3 and th.status()["per_day"] == 10


def _ready(en, rows=({"number": 1, "douyin_id": "71", "title": "第1集"},)):
    use(en, Source([mix(2)], list(rows)))
    en.discover(seed="2")
    en.discover(mix="2")
    en.store.approve(en.channel, "2", True)
    en.put(enabled="1")


def test_english_episode_goes_to_phim_folder(tmp_path):
    paths, db, th, en = setup(tmp_path)
    _ready(en)
    en.tick()
    folder = tmp_path / "out" / "Phim" / "The CEO Love"
    assert (folder / "Ep 01 - Don't go.mp4").read_bytes() == b"film", en.get("message")
    assert db.video_lang("71") == "en"
    assert en.store.count(en.channel, date.today().isoformat()) == 1
    assert th.store.count(LOCAL, date.today().isoformat()) == 0
    assert th.store.next_episode(LOCAL, date.today().isoformat()) is None


def test_untitled_episode_and_name_collision(tmp_path):
    paths, db, th, en = setup(tmp_path, title="", series_title="")
    _ready(en)
    en.tick()
    folders = list((tmp_path / "out" / "Phim").iterdir())
    assert [f.name for f in folders] == ["霸道总裁AI短剧"]  # untranslated title kept
    assert [p.name for p in folders[0].iterdir()] == ["Ep 01.mp4"]


def test_a_thai_library_video_is_not_taken_as_an_episode(tmp_path):
    paths, db, th, en = setup(tmp_path)
    db.upsert_video(DouyinVideoMeta(douyin_id="71", title="x", like_count=1, duration_sec=1))
    _ready(en)
    en.tick()
    assert "tiếng Thái" in en.get("message") and db.video_lang("71") == "th"


def test_failed_copy_leaves_no_partial(tmp_path, monkeypatch):
    src = tmp_path / "a.mp4"
    src.write_bytes(b"film")
    dest = tmp_path / "Phim" / "x.mp4"

    def half(a, b, *args, **kwargs):
        Path(b).write_bytes(b"ha")
        raise OSError("đầy")

    monkeypatch.setattr(shutil, "copyfile", half)
    with pytest.raises(OSError):
        files.place(src, dest)
    assert list(dest.parent.iterdir()) == []


def test_film_episode_is_not_taken_by_auto_edit(tmp_path, monkeypatch):
    paths, db, th, en = setup(tmp_path)
    _ready(en)

    def stop(vid, job, automatic=False):  # the episode is in the library, not yet exported
        raise RuntimeError("stop")

    monkeypatch.setattr(en.pipeline, "render_video", stop)
    en.tick()
    assert db.video_lang("71") == "en"
    assert next_new(db, th) is None


def test_a_series_can_be_made_again_from_episode_one(tmp_path):
    paths, db, th, en = setup(tmp_path)
    rows = [{"number": n, "douyin_id": str(70 + n), "title": f"第{n}集"} for n in (1, 2)]
    _ready(en, rows)
    downloads = []
    source = en.source()
    download = source.download
    source.download = lambda key, dest: downloads.append(key) or download(key, dest)
    en.tick()
    en.tick()
    folder = tmp_path / "out" / "Phim" / "The CEO Love"
    assert sorted(p.name for p in folder.iterdir()) == ["Ep 01 - Don't go.mp4", "Ep 02 - Don't go.mp4"]
    assert downloads == ["71", "72"]

    prepared = []
    first = en.pipeline.prepare_video
    en.pipeline.prepare_video = lambda vid, job, automatic=False: prepared.append(vid) or first(vid, job, automatic)
    assert en.restart("2") == 2
    assert list(folder.iterdir()) == []  # the broken exports are gone
    assert en.status()["mixes"][0]["done"] == 0 and en.status()["exported"] == 0
    assert all(not db.get_segments(v.id) and v.status == "new" for v in db.list_videos())
    assert en.store.next_episode(en.channel, date.today().isoformat(), 10, "en")["number"] == 1

    en.tick()
    en.tick()
    assert sorted(p.name for p in folder.iterdir()) == ["Ep 01 - Don't go.mp4", "Ep 02 - Don't go.mp4"]
    assert len(prepared) == 2  # recognised and translated anew
    assert downloads == ["71", "72"]  # the sources were kept


def test_restart_waits_while_an_episode_is_exported(tmp_path):
    paths, db, th, en = setup(tmp_path)
    _ready(en)
    with en.store.lock("worker") as owner:
        assert owner
        with pytest.raises(RuntimeError, match="tạm dừng"):
            en.restart("2")


def test_restart_leaves_the_other_language_alone(tmp_path):
    paths, db, th, en = setup(tmp_path)
    _ready(en)
    en.tick()
    db.upsert_video(DouyinVideoMeta(douyin_id="99", title="x", like_count=1, duration_sec=1))
    thai = next(v for v in db.list_videos() if v.douyin_id == "99")
    db.replace_segments(thai.id, [Segment(index=0, start_sec=0, end_sec=1, zh_text="好", th_text="ดี")])
    en.restart("2")
    assert db.get_segments(thai.id)


def test_the_next_episode_is_prepared_while_this_one_is_exported(tmp_path):
    paths, db, th, en = setup(tmp_path)
    rows = [{"number": n, "douyin_id": str(70 + n), "title": f"第{n}集"} for n in (1, 2, 3)]
    _ready(en, rows)
    prepared, rendering = [], []
    first, render = en.pipeline.prepare_video, en.pipeline.render_video
    exporting = threading.Event()

    def prepare(vid, job, automatic=False):
        key = db.get_video(vid).douyin_id
        if key != "71":
            # The episode ahead starts on its own thread just before the export: let the export begin
            # first, as it does on a real machine, so the test does not race the two.
            exporting.wait(5)
        prepared.append((key, tuple(rendering)))
        first(vid, job, automatic)

    def rendered(vid, job, automatic=False):
        rendering.append(db.get_video(vid).douyin_id)
        exporting.set()
        en._wait_ahead()  # let the background work finish inside this export, as it would on a real machine
        render(vid, job, automatic)

    en.pipeline.prepare_video, en.pipeline.render_video = prepare, rendered
    en.tick()
    assert prepared == [("71", ()), ("72", ("71",))]  # episode 2 was prepared during episode 1's export
    assert en.status()["mixes"][0]["done"] == 1
    assert "tập 2" not in en.get("message")  # the background work stays quiet
    en.tick()
    assert [p[0] for p in prepared] == ["71", "72", "73"]  # episode 2 was not prepared twice
    assert en.status()["mixes"][0]["done"] == 2


def test_a_failure_ahead_is_met_again_on_its_own_turn(tmp_path):
    paths, db, th, en = setup(tmp_path)
    rows = [{"number": n, "douyin_id": str(70 + n), "title": f"第{n}集"} for n in (1, 2)]
    _ready(en, rows)
    source = en.source()
    download = source.download
    tries = []

    def flaky(key, dest):
        tries.append(key)
        if key == "72" and tries.count("72") == 1:
            raise ValueError("Douyin từ chối")
        return download(key, dest)

    source.download = flaky
    en.tick()
    en._wait_ahead()
    assert en.status()["mixes"][0]["done"] == 1
    en.tick()
    assert tries == ["71", "72", "72"] and en.status()["mixes"][0]["done"] == 2
