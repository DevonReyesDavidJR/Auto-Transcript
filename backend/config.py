from dataclasses import dataclass
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent

DEFAULT_MIN_LIKES = 50000
DEFAULT_MAX_DURATION_SEC = 0  # 0 = no duration limit
DEFAULT_SCAN_LIMIT = 30

# Handwritten face, so notes on signs never look like the spoken subtitle.
NOTE_FONT = PROJECT_ROOT / "backend" / "assets" / "Itim-Regular.ttf"
# Bold loopless Thai, bundled so the subtitle looks the same on every machine.
SUBTITLE_FONT = PROJECT_ROOT / "backend" / "assets" / "Kanit-Bold.ttf"

_THAI_FONT_CANDIDATES = (
    SUBTITLE_FONT,
    PROJECT_ROOT / "backend" / "assets" / "NotoSansThai-Bold.ttf",
    Path("/System/Library/Fonts/Supplemental/SukhumvitSet.ttc"),
    Path("/System/Library/Fonts/Thonburi.ttc"),
    Path("/System/Library/Fonts/Supplemental/Thonburi.ttc"),
    Path("C:/Windows/Fonts/leelawdb.ttf"),
    Path("C:/Windows/Fonts/leelawui.ttf"),
    Path("C:/Windows/Fonts/tahomabd.ttf"),
    Path("C:/Windows/Fonts/tahoma.ttf"),
)


@dataclass(frozen=True)
class AppPaths:
    root: Path
    data_root: Path | None = None

    @property
    def data_dir(self) -> Path:
        return (self.data_root or self.root) / "data"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "app.db"

    @property
    def raw_dir(self) -> Path:
        return self.data_dir / "raw"

    @property
    def work_dir(self) -> Path:
        return self.data_dir / "work"

    @property
    def outputs_dir(self) -> Path:
        return self.data_dir / "outputs"

    def ensure_dirs(self) -> None:
        for directory in (self.data_dir, self.raw_dir, self.work_dir, self.outputs_dir):
            directory.mkdir(parents=True, exist_ok=True)


def export_dir(paths: "AppPaths", settings: Any) -> Path:
    """Where finished videos go: the folder chosen in Settings, else the app's outputs folder."""
    chosen = (getattr(settings, "output_dir", "") or "").strip()
    folder = Path(chosen) if chosen else paths.outputs_dir
    folder.mkdir(parents=True, exist_ok=True)
    return folder


DEFAULT_PATHS = AppPaths(PROJECT_ROOT)
DATA_DIR = DEFAULT_PATHS.data_dir
DB_PATH = DEFAULT_PATHS.db_path
RAW_DIR = DEFAULT_PATHS.raw_dir
WORK_DIR = DEFAULT_PATHS.work_dir
OUTPUTS_DIR = DEFAULT_PATHS.outputs_dir


def resolve_thai_font() -> Path:
    for candidate in _THAI_FONT_CANDIDATES:
        if candidate.is_file():
            return candidate
    searched = ", ".join(str(p) for p in _THAI_FONT_CANDIDATES)
    raise FileNotFoundError(f"No Thai-capable font found. Searched: {searched}")
