"""What the app needs on this machine, whether it is there, and a way to fetch what is missing.

Settings shows the list. A component is required when the current settings use it (the speech model,
the selected Whisper, the offline translator on a Mac); the others can be fetched ahead of time.
"""

from __future__ import annotations

import os
import platform
import shutil
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from backend.models import AppSettings

WHISPER_REPOS = {
    "large-v3": "Systran/faster-whisper-large-v3",
    "large-v3-turbo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
}
MLX_WHISPER_REPOS = {
    "large-v3": "mlx-community/whisper-large-v3-mlx",
    "large-v3-turbo": "mlx-community/whisper-large-v3-turbo",
}


def _apple_silicon() -> bool:
    return platform.system() == "Darwin" and platform.machine() == "arm64"


def _hf_cached(repo: str, **kwargs) -> bool:
    try:
        from huggingface_hub import snapshot_download

        snapshot_download(repo, local_files_only=True, **kwargs)
        return True
    except Exception:
        return False


def _hf_fetch(repo: str, **kwargs) -> None:
    from huggingface_hub import snapshot_download

    snapshot_download(repo, **kwargs)


# FunASR's own name maps (funasr.download.name_maps_from_hub), copied: importing FunASR takes seconds.
FUNASR_HF = {"paraformer-zh": "funasr/paraformer-zh", "fsmn-vad": "funasr/fsmn-vad", "ct-punc": "funasr/ct-punc"}
FUNASR_MS = {
    "paraformer-zh": "iic/speech_seaco_paraformer_large_asr_nat-zh-cn-16k-common-vocab8404-pytorch",
    "fsmn-vad": "iic/speech_fsmn_vad_zh-cn-16k-common-pytorch",
    "ct-punc": "iic/punc_ct-transformer_cn-en-common-vocab471067-large",
}


def _modelscope_dir(repo: str) -> Path:
    """Where ModelScope keeps a model, without importing ModelScope."""
    root = Path(os.environ.get("MODELSCOPE_CACHE") or Path.home() / ".cache" / "modelscope" / "hub")
    return root / "models" / repo if (root / "models" / repo).exists() else root / repo


def _funasr_cached(alias: str) -> bool:
    from backend.providers.ai.asr import _is_funasr_model_dir

    try:
        from huggingface_hub import snapshot_download

        if _is_funasr_model_dir(Path(snapshot_download(FUNASR_HF[alias], local_files_only=True))):
            return True
    except Exception:
        pass
    return _is_funasr_model_dir(_modelscope_dir(FUNASR_MS[alias]))


def _funasr_fetch(alias: str) -> None:
    from backend.providers.ai.asr import _funasr_model_dir

    _funasr_model_dir(alias)


def _onnx_cached(repo: str, files: list[str]) -> bool:
    from backend.providers.ai.asr import _has_files

    try:
        from huggingface_hub import snapshot_download

        return _has_files(Path(snapshot_download(repo, local_files_only=True, allow_patterns=files)), files)
    except Exception:
        return False


def _onnx_fetch(repo: str, files: list[str]) -> None:
    from backend.providers.ai.asr import onnx_model_dir

    onnx_model_dir(repo, files)


_FUNASR = ("paraformer-zh", "fsmn-vad", "ct-punc")


def _funasr_fetch_all() -> None:
    for alias in _FUNASR:
        _funasr_fetch(alias)


def _ocr_installed() -> bool:
    try:
        import rapidocr
    except ImportError:
        return False
    models = Path(rapidocr.__file__).parent / "models"
    return len(list(models.glob("*.onnx"))) >= 3


def _ocr_fetch() -> None:
    from backend.pipeline import screen_text

    screen_text._engine()


@dataclass
class Component:
    key: str
    label: str
    detail: str
    size: str
    check: Callable[[], bool]
    fetch: Callable[[], None] | None  # None: comes with the app, cannot be fetched here
    required: bool = False


