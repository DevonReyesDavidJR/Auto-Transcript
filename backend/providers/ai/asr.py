from functools import lru_cache
import os
from pathlib import Path
import platform
import re
import subprocess
import tempfile
from typing import Any

from backend.models import Segment
from backend.providers.ai.base import ASRProvider

_WHISPER_MODEL_CACHE: dict[tuple[str, str, str], Any] = {}
_FUNASR_MODEL_CACHE: dict[str, Any] = {}
_SHERPA_MODEL_CACHE: dict[str, Any] = {}
_SHERPA_SENSEVOICE_REPO = "csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"


@lru_cache(maxsize=1)
def _get_opencc():
    try:
        from opencc import OpenCC

        return OpenCC("t2s")
    except ImportError:
        return None


def to_simplified_chinese(text: str) -> str:
    """Convert any Traditional Chinese characters to standard Mainland Simplified Chinese."""
    cleaned = text.strip()
    if not cleaned:
        return ""
    cc = _get_opencc()
    return cc.convert(cleaned) if cc is not None else cleaned

_MLX_REPO_MAP = {
    "tiny": "mlx-community/whisper-tiny-mlx",
    "base": "mlx-community/whisper-base-mlx",
    "small": "mlx-community/whisper-small-mlx",
    "medium": "mlx-community/whisper-medium-mlx",
    "large-v3": "mlx-community/whisper-large-v3-mlx",
    "large-v3-turbo": "mlx-community/whisper-large-v3-turbo",
}


def _extract_segment_fields(raw: Any) -> tuple[float, float, str]:
    if isinstance(raw, dict):
        return float(raw["start"]), float(raw["end"]), str(raw.get("text", "")).strip()
    return (
        float(getattr(raw, "start", 0.0)),
        float(getattr(raw, "end", 0.0)),
        str(getattr(raw, "text", "")).strip(),
    )


def _transcribe_with_mlx(audio_path: Path, model_size: str) -> list[Segment] | None:
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        return None
    try:
        from huggingface_hub import snapshot_download
        import mlx_whisper
    except ImportError:
        return None

    repo = _MLX_REPO_MAP.get(model_size, "mlx-community/whisper-large-v3-turbo")
    result = mlx_whisper.transcribe(
        str(audio_path),
        path_or_hf_repo=snapshot_download(repo, local_files_only=True),
        language="zh",
        initial_prompt="以下是普通话字幕。",
        condition_on_previous_text=False,
        no_speech_threshold=0.6,
        compression_ratio_threshold=2.4,
    )
    raw_segments = result.get("segments") if isinstance(result, dict) else []
    segments: list[Segment] = []
    for raw in raw_segments or []:
        start_sec, end_sec, text = _extract_segment_fields(raw)
        text = to_simplified_chinese(text)
        if not text:
            continue
        segments.append(
            Segment(
                index=len(segments),
                start_sec=start_sec,
                end_sec=end_sec,
                zh_text=text,
            )
        )
    return segments


def _split_punctuated_chinese(
    text: str, start_sec: float, end_sec: float, max_chars: int = 20
) -> list[tuple[float, float, str]]:
    """Split long Chinese text at natural punctuation into readable subtitle chunks."""
    cleaned = to_simplified_chinese(text)
    if not cleaned:
        return []
    duration = max(0.5, end_sec - start_sec)
    if len(cleaned) <= max_chars:
        return [(round(start_sec, 3), round(start_sec + duration, 3), cleaned)]

    clauses = [c.strip() for c in re.findall(r"[^，。？！；、]+[，。？！；、]?", cleaned) if c.strip()]
    if len(clauses) <= 1:
        clauses = [cleaned[i : i + max_chars] for i in range(0, len(cleaned), max_chars)]

    chunks: list[str] = []
    buf = ""
    for clause in clauses:
        if buf and len(buf) + len(clause) > max_chars:
            chunks.append(buf)
            buf = clause
        else:
            buf += clause
    if buf:
        chunks.append(buf)

    total_chars = sum(len(c) for c in chunks) or 1
    out: list[tuple[float, float, str]] = []
    cursor = start_sec
    for idx, chunk in enumerate(chunks):
        seg_end = (
            start_sec + duration
            if idx == len(chunks) - 1
            else cursor + duration * (len(chunk) / total_chars)
        )
        out.append((round(cursor, 3), round(max(cursor + 0.2, seg_end), 3), chunk))
        cursor = seg_end
    return out


