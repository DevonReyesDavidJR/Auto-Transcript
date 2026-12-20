import httpx
import pytest

from backend.providers.douyin.base import DouyinFetchError
from backend.providers.douyin.discovery import numbered, paginate
from backend.providers.douyin.dtk import Dtk


def post(number, video):
    mix = {"mix_id": "123", "statis": {"current_episode": number}}
    return {"content_id": video, "title": "菜", "raw": {"mix_info": mix}}


def test_pagination():
    first, second = post(1, "71"), post(2, "72")
    pages = {None: dict(items=[second], has_more=True, cursor="a"),
             "a": dict(items=[first, second], has_more=False)}
    assert numbered("123", paginate(pages.get)) == [
        dict(number=1, douyin_id="71", title="菜"),
        dict(number=2, douyin_id="72", title="菜"),
    ]
    pages["a"] = pages[None]
    with pytest.raises(DouyinFetchError, match="cursor"):
        list(paginate(pages.get))
    for bad in (post(1, "72"), post(2, "71"), post(None, "73")):
        with pytest.raises(DouyinFetchError):
            numbered("123", [first, bad])


def test_resumes_task(tmp_path):
    calls = []

    def serve(req):
        assert req.headers["X-API-Key"] == "local"
        calls.append(req.url.path)
        if len(calls) == 1:
            return httpx.Response(202, json={"data": {"task_id": "abc"}})
        if len(calls) == 2:
            raise httpx.ReadTimeout("interrupted")
        return httpx.Response(200, json={"data": {"state": "done", "data": {"items": []}}})

    def read():
        with Dtk("http://127.0.0.1:8810", "local", tmp_path, httpx.MockTransport(serve)) as api:
            return api.get("mix/posts", mix_id="123")

    with pytest.raises(httpx.ReadTimeout):
        read()
    assert read() == {"items": []}
    assert calls == ["/api/v1/douyin/mix/posts", "/api/v1/tasks/abc", "/api/v1/tasks/abc"]


def test_browser_cards_and_parser():
    from backend.providers.douyin.discovery import cards_to_posts, parser

    cards = [("/video/70", "无关"), ("/video/73", "第 3 集 鸡汤"), ("/video/71", "第1集 饺子")]
    rows = numbered("123", cards_to_posts("123", cards))
    assert [row["number"] for row in rows] == [1, 3]
    result = parser.parse_author_mixes(dict(has_more=0, mix_infos=[
        dict(mix_id="123", mix_name="家常菜合集", statis={"updated_to_episode": 64})]))
    assert result.items[0].item_count == 64


