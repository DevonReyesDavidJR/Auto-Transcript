"""Folders the app used before it kept everything under one root: list them with their sizes, delete one."""

from collections.abc import Mapping
import os
from pathlib import Path
import shutil


def _candidates(env: Mapping[str, str], home: Path) -> list[tuple[str, str, Path | None]]:
    local = Path(env["LOCALAPPDATA"]) if env.get("LOCALAPPDATA") else None
    roaming = Path(env["APPDATA"]) if env.get("APPDATA") else None
    return [
        ("old_app", "Bản cũ của app (đã chép dữ liệu sang bản mới)", local and local / "DouyinThaiSubtitles"),
        ("uv_python", "Python cũ", roaming and roaming / "uv" / "python"),
        ("uv_cache", "Bộ nhớ đệm tải thư viện cũ", local and local / "uv" / "cache"),
        ("playwright", "Chromium cũ",
         local / "ms-playwright" if local else home / "Library" / "Caches" / "ms-playwright"),
        ("modelscope", "Mô hình AI cũ (ModelScope)", home / ".cache" / "modelscope"),
        ("huggingface", "Mô hình AI cũ (Hugging Face, có thể app khác cũng dùng)", home / ".cache" / "huggingface"),
    ]


def _size(path: Path) -> int:
    total = 0
    try:
        entries = list(os.scandir(path))
    except OSError:
        return 0
    for entry in entries:
        try:
            if entry.is_dir(follow_symlinks=False):
                total += _size(Path(entry.path))
            elif entry.is_file(follow_symlinks=False):
                total += entry.stat(follow_symlinks=False).st_size
        except OSError:
            continue
    return total


def _overlaps(path: Path, root: Path) -> bool:
    path, root = path.resolve(), root.resolve()
    return path == root or path in root.parents or root in path.parents


def _existing(env: Mapping[str, str], home: Path, root: Path) -> dict[str, tuple[str, Path]]:
    return {key: (label, path) for key, label, path in _candidates(env, home)
            if path is not None and path.is_dir() and not _overlaps(path, root)}


def legacy_locations(env: Mapping[str, str], home: Path, root: Path) -> list[dict]:
    return [{"key": key, "label": label, "path": str(path), "size_bytes": _size(path)}
            for key, (label, path) in _existing(env, home, root).items()]


def remove_location(key: str, env: Mapping[str, str], home: Path, root: Path) -> None:
    _label, path = _existing(env, home, root)[key]  # KeyError: unknown, gone, or overlapping the root
    shutil.rmtree(path)