def components(settings: AppSettings) -> list[Component]:
    """Everything the app can use on this machine; required ones first."""
    from backend.providers.ai.asr import PARAFORMER_ONNX, PUNCT_ONNX

    items = [
        Component("paraformer", "Nhận dạng giọng nói (Paraformer)", "Nghe lời thoại tiếng Trung.", "~240 MB",
                  lambda: _onnx_cached(*PARAFORMER_ONNX), lambda: _onnx_fetch(*PARAFORMER_ONNX)),
        Component("punc", "Đặt dấu câu (CT-Transformer)", "Thêm dấu câu cho lời thoại trước khi dịch.", "~290 MB",
                  lambda: _onnx_cached(*PUNCT_ONNX), lambda: _onnx_fetch(*PUNCT_ONNX)),
        Component("ocr", "Đọc chữ trên hình (OCR)", "Tìm chữ Trung trên video để làm mờ và dịch.", "~15 MB",
                  _ocr_installed, _ocr_fetch),
        Component("ffmpeg", "FFmpeg", "Cắt, ghép phụ đề và xuất video. Cài cùng app.", "",
                  lambda: shutil.which("ffmpeg") is not None, None),
    ]
    for c in items:
        c.required = True  # the series always uses Paraformer, whatever Settings picks for single videos

    for size, repo in WHISPER_REPOS.items():
        mlx = _apple_silicon()
        repo = MLX_WHISPER_REPOS[size] if mlx else repo
        items.append(Component(
            f"whisper-{size}", f"Whisper {size}", "Nhận dạng giọng nói khác, hợp phương ngữ hoặc nhạc nền lớn.",
            "~1.6 GB" if size == "large-v3-turbo" else "~3 GB",
            lambda repo=repo: _hf_cached(repo), lambda repo=repo: _hf_fetch(repo),
            required=settings.whisper_model == size,
        ))

    items.append(Component(
        "funasr", "Paraformer bản FunASR (PyTorch)", "Cùng mô hình Paraformer, chạy bằng PyTorch: nặng, nạp chậm.",
        "~2 GB", lambda: all(_funasr_cached(a) for a in _FUNASR), _funasr_fetch_all,
        required=settings.whisper_model == "paraformer-funasr",
    ))

    from backend.providers.ai.asr import _SHERPA_SENSEVOICE_REPO

    patterns = ["model.int8.onnx", "model.onnx", "tokens.txt"]
    items.append(Component(
        "sensevoice", "SenseVoice ONNX", "Nhận dạng giọng nói nhẹ, nhanh trên máy yếu.", "~230 MB",
        lambda: _hf_cached(_SHERPA_SENSEVOICE_REPO, allow_patterns=patterns),
        lambda: _hf_fetch(_SHERPA_SENSEVOICE_REPO, allow_patterns=patterns),
        required=settings.whisper_model == "sensevoice-onnx",
    ))

    if _apple_silicon():
        from backend.providers.ai.local import _MODEL, _REVISION

        items.append(Component(
            "hymt", "Bộ dịch offline Hy-MT3", "Dịch Trung sang Thái ngay trên Mac, không cần mạng.", "~2 GB",
            lambda: _hf_cached(_MODEL, revision=_REVISION), lambda: _hf_fetch(_MODEL, revision=_REVISION),
            required=settings.translation_provider == "local",
        ))
    return sorted(items, key=lambda c: not c.required)


@dataclass
class _Job:
    state: str = "idle"  # idle | downloading | error
    message: str = ""


@dataclass
class ComponentManager:
    """Downloads run one at a time in the background; the page polls status()."""

    jobs: dict[str, _Job] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _queue: list[Component] = field(default_factory=list)
    _worker: threading.Thread | None = None

    def status(self, settings: AppSettings) -> list[dict]:
        out = []
        for c in components(settings):
            job = self.jobs.get(c.key, _Job())
            installed = job.state != "downloading" and _safe(c.check)
            out.append({
                "key": c.key, "label": c.label, "detail": c.detail, "size": c.size, "required": c.required,
                "installed": installed, "can_download": c.fetch is not None,
                "state": job.state, "message": job.message,
            })
        return out

    def download(self, settings: AppSettings, keys: list[str] | None = None) -> list[str]:
        """Queue the given components, or every required one that is missing. Returns the keys queued."""
        wanted = [c for c in components(settings) if c.fetch is not None and (
            c.key in keys if keys is not None else c.required and not _safe(c.check))]
        with self._lock:
            queued = []
            for c in wanted:
                if self.jobs.get(c.key, _Job()).state == "downloading":
                    continue
                self.jobs[c.key] = _Job("downloading", "Đang chờ tải…")
                self._queue.append(c)
                queued.append(c.key)
            if queued and (self._worker is None or not self._worker.is_alive()):
                self._worker = threading.Thread(target=self._run, daemon=True)
                self._worker.start()
        return queued

    def _run(self) -> None:
        while True:
            with self._lock:
                if not self._queue:
                    return
                c = self._queue.pop(0)
            self.jobs[c.key] = _Job("downloading", "Đang tải…")
            try:
                c.fetch()  # type: ignore[misc]
                self.jobs[c.key] = _Job()
            except Exception as exc:
                self.jobs[c.key] = _Job("error", " ".join(str(exc).split())[:300] or "Tải thất bại")


def _safe(check: Callable[[], bool]) -> bool:
    try:
        return bool(check())
    except Exception:
        return False

