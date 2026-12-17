import importlib.util
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "build_payload", Path(__file__).resolve().parent.parent / "packaging" / "build_payload.py"
)
build_payload = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(build_payload)


def test_payload_has_app_code_and_version_and_no_data(tmp_path):
    uv = tmp_path / "uv.exe"
    uv.write_bytes(b"uv")
    out = tmp_path / "payload"
    assert build_payload.main(["--version", "v1.3.0", "--uv", str(uv), "--out", str(out)]) == 0
    app = out / "app"
    assert (app / "VERSION").read_text(encoding="utf-8") == "v1.3.0"
    assert (app / "backend" / "api" / "app.py").is_file()
    assert (app / "desktop" / "update.py").is_file()  # backend.updates imports it
    assert (app / "frontend" / "dist" / "index.html").is_file()
    assert (app / "pyproject.toml").is_file() and (app / "uv.lock").is_file()
    assert (out / "uv" / "uv.exe").read_bytes() == b"uv"
    assert not (app / "data").exists()
    assert not list(out.rglob("__pycache__"))
    assert not (app / "frontend" / "src").exists()
