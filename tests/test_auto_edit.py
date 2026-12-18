import asyncio
from pathlib import Path
from unittest.mock import MagicMock

from backend.auto_edit import auto_edit_worker, next_new
from backend.config import AppPaths
from backend.db import Database
from backend.models import DouyinVideoMeta


def _db(tmp_path: Path) -> Database:
    paths = AppPaths(tmp_path)
    paths.ensure_dirs()
    db = Database(paths.db_path)
    db.init_db()
    for key, likes in (("1", 10), ("2", 30), ("3", 20), ("4", 99)):
        db.upsert_video(DouyinVideoMeta(douyin_id=key, title=key, like_count=likes, duration_sec=5), channel_id=None)
    return db


def _studio(state):
    return MagicMock(store=MagicMock(state=lambda: state))


def test_next_new_takes_most_liked_and_leaves_series_episodes(tmp_path):
    db = _db(tmp_path)
    four = next(v for v in db.list_videos() if v.douyin_id == "4")
    assert next_new(db, _studio({"source_4": "1"})).douyin_id == "2"  # "4" belongs to a series
    db.update_video_status(four.id, "exported")
    assert next_new(db, _studio({})).douyin_id == "2"


def test_worker_prepares_then_exports_while_preparing_the_next(tmp_path):
    db = _db(tmp_path)
    db.save_settings(db.get_settings().model_copy(update={"auto_edit": True}))
    log = []

    def prepare(vid, job):
        log.append(("prepare", db.get_video(vid).douyin_id))
        db.update_video_status(vid, "review_ready" if db.get_video(vid).douyin_id != "3" else "error")
        db.update_job(job, "completed" if db.get_video(vid).status == "review_ready" else "failed", 100, "")

    def render(vid, job):
        log.append(("render", db.get_video(vid).douyin_id))
        db.update_video_status(vid, "exported")
        db.update_job(job, "completed", 100, "")

    orch = MagicMock(prepare_video=prepare, render_video=render)

    async def run():
        task = asyncio.create_task(auto_edit_worker(db, orch, _studio({}), idle_sec=0.01))
        for _ in range(500):
            await asyncio.sleep(0.01)
            if {v.status for v in db.list_videos()} <= {"exported", "error"}:
                break
        task.cancel()

    asyncio.run(run())
    assert [d for step, d in log if step == "prepare"] == ["4", "2", "3", "1"]
    assert sorted(d for step, d in log if step == "render") == ["1", "2", "4"]  # "3" failed, never exported


def test_worker_switches_off_after_three_failures_in_a_row(tmp_path):
    db = _db(tmp_path)
    db.save_settings(db.get_settings().model_copy(update={"auto_edit": True}))

    def prepare(vid, job):
        db.update_video_status(vid, "error")
        db.update_job(job, "failed", 10, "", error="Cookie hết hạn")

    async def run():
        task = asyncio.create_task(
            auto_edit_worker(db, MagicMock(prepare_video=prepare), _studio({}), idle_sec=0.01))
        await asyncio.sleep(0.3)
        task.cancel()

    asyncio.run(run())
    assert db.get_settings().auto_edit is False
    assert [v.status for v in db.list_videos()].count("new") == 1  # the fourth was left alone


def test_next_new_leaves_english_films_for_review(tmp_path):
    db = _db(tmp_path)
    db.upsert_video(DouyinVideoMeta(douyin_id="9", title="AI短剧", like_count=999, duration_sec=5), lang="en")
    assert next_new(db, _studio({})).douyin_id == "4"  # Phim lẻ films are edited by hand, never auto-exported
