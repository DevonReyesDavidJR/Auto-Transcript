import sqlite3

from backend.db import Database
from backend.models import DouyinVideoMeta


def _db(tmp_path):
    db = Database(tmp_path / "app.db")
    db.init_db()
    return db


def _meta(i, title="t"):
    return DouyinVideoMeta(douyin_id=str(i), title=title, like_count=1, duration_sec=1)


def test_new_video_is_thai_and_keeps_its_language(tmp_path):
    db = _db(tmp_path)
    vid = db.upsert_video(_meta(1), lang="en")
    assert db.get_video(vid).subtitle_lang == "en" and db.video_lang("1") == "en"
    db.upsert_video(_meta(1, "t2"))  # a later scan of the same video does not change its language
    assert db.get_video(vid).subtitle_lang == "en" and db.get_video(vid).title == "t2"
    assert db.get_video(db.upsert_video(_meta(2))).subtitle_lang == "th"
    assert db.video_lang("3") is None


def test_existing_database_gets_thai(tmp_path):
    db = _db(tmp_path)
    vid = db.upsert_video(_meta(1))
    conn = sqlite3.connect(tmp_path / "app.db")
    conn.execute("ALTER TABLE videos DROP COLUMN subtitle_lang")
    conn.commit()
    conn.close()
    db.init_db()
    assert db.get_video(vid).subtitle_lang == "th"
