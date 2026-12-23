import json

import httpx
import pytest

from backend.models import Segment
import backend.providers.ai.free_backups as fb
from backend.providers.ai.translate import FreeGoogleTranslator


def _client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_microsoft_translates_line_by_line_with_the_edge_token(monkeypatch):
    monkeypatch.setattr(fb, "_microsoft_token", None)
    seen = []

    def handler(request):
        if request.url.path == "/translate/translatetext":
            return httpx.Response(403)  # the tokenless route refuses: the token route answers
        if request.url.host == "edge.microsoft.com":
            return httpx.Response(200, text="tok")
        seen.append((request.headers["authorization"], dict(request.url.params), json.loads(request.content)))
        return httpx.Response(200, json=[{"translations": [{"text": f" en:{t['Text']} "}]}
                                         for t in json.loads(request.content)])

    with _client(handler) as client:
        assert fb.microsoft_lines(["你好", "谢谢"], "en", client) == ["en:你好", "en:谢谢"]
    auth, params, body = seen[0]
    assert auth == "Bearer tok" and params["to"] == "en" and params["from"] == "zh-Hans"
    assert body == [{"Text": "你好"}, {"Text": "谢谢"}]


def test_microsoft_tries_edge_without_a_token_first(monkeypatch):
    monkeypatch.setattr(fb, "_microsoft_token", None)
    seen = []

    def handler(request):
        assert request.url.path == "/translate/translatetext", "no token is fetched when this answers"
        body = json.loads(request.content)
        seen.append((dict(request.url.params), body))
        return httpx.Response(200, json=[{"translations": [{"text": f"th:{t}"}]} for t in body])

    lines = [f"句{i}" for i in range(30)]
    with _client(handler) as client:
        assert fb.microsoft_lines(lines, "th", client) == [f"th:句{i}" for i in range(30)]
    assert [len(body) for _, body in seen] == [25, 5]
    assert seen[0][0] == {"from": "zh-Hans", "to": "th", "isEnterpriseClient": "false"}


def test_yandex_keeps_the_lines_apart_and_reports_a_refusal():
    def handler(request):
        form = httpx.QueryParams(request.content.decode())
        assert form["lang"] == "zh-th"
        return httpx.Response(200, json={"code": 200, "text": [f"th:{t}" for t in form.get_list("text")]})

    with _client(handler) as client:
        assert fb.yandex_lines(["你好", "谢谢"], "th", client) == ["th:你好", "th:谢谢"]
    with _client(lambda r: httpx.Response(200, json={"code": 403, "message": "blocked"})) as client:
        with pytest.raises(ValueError, match="blocked"):
            fb.yandex_lines(["你好"], "th", client)


def test_mymemory_quota_warning_is_a_failure_not_a_subtitle():
    ok = {"responseStatus": 200, "responseData": {"translatedText": "Hello"}}
    with _client(lambda r: httpx.Response(200, json=ok)) as client:
        assert fb.mymemory_lines(["你好", "你好"], "en", client, sleep_fn=lambda s: None) == ["Hello", "Hello"]
    quota = {"responseStatus": 429, "responseData": {"translatedText": "MYMEMORY WARNING: YOU USED ALL"}}
    with _client(lambda r: httpx.Response(200, json=quota)) as client:
        with pytest.raises(ValueError):
            fb.mymemory_lines(["你好"], "en", client)


def test_backups_are_tried_in_turn(monkeypatch):
    calls = []

    def failing(name):
        def run(lines, lang):
            calls.append(name)
            raise httpx.ConnectError("down")
        return run

    monkeypatch.setattr(fb, "BACKUPS", (("Microsoft", failing("ms")), ("Yandex", failing("ya")),
                                        ("MyMemory", lambda lines, lang: [f"{lang}:{l}" for l in lines])))
    assert fb.translate_lines(["你好"], "th") == ["th:你好"]
    assert calls == ["ms", "ya"]


def test_when_google_refuses_the_backups_translate_and_empty_lines_stay_empty(monkeypatch):
    import backend.providers.ai.translate as tr

    def refused(*a, **k):
        raise httpx.HTTPStatusError("429", request=httpx.Request("POST", "https://x"),
                                    response=httpx.Response(429))

    monkeypatch.setattr(tr, "_translate_chunk_text", refused)
    monkeypatch.setattr(tr, "translate_lines", lambda lines, lang: [f"{lang}:{l}" for l in lines])
    segs = [Segment(index=0, start_sec=0, end_sec=1, zh_text="你 好"),
            Segment(index=1, start_sec=1, end_sec=2, zh_text=" "),
            Segment(index=2, start_sec=2, end_sec=3, zh_text="谢谢")]
    out = FreeGoogleTranslator("en").translate_segments(segs)
    assert [s.th_text for s in out] == ["en:你 好", "", "en:谢谢"]

    def all_down(lines, lang):
        raise httpx.ConnectError("down")

    monkeypatch.setattr(tr, "translate_lines", all_down)
    with pytest.raises(httpx.HTTPStatusError):  # Google's own error is the one reported
        FreeGoogleTranslator("en").translate_segments(segs)
