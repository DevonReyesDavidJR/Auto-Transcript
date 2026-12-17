from backend.api.app import create_app
from backend.config import AppPaths
from backend.providers.douyin.cookie_provider import _find_playwright_chromium


def test_data_lives_under_the_data_root(tmp_path):
    paths = AppPaths(tmp_path / "app", data_root=tmp_path)
    assert paths.db_path == tmp_path / "data" / "app.db"
    assert AppPaths(tmp_path).data_dir == tmp_path / "data"


def test_create_app_reads_the_data_root_from_env(tmp_path, monkeypatch):
    monkeypatch.setenv("DOUYIN_THAI_DATA_ROOT", str(tmp_path / "root"))
    app = create_app(root_dir=tmp_path / "code")
    assert (tmp_path / "root" / "data" / "app.db").is_file()
    assert app.state.paths.root == tmp_path / "code"


def test_chromium_lookup_defers_to_playwright_browsers_path(monkeypatch, tmp_path):
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path))
    assert _find_playwright_chromium() is None