class FunASRParaformer(ASRProvider):
    """Alibaba FunASR Paraformer-zh + FSMN-VAD + CT-Punc for highest-accuracy Mandarin ASR."""

    def __init__(self, model_name: str = "paraformer-zh") -> None:
        self.model_name = model_name
        self._model: Any = None

    def _get_model(self) -> Any:
        if self._model is None:
            from funasr import AutoModel

            if isinstance(AutoModel, type) and self.model_name in _FUNASR_MODEL_CACHE:
                self._model = _FUNASR_MODEL_CACHE[self.model_name]
            else:
                self._model = AutoModel(
                    model=self.model_name,
                    vad_model="fsmn-vad",
                    vad_kwargs={"max_single_segment_time": 6000},
                    punc_model="ct-punc",
                    hub="hf",
                    disable_update=True,
                )
                if isinstance(AutoModel, type):
                    _FUNASR_MODEL_CACHE[self.model_name] = self._model
        return self._model

    def transcribe(self, audio_path: Path) -> list[Segment]:
        model = self._get_model()
        with tempfile.TemporaryDirectory(prefix="funasr_") as tmp_dir:
            wav_path = Path(tmp_dir) / "audio_16k.wav"
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-i",
                    str(audio_path),
                    "-vn",
                    "-ar",
                    "16000",
                    "-ac",
                    "1",
                    str(wav_path),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            results = model.generate(
                input=str(wav_path),
                batch_size_s=300,
                sentence_timestamp=True,
            )

        segments: list[Segment] = []
        for item in results or []:
            if not isinstance(item, dict):
                continue
            sentence_info = item.get("sentence_info") or []
            punctuated_full = to_simplified_chinese(str(item.get("text", "")))
            if sentence_info:
                # When FunASR falls back to a single unpunctuated VAD segment, use the punctuated full text.
                if (
                    len(sentence_info) == 1
                    and punctuated_full
                    and not re.search(r"[，。？！；]", str(sentence_info[0].get("text", "")))
                ):
                    start_s = float(sentence_info[0].get("start", 0.0)) / 1000.0
                    end_s = float(sentence_info[0].get("end", start_s * 1000.0 + 1000.0)) / 1000.0
                    for s_sec, e_sec, chunk in _split_punctuated_chinese(punctuated_full, start_s, end_s):
                        segments.append(
                            Segment(index=len(segments), start_sec=s_sec, end_sec=e_sec, zh_text=chunk)
                        )
                    continue

                for sent in sentence_info:
                    raw_text = str(sent.get("text", ""))
                    start_s = float(sent.get("start", 0.0)) / 1000.0
                    end_s = float(sent.get("end", start_s * 1000.0 + 500.0)) / 1000.0
                    for s_sec, e_sec, chunk in _split_punctuated_chinese(raw_text, start_s, end_s):
                        segments.append(
                            Segment(index=len(segments), start_sec=s_sec, end_sec=e_sec, zh_text=chunk)
                        )
            elif punctuated_full:
                for s_sec, e_sec, chunk in _split_punctuated_chinese(punctuated_full, 0.0, 4.0):
                    segments.append(
                        Segment(index=len(segments), start_sec=s_sec, end_sec=e_sec, zh_text=chunk)
                    )
        return segments


