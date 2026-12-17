from backend.db import Database
from backend.series import SeriesStore
import pytest


@pytest.fixture
def store(tmp_path):
    db = Database(tmp_path / "studio.db")
    db.init_db()
    return SeriesStore(db)


def add(store, mix, count):
    store.register(dict(mix_id=mix, author_id="creator", author="cook", title="food", total=count))
    store.sync(mix, [dict(number=i, douyin_id=mix + str(i), title="recipe") for i in range(1, count + 1)])


def test_sequence_and_limit(store):
    add(store, "11", 64)
    add(store, "22", 30)
    store.approve("channel", "11", True)
    assert store.next_episode("another", "day1") is None
    assert not store.approved("channel", "22")
    store.approve("channel", "22", True)
    for n in range(1, 65):
        day = str((n - 1) // 10)
        entry = store.next_episode("channel", day)
        assert entry["mix_id"] == "11" and entry["number"] == n
        store.complete("channel", entry, day, str(n))
        if n % 10 == 0:
            assert store.next_episode("channel", day) is None
    assert store.next_episode("channel", "6") is None
    assert store.next_episode("channel", "7")["mix_id"] == "22"
    store.approve("channel", "22", False)
    assert store.next_episode("channel", "7") is None


def test_incomplete_and_conflicting_order(store):
    store.register(dict(mix_id="1", author_id="c", author="chef", title="cook", total=3))
    store.approve("a", "1", True)
    store.sync("1", [dict(number=2, douyin_id="3", title="egg")])
    assert store.next_episode("a", "day")["douyin_id"] is None
    with pytest.raises(ValueError):
        store.sync("1", [dict(number=2, douyin_id="4", title="rice")])
    with store.lock("worker") as first, store.lock("worker") as second:
        assert first and not second


def test_worker_exports_in_order_without_rerendering(store, tmp_path):
    from backend.automation import Studio
    from backend.config import AppPaths
    from backend.series import LOCAL
    from unittest.mock import Mock
    paths = AppPaths(tmp_path)
    paths.ensure_dirs()
    runner = Studio(store.db, paths, Mock())
    add(store, "44", 2)
    store.approve(LOCAL, "44", True)
    store.set(enabled="1")
    video = paths.outputs_dir / "441_thai.mp4"
    video.write_bytes(b"already rendered")
    store.set(rendered_441="1")
    runner.tick()
    assert store.count(LOCAL, __import__("backend.automation").automation.today()) == 1
    assert store.next_episode(LOCAL, "tomorrow")["number"] == 2
    assert "441_thai.mp4" in store.state()["message"]
    assert not runner.pipeline.prepare_video.called
    store.approve(LOCAL, "44", False)
    runner.tick()
    assert store.next_episode(LOCAL, "tomorrow") is None


def test_youtube_era_progress_moves_to_local(store, tmp_path):
    from backend.automation import Studio
    from backend.config import AppPaths
    from backend.series import LOCAL
    from unittest.mock import Mock
    add(store, "55", 3)
    store.approve("UCchannel", "55", True)
    store.complete("UCchannel", store.next_episode("UCchannel", "d"), "d", "yt1")
    store.set(channel="UCchannel", channel_title="Kênh", privacy="public")
    Studio(store.db, AppPaths(tmp_path), Mock())
    assert store.approved(LOCAL, "55")
    assert store.next_episode(LOCAL, "e")["number"] == 2
    assert "channel" not in store.state()
