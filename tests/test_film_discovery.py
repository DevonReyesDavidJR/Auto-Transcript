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


def _episode(n, video, mix="500"):
    return {"aweme_id": video, "desc": f"第{n}集 分寝系统出错",
            "mix_info": {"mix_id": mix, "statis": {"current_episode": n}}}


def test_cookie_provider_reads_a_collections_episodes():
    import httpx

    from backend.providers.douyin.cookie_provider import CookieDouyinProvider

    pages = {"0": dict(aweme_list=[_episode(1, "71"), _episode(2, "72")], cursor=2, has_more=1),
             "2": dict(aweme_list=[_episode(3, "73")], cursor=3, has_more=0)}

    def handler(request):
        assert request.url.path == "/aweme/v1/web/mix/aweme/" and request.url.params["mix_id"] == "500"
        return httpx.Response(200, json={"status_code": 0, **pages[request.url.params["cursor"]]})

    provider = CookieDouyinProvider(cookie="sessionid=abc", client=httpx.Client(transport=httpx.MockTransport(handler)))
    items = provider.mix_episodes("500")
    assert [i["content_id"] for i in items] == ["71", "72", "73"] and items[0]["title"].startswith("第1集")


def test_cookie_provider_signs_the_episode_request_like_the_web_page():
    import httpx

    from backend.providers.douyin.cookie_provider import CookieDouyinProvider

    seen = []

    def handler(request):
        seen.append(request.url)
        return httpx.Response(200, json={"status_code": 0, "aweme_list": [_episode(1, "71")], "has_more": 0})

    provider = CookieDouyinProvider(cookie="sessionid=abc; msToken=tok123",
                                    client=httpx.Client(transport=httpx.MockTransport(handler)))
    provider.mix_episodes("500")
    query = seen[0].query.decode()
    params = seen[0].params
    assert params["aid"] == "6383" and params["channel"] == "channel_pc_web"
    assert params["browser_platform"] == "MacIntel" and params["version_code"]
    assert params["msToken"] == "tok123" and params["mix_id"] == "500"
    # a_bogus signs everything before it, so it has to be the last parameter
    assert query.rsplit("&", 1)[1].startswith("a_bogus=") and len(params["a_bogus"]) > 100


def _browser_that_is_redirected(monkeypatch, found, in_page=None):
    from types import SimpleNamespace

    from backend.providers.douyin import discovery as module

    class Page(module.Browser):
        def episodes(self, mix_id):
            raise DouyinFetchError("Douyin đã chuyển hướng sang nguồn khác. Hãy quét lại.")

        def api_episodes(self, mix_id):
            if in_page is None:
                raise DouyinFetchError("Douyin không trả danh sách tập qua trình duyệt.")
            return in_page

    monkeypatch.setattr(found, "_source", lambda: nullcontext(Page(SimpleNamespace(on=lambda *a: None), False)))
    return module


def test_episodes_come_from_the_web_api_when_the_collection_page_redirects(tmp_path, monkeypatch):
    found = Discovery(AppSettings(douyin_cookie="sessionid=abc"), tmp_path)
    module = _browser_that_is_redirected(monkeypatch, found)
    items = [dict(content_id=v, title=f"第{n}集", raw=_episode(n, v)) for n, v in ((2, "72"), (1, "71"))]
    monkeypatch.setattr(module.CookieDouyinProvider, "mix_episodes", lambda self, mix_id: items)
    assert [(r["number"], r["douyin_id"]) for r in found.episodes("500")] == [(1, "71"), (2, "72")]


def test_without_a_cookie_the_web_api_is_asked_as_a_visitor(tmp_path, monkeypatch):
    found = Discovery(AppSettings(douyin_cookie=""), tmp_path)
    module = _browser_that_is_redirected(monkeypatch, found)
    asked = []

    def visitor(self, mix_id):
        asked.append(self.cookie)
        return [dict(content_id="71", title="第1集", raw=_episode(1, "71"))]

    monkeypatch.setattr(module.CookieDouyinProvider, "mix_episodes", visitor)
    assert [row["douyin_id"] for row in found.episodes("500")] == ["71"]
    assert asked == [""]


def test_without_a_cookie_a_refused_visitor_keeps_every_reason(tmp_path, monkeypatch):
    found = Discovery(AppSettings(douyin_cookie=""), tmp_path)
    module = _browser_that_is_redirected(monkeypatch, found)
    monkeypatch.setattr(module.CookieDouyinProvider, "mix_episodes",
                        lambda self, mix_id: (_ for _ in ()).throw(DouyinFetchError("status_code=8")))
    with pytest.raises(DouyinFetchError, match="chuyển hướng.*không đăng nhập: status_code=8"):
        found.episodes("500")


def test_without_a_cookie_the_episode_request_carries_a_visitor_identity(monkeypatch):
    import httpx

    from backend.providers.douyin import cookie_provider as module

    module.forget_guest_cookie()
    seen = []

    def handler(request):
        seen.append(request)
        if request.url.host == "ttwid.bytedance.com":
            return httpx.Response(200, headers={"Set-Cookie": "ttwid=1%7Cguest; Path=/"}, json={})
        return httpx.Response(200, json={"status_code": 0, "aweme_list": [_episode(1, "71")], "has_more": 0})

    provider = module.CookieDouyinProvider(client=httpx.Client(transport=httpx.MockTransport(handler)))
    provider.mix_episodes("500")
    provider.mix_episodes("500")
    try:
        hosts = [r.url.host for r in seen]
        assert hosts == ["ttwid.bytedance.com", "www.douyin.com", "www.douyin.com"]  # minted once, reused
        api = seen[1]
        cookie = api.headers["Cookie"]
        assert "ttwid=1%7Cguest" in cookie and "s_v_web_id=verify_" in cookie
        params = api.url.params
        assert len(params["msToken"]) == 128 and params["msToken"] in cookie
        assert params["verifyFp"] == params["fp"] and params["verifyFp"] in cookie
        assert api.url.query.decode().rsplit("&", 1)[1].startswith("a_bogus=")
    finally:
        module.forget_guest_cookie()


