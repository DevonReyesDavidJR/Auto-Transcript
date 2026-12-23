"""Free translators that need no key, tried in turn when Google Translate refuses (429) or fails.

Each takes the lines and answers one translation per line, in order, or raises.
"""
import logging
import time
import uuid

import httpx

_TIMEOUT = 20.0
# Edge's own read-page endpoint needs no token (the Zestly extension calls it the same way); the token
# route is kept for when that one refuses.
_MICROSOFT_DIRECT = "https://edge.microsoft.com/translate/translatetext"
_MICROSOFT_DIRECT_BATCH = 25
_MICROSOFT_AUTH = "https://edge.microsoft.com/translate/auth"
_MICROSOFT_URL = "https://api-edge.cognitive.microsofttranslator.com/translate"
_YANDEX_URL = "https://translate.yandex.net/api/v1/tr.json/translate"
_MYMEMORY_URL = "https://api.mymemory.translated.net/get"
_MICROSOFT_BATCH = 100  # lines per request; the service takes up to 1000 and 50,000 characters
_YANDEX_BATCH = 20
_MYMEMORY_MAX_BYTES = 500  # its limit per request
_MYMEMORY_PAUSE = 0.3

_microsoft_token: tuple[str, float] | None = None  # (token, when it was fetched)


def _token(client: httpx.Client) -> str:
    """The Edge browser's free translation token, reused for 8 of its 10 minutes."""
    global _microsoft_token
    if _microsoft_token is None or time.monotonic() - _microsoft_token[1] > 480:
        resp = client.get(_MICROSOFT_AUTH)
        resp.raise_for_status()
        if not resp.text.strip():
            raise ValueError("Microsoft Translator gave no token")
        _microsoft_token = (resp.text.strip(), time.monotonic())
    return _microsoft_token[0]


def _microsoft_texts(items: object, count: int) -> list[str]:
    if not isinstance(items, list) or len(items) != count:
        raise ValueError("Microsoft Translator answered a different number of lines")
    return [str(item["translations"][0]["text"]).strip() for item in items]


def _microsoft_direct(lines: list[str], lang: str, client: httpx.Client) -> list[str]:
    out: list[str] = []
    for start in range(0, len(lines), _MICROSOFT_DIRECT_BATCH):
        batch = lines[start:start + _MICROSOFT_DIRECT_BATCH]
        resp = client.post(_MICROSOFT_DIRECT, params={"from": "zh-Hans", "to": lang, "isEnterpriseClient": "false"},
                           json=batch)
        resp.raise_for_status()
        out.extend(_microsoft_texts(resp.json(), len(batch)))
    return out


def microsoft_lines(lines: list[str], lang: str, client: httpx.Client | None = None) -> list[str]:
    global _microsoft_token
    own = client is None
    client = client or httpx.Client(timeout=_TIMEOUT)
    try:
        try:
            return _microsoft_direct(lines, lang, client)
        except Exception as exc:
            logging.getLogger(__name__).info("Microsoft Translator without a token failed: %s", exc)
        out: list[str] = []
        for start in range(0, len(lines), _MICROSOFT_BATCH):
            batch = lines[start:start + _MICROSOFT_BATCH]
            resp = client.post(_MICROSOFT_URL, params={"api-version": "3.0", "from": "zh-Hans", "to": lang},
                               headers={"Authorization": f"Bearer {_token(client)}"},
                               json=[{"Text": line} for line in batch])
            if resp.status_code == 401:
                _microsoft_token = None  # expired early: the next call fetches a new one
            resp.raise_for_status()
            out.extend(_microsoft_texts(resp.json(), len(batch)))
        return out
    finally:
        if own:
            client.close()


def yandex_lines(lines: list[str], lang: str, client: httpx.Client | None = None) -> list[str]:
    own = client is None
    client = client or httpx.Client(timeout=_TIMEOUT)
    try:
        out: list[str] = []
        session = f"{uuid.uuid4().hex}-0-0"
        for start in range(0, len(lines), _YANDEX_BATCH):
            batch = lines[start:start + _YANDEX_BATCH]
            resp = client.post(_YANDEX_URL, params={"id": session, "srv": "android"},
                               data={"lang": f"zh-{lang}", "text": batch})
            resp.raise_for_status()
            payload = resp.json()
            texts = payload.get("text") if isinstance(payload, dict) else None
            if payload.get("code") != 200 or not isinstance(texts, list) or len(texts) != len(batch):
                raise ValueError(f"Yandex Translate refused: {payload.get('message') or payload.get('code')}")
            out.extend(str(t).strip() for t in texts)
        return out
    finally:
        if own:
            client.close()


def mymemory_lines(lines: list[str], lang: str, client: httpx.Client | None = None,
                   sleep_fn=time.sleep) -> list[str]:
    own = client is None
    client = client or httpx.Client(timeout=_TIMEOUT)
    try:
        out: list[str] = []
        for i, line in enumerate(lines):
            if i:
                sleep_fn(_MYMEMORY_PAUSE)
            text = line.encode("utf-8")[:_MYMEMORY_MAX_BYTES].decode("utf-8", "ignore")
            resp = client.get(_MYMEMORY_URL, params={"q": text, "langpair": f"zh-CN|{lang}"})
            resp.raise_for_status()
            payload = resp.json()
            answer = str((payload.get("responseData") or {}).get("translatedText") or "").strip()
            if payload.get("responseStatus") not in (200, "200") or "MYMEMORY WARNING" in answer.upper():
                raise ValueError(f"MyMemory refused: {payload.get('responseDetails') or answer[:80]}")
            out.append(answer)
        return out
    finally:
        if own:
            client.close()


BACKUPS = (("Microsoft", microsoft_lines), ("Yandex", yandex_lines), ("MyMemory", mymemory_lines))


def translate_lines(lines: list[str], lang: str) -> list[str]:
    """The lines through the first backup that answers them all; the last failure when none does."""
    last: Exception | None = None
    for name, backup in BACKUPS:
        try:
            return backup(lines, lang)
        except Exception as exc:
            logging.getLogger(__name__).info("%s Translator failed: %s", name, exc)
            last = exc
    raise last or RuntimeError("No backup translator")
