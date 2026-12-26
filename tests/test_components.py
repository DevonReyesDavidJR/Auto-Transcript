import time

from fastapi.testclient import TestClient

from backend import components as comp
from backend.api.app import create_app
from backend.models import AppSettings


def _fake(monkeypatch, cached: set[str], fetched: list[str], fail: set[str] = frozenset()):
    """Every component reads `cached` and fetches into it, so no test touches the network."""
    real = comp.components

    def fake_components(settings):
        items = real(settings)
        for c in items:
            c.check = lambda key=c.key: key in cached
            if c.fetch is not None:
                def fetch(key=c.key):
                    if key in fail:
                        raise RuntimeError("HTTP 403 from huggingface.co")
                    fetched.append(key)
                    cached.add(key)
                c.fetch = fetch
        return items

    monkeypatch.setattr(comp, "components", fake_components)


def _wait(manager):
    for _ in range(200):
        if manager._worker is None or not manager._worker.is_alive():
            return
        time.sleep(0.01)


def test_required_follow_the_settings(monkeypatch):
    _fake(monkeypatch, set(), [])
    rows = comp.ComponentManager().status(AppSettings(whisper_model="large-v3"))
    required = {r["key"] for r in rows if r["required"]}
    assert {"paraformer", "punc", "ocr", "ffmpeg", "whisper-large-v3"} <= required
    assert "funasr" not in required  # the PyTorch Paraformer only when Settings picks it
    assert "funasr" in {r["key"] for r in comp.ComponentManager().status(AppSettings(whisper_model="paraformer-funasr"))
                        if r["required"]}
    assert "whisper-large-v3-turbo" not in required
    assert rows[0]["required"]  # required first
    ffmpeg = next(r for r in rows if r["key"] == "ffmpeg")
    assert ffmpeg["can_download"] is False  # comes with the app


def test_download_missing_fetches_only_what_is_required_and_absent(monkeypatch):
    fetched: list[str] = []
    _fake(monkeypatch, {"paraformer", "ocr"}, fetched)
    manager = comp.ComponentManager()
    queued = manager.download(AppSettings(whisper_model="large-v3"))
    _wait(manager)
    assert queued == fetched
    assert set(fetched) == {"punc", "whisper-large-v3"}
    rows = {r["key"]: r for r in manager.status(AppSettings(whisper_model="large-v3"))}
    assert rows["whisper-large-v3"]["installed"] and rows["whisper-large-v3"]["state"] == "idle"


def test_a_failed_download_says_why(monkeypatch):
    _fake(monkeypatch, set(), [], fail={"punc"})
    manager = comp.ComponentManager()
    manager.download(AppSettings(), ["punc"])
    _wait(manager)
    row = next(r for r in manager.status(AppSettings()) if r["key"] == "punc")
    assert row["state"] == "error" and "403" in row["message"] and not row["installed"]


def test_components_api(tmp_path, monkeypatch):
    fetched: list[str] = []
    _fake(monkeypatch, set(), fetched)
    client = TestClient(create_app(root_dir=tmp_path))
    rows = client.get("/api/components").json()
    assert any(r["key"] == "paraformer" and not r["installed"] for r in rows)
    res = client.post("/api/components/download", json={"keys": ["sensevoice"]}).json()
    assert res["queued"] == ["sensevoice"]