def test_a_refused_visitor_is_replaced_and_a_failed_ttwid_is_tried_again_later(monkeypatch):
    import httpx

    from backend.providers.douyin import cookie_provider as module

    module.forget_guest_cookie()
    minted = []

    def handler(request):
        if request.url.host == "ttwid.bytedance.com":
            minted.append(1)
            if len(minted) == 1:
                return httpx.Response(500)
            return httpx.Response(200, headers={"Set-Cookie": f"ttwid=t{len(minted)}; Path=/"}, json={})
        return httpx.Response(200, text="")  # Douyin's empty answer to a refused visitor

    provider = module.CookieDouyinProvider(client=httpx.Client(transport=httpx.MockTransport(handler)))
    try:
        first = provider._api_cookie()
        assert "ttwid=" not in first and "msToken=" in first  # no ttwid: still usable, retried later
        assert provider._api_cookie() == first and len(minted) == 1
        module.forget_guest_cookie()
        assert "ttwid=t2" in provider._api_cookie()
        with pytest.raises(module.DouyinAuthError):
            provider.mix_episodes("500")
        assert "ttwid=t3" in provider._api_cookie()  # the refused identity was dropped
    finally:
        module.forget_guest_cookie()


def test_a_login_cookie_is_used_as_is_without_minting_a_visitor():
    import httpx

    from backend.providers.douyin.cookie_provider import CookieDouyinProvider

    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"status_code": 0, "aweme_list": [], "has_more": 0})

    CookieDouyinProvider(cookie="sessionid=abc", client=httpx.Client(transport=httpx.MockTransport(handler))
                         ).mix_episodes("500")
    assert [r.url.host for r in seen] == ["www.douyin.com"] and seen[0].headers["Cookie"] == "sessionid=abc"


def test_copied_guest_tokens_keep_upstreams_shapes():
    import random
    import re

    from backend.providers.douyin._dtk5.signing import gen_false_ms_token, gen_verify_fp

    token = gen_false_ms_token(rng=random.Random(1))
    assert len(token) == 128 and token.endswith("==") and re.fullmatch(r"[A-Za-z0-9+\-]+==", token)
    fp = gen_verify_fp(now_ms=1_700_000_000_000, rng=random.Random(2))
    prefix, stamp, tail = fp.split("_", 2)
    assert prefix == "verify" and int(stamp, 36) == 1_700_000_000_000
    assert len(tail) == 36 and [tail[i] for i in (8, 13, 18, 23)] == ["_"] * 4 and tail[14] == "4"
    assert tail[19] in "89AB"  # the UUID variant nibble


def test_episodes_are_asked_for_inside_the_douyin_page_first(tmp_path, monkeypatch):
    found = Discovery(AppSettings(douyin_cookie="sessionid=abc"), tmp_path)
    items = [dict(content_id="71", title="第1集", raw=_episode(1, "71"))]
    module = _browser_that_is_redirected(monkeypatch, found, in_page=items)
    monkeypatch.setattr(module.CookieDouyinProvider, "mix_episodes",
                        lambda self, mix_id: (_ for _ in ()).throw(AssertionError("cookie API not needed")))
    assert [r["douyin_id"] for r in found.episodes("500")] == ["71"]


def test_when_every_way_fails_the_card_names_each_reason(tmp_path, monkeypatch):
    from backend.providers.douyin.base import DouyinAuthError

    found = Discovery(AppSettings(douyin_cookie="sessionid=abc"), tmp_path)
    module = _browser_that_is_redirected(monkeypatch, found)

    def refused(self, mix_id):
        raise DouyinAuthError("Douyin returned HTML or an empty body")

    monkeypatch.setattr(module.CookieDouyinProvider, "mix_episodes", refused)
    with pytest.raises(DouyinFetchError) as caught:
        found.episodes("500")
    text = str(caught.value)
    assert "chuyển hướng" in text and "qua trình duyệt" in text and "empty body" in text


def test_the_page_asks_douyins_api_with_its_own_signed_request():
    import json
    from types import SimpleNamespace

    from backend.providers.douyin.discovery import Browser

    pages = {0: dict(status_code=0, aweme_list=[_episode(1, "71")], cursor=1, has_more=1),
             1: dict(status_code=0, aweme_list=[_episode(2, "72")], cursor=2, has_more=0)}
    asked = []

    def evaluate(script, args):
        asked.append(args)
        return json.dumps(pages[args[1]])

    page = SimpleNamespace(on=lambda *a: None, url="https://www.douyin.com/jingxuan?modal_id=71", evaluate=evaluate)
    items = Browser(page, False).api_episodes("500")
    assert [i["content_id"] for i in items] == ["71", "72"] and asked == [["500", 0], ["500", 1]]


def test_an_empty_answer_in_the_page_is_an_error():
    from types import SimpleNamespace

    from backend.providers.douyin.discovery import Browser

    page = SimpleNamespace(on=lambda *a: None, url="https://www.douyin.com/", evaluate=lambda script, args: "")
    with pytest.raises(DouyinFetchError, match="qua trình duyệt"):
        Browser(page, False).api_episodes("500")