def _detect_speech_windows(wav_path: Path, total_sec: float) -> list[tuple[float, float]]:
    """Split audio into speech windows via FFmpeg silencedetect (2-10s chunks)."""
    proc = subprocess.run(
        [
            "ffmpeg",
            "-i",
            str(wav_path),
            "-af",
            "silencedetect=noise=-35dB:d=0.35",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    silences: list[tuple[float, float]] = []
    cur_start: float | None = None
    for line in (proc.stderr or "").splitlines():
        m_start = re.search(r"silence_start:\s*([0-9.]+)", line)
        if m_start:
            cur_start = float(m_start.group(1))
            continue
        m_end = re.search(r"silence_end:\s*([0-9.]+)", line)
        if m_end and cur_start is not None:
            silences.append((cur_start, float(m_end.group(1))))
            cur_start = None
    if cur_start is not None and total_sec > cur_start:
        silences.append((cur_start, total_sec))

    raw_windows: list[tuple[float, float]] = []
    cursor = 0.0
    for s_start, s_end in silences:
        if s_start - cursor >= 0.25:
            raw_windows.append((cursor, s_start))
        cursor = max(cursor, s_end)
    if total_sec - cursor >= 0.25:
        raw_windows.append((cursor, total_sec))
    if not raw_windows and total_sec > 0:
        raw_windows = [(0.0, total_sec)]

    # Cap each window to <= 12s so SenseVoice stays crisp and responsive
    windows: list[tuple[float, float]] = []
    for w_start, w_end in raw_windows:
        pos = w_start
        while w_end - pos > 12.0:
            windows.append((pos, pos + 10.0))
            pos += 10.0
        if w_end - pos >= 0.2:
            windows.append((pos, w_end))
    return windows


class SherpaSenseVoiceASR(ASRProvider):
    """Lightweight ONNX SenseVoice ASR (Alibaba) via sherpa-onnx — fast on Windows CPU & GPU."""

    def __init__(self, repo_id: str = _SHERPA_SENSEVOICE_REPO) -> None:
        self.repo_id = repo_id
        self._recognizer: Any = None

    def _get_recognizer(self) -> Any:
        if self._recognizer is None:
            import sherpa_onnx
            from huggingface_hub import snapshot_download

            if self.repo_id in _SHERPA_MODEL_CACHE:
                self._recognizer = _SHERPA_MODEL_CACHE[self.repo_id]
            else:
                model_dir = Path(
                    snapshot_download(
                        self.repo_id,
                        allow_patterns=["model.int8.onnx", "model.onnx", "tokens.txt"],
                    )
                )
                model_file = model_dir / "model.int8.onnx"
                if not model_file.is_file():
                    model_file = model_dir / "model.onnx"
                tokens_file = model_dir / "tokens.txt"
                self._recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                    model=str(model_file),
                    tokens=str(tokens_file),
                    language="zh",
                    use_itn=True,
                    num_threads=max(2, min(8, (os.cpu_count() or 4))),
                )
                _SHERPA_MODEL_CACHE[self.repo_id] = self._recognizer
        return self._recognizer

    def transcribe(self, audio_path: Path) -> list[Segment]:
        import wave
        import numpy as np

        recognizer = self._get_recognizer()
        with tempfile.TemporaryDirectory(prefix="sherpa_") as tmp_dir:
            wav_path = Path(tmp_dir) / "audio_16k.wav"
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-i",
                    str(audio_path),
                    "-vn",
                    "-ar",
                    "16000",
                    "-ac",
                    "1",
                    "-acodec",
                    "pcm_s16le",
                    str(wav_path),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            with wave.open(str(wav_path), "rb") as wf:
                sr = wf.getframerate()
                pcm = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
            total_sec = len(pcm) / float(sr) if sr > 0 else 0.0
            windows = _detect_speech_windows(wav_path, total_sec)

        segments: list[Segment] = []
        for w_start, w_end in windows:
            i0 = max(0, int(w_start * sr))
            i1 = min(len(pcm), int(w_end * sr))
            if i1 - i0 < int(sr * 0.15):
                continue
            stream = recognizer.create_stream()
            stream.accept_waveform(sr, pcm[i0:i1])
            recognizer.decode_stream(stream)
            raw_text = str(getattr(stream.result, "text", "")).strip()
            for s_sec, e_sec, chunk in _split_punctuated_chinese(raw_text, w_start, w_end):
                segments.append(
                    Segment(index=len(segments), start_sec=s_sec, end_sec=e_sec, zh_text=chunk)
                )
        return segments


class FasterWhisperASR(ASRProvider):
    def __init__(
        self,
        model_size: str = "large-v3-turbo",
        device: str = "auto",
        compute_type: str = "int8",
    ) -> None:
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self._model: Any = None

    def _get_model(self) -> Any:
        if self._model is None:
            from faster_whisper import WhisperModel

            cache_key = (self.model_size, self.device, self.compute_type)
            # Only reuse process cache when WhisperModel is not mocked in tests
            if isinstance(WhisperModel, type) and cache_key in _WHISPER_MODEL_CACHE:
                self._model = _WHISPER_MODEL_CACHE[cache_key]
            else:
                self._model = WhisperModel(
                    self.model_size,
                    device=self.device,
                    compute_type=self.compute_type,
                    local_files_only=True,
                )
                if isinstance(WhisperModel, type):
                    _WHISPER_MODEL_CACHE[cache_key] = self._model
        return self._model

    def transcribe(self, audio_path: Path) -> list[Segment]:
        # Prefer Apple Silicon MLX GPU unless faster_whisper.WhisperModel is mocked
        try:
            from faster_whisper import WhisperModel as _WM

            is_real_fw = isinstance(_WM, type)
        except ImportError:
            is_real_fw = True

        if is_real_fw and self._model is None:
            try:
                mlx_segs = _transcribe_with_mlx(audio_path, self.model_size)
                if mlx_segs is not None:
                    return mlx_segs
            except Exception:
                pass

        model = self._get_model()
        try:
            raw_segments, _info = model.transcribe(
                str(audio_path),
                language="zh",
                vad_filter=True,
                initial_prompt="以下是普通话字幕。",
                condition_on_previous_text=False,
            )
        except TypeError:
            raw_segments, _info = model.transcribe(
                str(audio_path), language="zh", vad_filter=True
            )
        segments: list[Segment] = []
        for raw in raw_segments:
            start_sec, end_sec, text = _extract_segment_fields(raw)
            text = to_simplified_chinese(text)
            if not text:
                continue
            segments.append(
                Segment(
                    index=len(segments),
                    start_sec=start_sec,
                    end_sec=end_sec,
                    zh_text=text,
                )
            )
        return segments


class OpenAIWhisperASR(ASRProvider):
    def __init__(self, api_key: str, model: str = "whisper-1") -> None:
        self.api_key = api_key
        self.model = model

    def transcribe(self, audio_path: Path) -> list[Segment]:
        from openai import OpenAI

        client = OpenAI(api_key=self.api_key)
        with Path(audio_path).open("rb") as audio_file:
            response = client.audio.transcriptions.create(
                model=self.model,
                file=audio_file,
                language="zh",
                response_format="verbose_json",
            )

        raw_segments = getattr(response, "segments", None) or []
        segments: list[Segment] = []
        for raw in raw_segments:
            start_sec, end_sec, text = _extract_segment_fields(raw)
            text = to_simplified_chinese(text)
            if not text:
                continue
            segments.append(
                Segment(
                    index=len(segments),
                    start_sec=start_sec,
                    end_sec=end_sec,
                    zh_text=text,
                )
            )
        return segments
