import json

from backend.models import AppSettings, Segment
from backend.providers.ai import get_translation_provider, translate
from backend.providers.ai import local
from backend.providers.ai.translate import _LLM_SYSTEM_PROMPT, is_translation, llm_prompt


def _seg(zh, out):
    return Segment(index=0, start_sec=0, end_sec=1, zh_text=zh, th_text=out)


def test_english_prompt_and_check():
    assert "English" in llm_prompt("en") and "Thai" not in llm_prompt("en")
    assert llm_prompt("th") == _LLM_SYSTEM_PROMPT
    assert is_translation(_seg("你好", "Hello there"), "en")
    assert not is_translation(_seg("你好", "你好"), "en")
    assert not is_translation(_seg("你好", "สวัสดี"), "en")
    assert not is_translation(_seg("你好", "..."), "en")
    assert is_translation(_seg("123", "123"), "en")
    assert is_translation(_seg("你好", "สวัสดี"), "th") and not is_translation(_seg("你好", "Hello"), "th")


def test_english_retry_uses_google_with_english_target(monkeypatch):
    targets = []

    def gtx(text, timeout=20.0, source="zh-CN", target="th"):
        targets.append(target)
        return "Hi"

    monkeypatch.setattr(translate, "_translate_via_gtx", gtx)
    bad = [_seg("你好", "")]
    out = translate._translate_in_llm_batches(
        bad, lambda batch: json.dumps([{"index": 0, "th_text": "你好"}]), lang="en")
    assert out[0].th_text == "Hi" and set(targets) == {"en"}


def test_provider_gets_the_language():
    for name in ("ollama", "google_free", "local"):
        s = AppSettings(translation_provider=name)
        assert get_translation_provider(s, "en").lang == "en"
        assert get_translation_provider(s).lang == "th"


def test_local_english_instruction(monkeypatch):
    asked = []
    monkeypatch.setattr(local, "_run", lambda prompt: asked.append(prompt) or "Don't leave me")
    assert local.translate_text("别离开我", "en") == "Don't leave me"
    assert "英语" in asked[0] and "泰语" not in asked[0]
