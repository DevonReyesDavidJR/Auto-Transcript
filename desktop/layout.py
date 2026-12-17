"""Where everything lives: one root folder per install, and the environment that keeps every tool inside it.

Stdlib only: the launcher is built on its own and never imports `backend`.
"""

import os
import platform
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

APP_FOLDER = "DouyinThaiSubtitles"


@dataclass(frozen=True)
class Layout:
    root: Path
    system: str = field(default_factory=platform.system)

    @property
    def app(self) -> Path:
        return self.root / "app"

    @property
    def runtime(self) -> Path:
        return self.root / "runtime"

    @property
    def uv(self) -> Path:
        return self.runtime / "uv" / ("uv.exe" if self.system == "Windows" else "uv")

    @property
    def venv(self) -> Path:
        return self.runtime / "venv"

    @property
    def venv_python(self) -> Path:
        if self.system == "Windows":
            return self.venv / "Scripts" / "python.exe"
        return self.venv / "bin" / "python"

    @property
    def python_dir(self) -> Path:
        return self.runtime / "python"

    @property
    def cache(self) -> Path:
        return self.root / "cache"

    @property
    def models(self) -> Path:
        return self.root / "models"

    @property
    def browser(self) -> Path:
        return self.root / "browser"

    @property
    def ffmpeg(self) -> Path:
        return self.root / "ffmpeg"

    @property
    def data(self) -> Path:
        return self.root / "data"

    @property
    def logs(self) -> Path:
        return self.root / "logs"


def default_root(system: str, executable: Path, home: Path) -> Path:
    """Windows: the installer puts the launcher in `<root>\\launcher\\`. Mac: Application Support."""
    if system == "Windows":
        return executable.parent.parent
    if system == "Darwin":
        return home / "Library" / "Application Support" / APP_FOLDER
    raise ValueError(f"Unsupported system: {system}")


def child_env(layout: Layout, base: Mapping[str, str]) -> dict[str, str]:
    """`base` plus the variables that send uv, Python, models, Chromium and FFmpeg into the root."""
    env = {k: v for k, v in base.items() if k.upper() != "PATH"}
    old_path = next((v for k, v in base.items() if k == "PATH"), None)
    if old_path is None:
        old_path = next((v for k, v in base.items() if k.upper() == "PATH"), "")
    root = str(layout.root)
    env.update({
        "UV_PYTHON_INSTALL_DIR": str(layout.python_dir),
        "UV_PYTHON_PREFERENCE": "only-managed",
        "UV_PYTHON_INSTALL_BIN": "0",
        "UV_PYTHON_INSTALL_REGISTRY": "0",
        "UV_CACHE_DIR": str(layout.cache),
        "UV_PROJECT_ENVIRONMENT": str(layout.venv),
        "HF_HOME": str(layout.models / "huggingface"),
        # Plain HTTP downloads resume reliably; the Xet transfer client can stall on Windows.
        "HF_HUB_DISABLE_XET": "1",
        "MODELSCOPE_CACHE": str(layout.models / "modelscope"),
        "TORCH_HOME": str(layout.models / "torch"),
        "PLAYWRIGHT_BROWSERS_PATH": str(layout.browser),
        "DOUYIN_THAI_ROOT": root,
        "DOUYIN_THAI_DATA_ROOT": root,
        "PYTHONUTF8": "1",
        "PATH": str(layout.ffmpeg) + (os.pathsep + old_path if old_path else ""),
    })
    return env