def test_clean_download(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from backend.models import AppSettings
    from backend.providers.douyin import discovery

    class Source:
        def get(self, endpoint, **params):
            return dict(content_id="71", title="汤", duration_ms=5000, stats={}, media=dict(
                video=dict(url="https://example.org/original", width=240, height=360),
                streams=[dict(url="https://example.org/dirty", width=4000, height=3000, watermark=True),
                         dict(url="https://example.org/clean", width=1080, height=1920)]))

    def save(client, url, headers, dest, **kw):
        assert url == "https://example.org/clean"
        dest.write_bytes(b"saved")
        return True

    source = discovery.Discovery(AppSettings(), tmp_path)
    monkeypatch.setattr(source, "_source", lambda: nullcontext(Source()))
    monkeypatch.setattr(discovery, "download_direct_stream", save)
    dest = tmp_path / "71.mp4"
    assert source.download("71", dest).duration_sec == 5
    assert dest.read_bytes() == b"saved"


def test_download_record(tmp_path):
    def serve(req):
        if req.method == "POST":
            return httpx.Response(202, json={"data": {"download_id": "xyz", "task_id": "abc"}})
        if req.url.path.endswith("/downloads/xyz"):
            return httpx.Response(200, json={"data": {
                "id": "xyz", "state": "done",
                "files": [dict(name="video.mp4", kind="video", state="done")]}})
        assert req.url.path.endswith("/downloads/xyz/files/video.mp4")
        return httpx.Response(200, content=b"example")

    with Dtk("http://localhost:8810/api/v1", "local", tmp_path, httpx.MockTransport(serve)) as api:
        assert api.download("71", tmp_path / "video.mp4")
    assert (tmp_path / "video.mp4").read_bytes() == b"example"
    with pytest.raises(ValueError):
        Dtk("https://example.org", "local", tmp_path)


def test_ambiguous_mix_uses_author_samples(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from backend.models import AppSettings
    from backend.providers.douyin.discovery import Discovery

    class Source:
        def get(self, endpoint, **params):
            if endpoint == "video/related":
                return dict(items=[dict(title="炒饭", author=dict(uid="chef", nickname="刘"))])
            assert params["sec_user_id"] == "chef"
            if endpoint == "user/mixes":
                return dict(items=[dict(mix_id="123", name="精选", item_count=20)], has_more=False)
            assert endpoint == "user/posts"
            return dict(items=[post(2, "72") | {"title": "红烧肉"}])

    source = Discovery(AppSettings(), tmp_path)
    monkeypatch.setattr(source, "_source", lambda: nullcontext(Source()))
    assert source.discover("100") == [
        dict(mix_id="123", title="精选", author="刘", author_id="chef", total=20)]


def test_response_must_match_request():
    from types import SimpleNamespace
    from backend.providers.douyin.discovery import Browser

    page = SimpleNamespace(on=lambda *_: None, url="https://www.douyin.com/video/99")
    browser = Browser(page, False)
    path = "/aweme/v1/web/aweme/related/"
    browser.batches = {path: []}
    browser.expected = ("aweme_id", "71")
    for video in ("99", "71"):
        browser._observe(SimpleNamespace(url=f"https://www.douyin.com{path}?aweme_id={video}",
                                         status=200, json=lambda: {"video": video}))
    assert browser.batches[path] == [{"video": "71"}]
    with pytest.raises(DouyinFetchError):
        browser._check_page("video", "71")
    with pytest.raises(DouyinFetchError):
        browser._check_page("collection", "123")
    browser.expected = ("mix_id", "123")
    browser.mix_videos = set()
    browser._observe(SimpleNamespace(url="https://www.douyin.com/aweme/v1/web/aweme/detail/",
                                      status=200, json=lambda: {"aweme_detail": {
                                          "aweme_id": "99", "mix_info": {"mix_id": "123"}}}))
    browser._check_page("collection", "123")
    with pytest.raises(DouyinFetchError):
        browser._check_page("collection", "999")
    page.url = "https://www.douyin.com/collection/123/1"
    browser._check_page("collection", "123")


def test_one_failed_author_does_not_erase_results(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from backend.models import AppSettings
    from backend.providers.douyin.discovery import Discovery

    class Source:
        def get(self, endpoint, **params):
            if endpoint == "video/related":
                return dict(items=[dict(title="炒饭", author=dict(uid=user, nickname=user))
                                   for user in ["chef", "unavailable"]])
            if params["sec_user_id"] == "chef":
                return dict(items=[dict(mix_id="123", name="家常菜", item_count=64)], has_more=False)
            raise DouyinFetchError("missing author")

    source = Discovery(AppSettings(), tmp_path)
    monkeypatch.setattr(source, "_source", lambda: nullcontext(Source()))
    assert source.discover("100")[0]["mix_id"] == "123"


def test_share_uses_the_play_address_when_only_playwm_is_offered_and_refuses_redirects():
    from backend.providers.douyin.discovery import share_post

    detail = {"aweme_id": "71", "video": {"duration": 1234, "play_addr": {
        "url_list": ["https://www.iesdouyin.com/aweme/v1/playwm/?video_id=x&ratio=720p"]}}}
    stream = share_post("71", detail)["media"]["streams"][0]
    assert stream["url"] == "https://www.iesdouyin.com/aweme/v1/play/?video_id=x&ratio=1080p"
    with pytest.raises(DouyinFetchError):
        share_post("72", detail)
    detail["video"]["play_addr"]["url_list"] = ["https://www.iesdouyin.com/aweme/v1/play/?video_id=y"]
    detail["video"]["bit_rate"] = [{"bit_rate": 9, "play_addr": {"url_list": ["https://a/playwm/z"]}}]
    assert [s["url"] for s in share_post("71", detail)["media"]["streams"]] == [
        "https://www.iesdouyin.com/aweme/v1/play/?video_id=y"]
    detail["video"]["play_addr"]["url_list"] = []
    detail["video"]["bit_rate"] = []
    with pytest.raises(DouyinFetchError):
        share_post("71", detail)


def test_partial_author_page_and_verification(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from backend.models import AppSettings
    from backend.providers.douyin.discovery import Browser, Discovery, DouyinVerificationRequired

    class Source:
        def get(self, endpoint, **params):
            if endpoint == "video/related":
                return dict(items=[dict(title="炒饭", author=dict(uid="chef", nickname="刘"))])
            if params.get("cursor"):
                raise DouyinVerificationRequired("verify")
            return dict(items=[dict(mix_id="123", name="家常菜", item_count=64)], has_more=True, cursor="x")

    source = Discovery(AppSettings(), tmp_path)
    monkeypatch.setattr(source, "_source", lambda: nullcontext(Source()))
    assert source.discover("100")[0]["mix_id"] == "123"
    assert source.warning == "verify"
    browser = Browser.__new__(Browser)
    def refused(*args):
        raise DouyinVerificationRequired("captcha")
    monkeypatch.setattr(browser, "_open", refused)
    with pytest.raises(DouyinVerificationRequired):
        browser.get("video", aweme_id="71")


def test_mix_cards_agree_with_feed():
    from backend.providers.douyin.discovery import cards_to_posts, verified_cards

    items = list(cards_to_posts("123", [("/video/71", "第1集 汤")]))
    for mix, number in [("123", 5), ("124", 1)]:
        batch = {"aweme_list": [{"aweme_id": "71", "mix_info": {
            "mix_id": mix, "statis": {"current_episode": number}}}]}
        with pytest.raises(DouyinFetchError):
            verified_cards("123", items, [batch])


def test_slow_mix_tab(monkeypatch):
    from types import SimpleNamespace
    from backend.providers.douyin.discovery import Browser

    batches, ticks = [], []
    def click(**kwargs):
        batches.append(dict(has_more=0, mix_infos=[dict(mix_id="123", mix_name="家常菜")]))
    tab = SimpleNamespace(is_visible=lambda: len(ticks) > 8, click=click)
    page = SimpleNamespace(on=lambda *_: None, url="https://www.douyin.com/user/chef",
                           get_by_text=lambda *args, **kwargs: SimpleNamespace(first=tab))
    browser = Browser(page, False)
    browser.expected = ("sec_user_id", "chef")
    monkeypatch.setattr(browser, "_open", lambda *args: batches)
    monkeypatch.setattr(browser, "_verify", lambda: ticks.append(1))
    assert list(browser.mixes("chef"))[0]["mix_id"] == "123"
