from contextlib import nullcontext

import pytest

from backend.models import AppSettings
from backend.providers.douyin.base import DouyinFetchError
from backend.providers.douyin.discovery import Discovery


def own(mix=None):
    raw = {"mix_info": mix} if mix else {}
    return dict(title="第3集", author=dict(uid="maker", nickname="AI工作室"), raw=raw)


class Source:
    def __init__(self, video, related=(), mixes=()):
        self.video, self.related, self.mixes = video, list(related), {k: list(v) for k, v in dict(mixes).items()}

    def get(self, endpoint, **params):
        if endpoint == "video":
            assert params["aweme_id"] == "100"
            return self.video
        if endpoint == "video/related":
            return dict(items=self.related)
        if endpoint == "user/mixes":
            return dict(items=self.mixes.get(params["sec_user_id"], []), has_more=False)
        if endpoint == "user/posts":
            return dict(items=[])
        raise AssertionError(endpoint)


def discovery(monkeypatch, tmp_path, source):
    found = Discovery(AppSettings(), tmp_path)
    monkeypatch.setattr(found, "_source", lambda: nullcontext(source))
    return found


def test_film_discovery_takes_the_pasted_episodes_own_collection(tmp_path, monkeypatch):
    drama = {"mix_id": "500", "mix_name": "霸道总裁爱上我", "statis": {"updated_to_episode": 40}}
    related = [
        dict(title="红烧肉做法", author=dict(uid="chef", nickname="厨师"),
             raw={"mix_info": {"mix_id": "900", "mix_name": "家常菜"}}),
        dict(title="AI短剧 星海", author=dict(uid="studio2", nickname="二号"),
             raw={"mix_info": {"mix_id": "600", "mix_name": "AI短剧 星海"}}),
    ]
    mixes = {"maker": [dict(mix_id="501", name="AI漫剧 第二部", item_count=12),
                       dict(mix_id="502", name="日常vlog", item_count=3)]}
    found = discovery(monkeypatch, tmp_path, Source(own(drama), related, mixes)).discover("100", film=True)
    ids = [row["mix_id"] for row in found]
    assert ids[0] == "500" and set(ids) == {"500", "501", "600"}  # the food collection is not an English film
    assert found[0] == dict(mix_id="500", author_id="maker", author="AI工作室", title="霸道总裁爱上我", total=40)


def test_film_discovery_refuses_a_video_in_no_collection(tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="Phim lẻ"):
        discovery(monkeypatch, tmp_path, Source(own())).discover("100", film=True)


def test_film_discovery_keeps_its_own_collection_when_related_fails(tmp_path, monkeypatch):
    class Broken(Source):
        def get(self, endpoint, **params):
            if endpoint == "video/related":
                raise DouyinFetchError("related down")
            return super().get(endpoint, **params)

    drama = {"mix_id": "500", "mix_name": "霸道总裁爱上我"}
    source = discovery(monkeypatch, tmp_path, Broken(own(drama)))
    assert [row["mix_id"] for row in source.discover("100", film=True)] == ["500"]
    assert "related down" in source.warning


def test_film_discovery_asks_again_when_douyin_gives_no_details(tmp_path, monkeypatch):
    video = dict(title="x", author=dict(uid="maker", nickname="n"))  # the share-page fallback carries no raw item
    with pytest.raises(DouyinFetchError, match="Chưa đọc được"):
        discovery(monkeypatch, tmp_path, Source(video)).discover("100", film=True)
