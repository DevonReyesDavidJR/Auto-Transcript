from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from backend.api.app import create_app
from backend.legacy import legacy_locations, remove_location


def _env(tmp_path: Path) -> dict[str, str]:
    return {"LOCALAPPDATA": str(tmp_path / "local"), "APPDATA": str(tmp_path / "roaming")}


def test_lists_only_existing_folders_with_sizes(tmp_path):
    env = _env(tmp_path)
    cache = tmp_path / "local" / "uv" / "cache"
    (cache / "sub").mkdir(parents=True)
    (cache / "sub" / "wheel.bin").write_bytes(b"x" * 1000)
    found = legacy_locations(env, tmp_path / "home", tmp_path / "root")
    assert [(f["key"], f["size_bytes"]) for f in found] == [("uv_cache", 1000)]
    assert found[0]["path"] == str(cache)
    assert found[0]["label"] == "Bộ nhớ đệm tải thư viện cũ"


def test_never_lists_the_new_root(tmp_path):
    env = _env(tmp_path)
    old_app = tmp_path / "local" / "DouyinThaiSubtitles"
    old_app.mkdir(parents=True)
    assert legacy_locations(env, tmp_path / "home", old_app) == []
    assert legacy_locations(env, tmp_path / "home", old_app / "inside") == []
    assert [f["key"] for f in legacy_locations(env, tmp_path / "home", tmp_path / "root")] == ["old_app"]


def test_remove_deletes_only_that_folder(tmp_path):
    env = _env(tmp_path)
    home = tmp_path / "home"
    (home / ".cache" / "modelscope").mkdir(parents=True)
    (home / ".cache" / "huggingface").mkdir(parents=True)
    remove_location("modelscope", env, home, tmp_path / "root")
    assert not (home / ".cache" / "modelscope").exists()
    assert (home / ".cache" / "huggingface").exists()
    with pytest.raises(KeyError):
        remove_location("data", env, home, tmp_path / "root")


def test_api_lists_and_removes_only_inside_the_desktop_app(tmp_path, monkeypatch):
    for key, value in _env(tmp_path).items():
        monkeypatch.setenv(key, value)
    (tmp_path / "local" / "ms-playwright").mkdir(parents=True)
    monkeypatch.delenv("DOUYIN_THAI_ROOT", raising=False)
    client = TestClient(create_app(root_dir=tmp_path / "code", data_root=tmp_path / "data_root"))
    assert client.get("/api/legacy-locations").json() == []
    monkeypatch.setenv("DOUYIN_THAI_ROOT", str(tmp_path / "root"))
    client = TestClient(create_app(root_dir=tmp_path / "code", data_root=tmp_path / "data_root"))
    assert [f["key"] for f in client.get("/api/legacy-locations").json()] == ["playwright"]
    assert client.delete("/api/legacy-locations/nope").status_code == 404
    assert client.delete("/api/legacy-locations/playwright").status_code == 204
    assert not (tmp_path / "local" / "ms-playwright").exists()
