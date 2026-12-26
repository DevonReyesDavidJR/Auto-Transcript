from concurrent.futures import ThreadPoolExecutor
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

# MLX streams are per-thread: a model loaded on one thread fails on another
# ("There is no Stream(gpu, 0) in current thread"), so all MLX work runs here.
MLX_THREAD = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mlx")

_WHISPER_MODEL_CACHE: dict[tuple[str, str, str], Any] = {}
_FUNASR_MODEL_CACHE: dict[str, Any] = {}
_SHERPA_MODEL_CACHE: dict[str, Any] = {}
_SHERPA_SENSEVOICE_REPO = "csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"
# Paraformer-large (the model FunASR runs) exported to ONNX, with a start time per character,
# and the CT-Transformer that puts in the punctuation: ~530 MB together instead of ~2 GB.
PARAFORMER_ONNX = ("csukuangfj/sherpa-onnx-paraformer-zh-2023-09-14", ["model.int8.onnx", "tokens.txt"])
PUNCT_ONNX = ("csukuangfj/sherpa-onnx-punct-ct-transformer-zh-en-vocab272727-2024-04-12", ["model.onnx"])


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



def hf_snapshot(repo: str, **kwargs: Any) -> str:
    """The model's folder: from the cache when it is there (no network), else downloaded now."""
    from huggingface_hub import snapshot_download
    from huggingface_hub.errors import LocalEntryNotFoundError

    try:
        return snapshot_download(repo, local_files_only=True, **kwargs)
    except LocalEntryNotFoundError:
        # A model picked later in Settings was never fetched by setup: get it now.
        return snapshot_download(repo, **kwargs)

def _has_files(folder: Path, files: list[str]) -> bool:
    return all((folder / f).is_file() and (folder / f).stat().st_size > 0 for f in files)


def onnx_model_dir(repo: str, files: list[str]) -> Path:
    """The folder holding files of the Hugging Face repo, downloaded again if a download was cut short."""
    from huggingface_hub import snapshot_download

    folder = Path(hf_snapshot(repo, allow_patterns=files))
    if not _has_files(folder, files):
        folder = Path(snapshot_download(repo, allow_patterns=files, force_download=True))
    if not _has_files(folder, files):
        raise RuntimeError(f"Could not download {', '.join(files)} of {repo}")
    return folder


def _transcribe_with_mlx(audio_path: Path, model_size: str) -> list[Segment] | None:
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        return None
    try:
        import mlx_whisper
    except ImportError:
        return None

    repo = _MLX_REPO_MAP.get(model_size, "mlx-community/whisper-large-v3-turbo")
    result = MLX_THREAD.submit(
        mlx_whisper.transcribe,
        str(audio_path),
        path_or_hf_repo=hf_snapshot(repo),
        language="zh",
        initial_prompt="以下是普通话字幕。",
        condition_on_previous_text=False,
        word_timestamps=True,
        no_speech_threshold=0.6,
        compression_ratio_threshold=2.4,
    ).result()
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


_MAX_CUE_CHARS = 20  # short lines are joined up to this length
_MAX_CLAUSE_CHARS = 28  # one unbroken clause may run longer, since cutting it can split a word
_PAUSE_SEC = 0.28  # a natural breath between phrases starts a new subtitle, so none is cut mid-phrase
_JOIN_GAP_SEC = 0.6  # a too-short line joins the next one across a pause shorter than this
_MIN_CUE_SEC = 1.0

_Char = tuple[str, float, float]


def _timed_chars(
    text: str, start_sec: float, end_sec: float, units: list[tuple[float, float]] | None = None
) -> list[_Char]:
    """Give every character its spoken time. units holds one (start, end) per Chinese character or Latin word.

    Without usable units the time is spread evenly, which is only a guess.
    """
    words = re.findall(r"[A-Za-z0-9']+|[^\W_]|[\W_]", to_simplified_chinese(text))
    spoken = sum(w[0].isalnum() for w in words)
    if not units or len(units) != spoken:
        step = max(0.5, end_sec - start_sec) / max(1, spoken)
        units = [(start_sec + i * step, start_sec + (i + 1) * step) for i in range(spoken)]
    out: list[_Char] = []
    times = iter(units)
    at = max(0.0, start_sec)
    for word in words:
        if word[0].isalnum():
            start, end = next(times)
            start = max(0.0, start)
            at = max(start, end)
            out.append((word, start, at))
        else:
            out.append((word, at, at))
    return out


def _speech_cues(chars: list[_Char]) -> list[Segment]:
    """Cut a timed transcript into subtitles that start and end with the words they hold."""
    pieces: list[list[_Char]] = []
    previous = ""
    for char in chars:
        word, start, _ = char
        spoken = word[0].isalnum()
        if not pieces:
            if spoken:
                pieces.append([char])
        elif spoken and (previous in "，。？！；、" or start - pieces[-1][-1][2] >= _PAUSE_SEC):
            pieces.append([char])
        else:
            pieces[-1].append(char)
        previous = word

    def halve(piece: list[_Char]) -> list[list[_Char]]:
        if len(piece) <= _MAX_CLAUSE_CHARS:
            return [piece]
        middle = len(piece) // 2
        cut = max(
            range(len(piece) // 3, len(piece) * 2 // 3 + 1),
            key=lambda i: (round(piece[i][1] - piece[i - 1][2], 2), -abs(i - middle)),
        )
        return halve(piece[:cut]) + halve(piece[cut:])

    cues: list[list[_Char]] = []
    for piece in (part for whole in pieces for part in halve(whole)):
        if cues:
            last = cues[-1]
            last_short = last[-1][2] - last[0][1] < _MIN_CUE_SEC
            short = piece[-1][2] - piece[0][1] < _MIN_CUE_SEC
            if (
                (last_short or (short and last[-1][0] not in "。？！"))
                and piece[0][1] - last[-1][2] < _JOIN_GAP_SEC
                and len(last) + len(piece) <= _MAX_CUE_CHARS
            ):
                last.extend(piece)
                continue
        cues.append(piece)

    segments: list[Segment] = []
    for i, cue in enumerate(cues):
        start = max(cue[0][1], segments[-1].end_sec if segments else 0.0)
        # A very short line stays up long enough to read, but never into the next one.
        room = cues[i + 1][0][1] if i + 1 < len(cues) else start + _MIN_CUE_SEC
        end = max(cue[-1][2], min(start + _MIN_CUE_SEC, room), start + 0.2)
        text = "".join(word for word, _, _ in cue).strip()
        segments.append(Segment(index=i, start_sec=round(start, 3), end_sec=round(end, 3), zh_text=text))
    return segments


def _is_funasr_model_dir(path: Path) -> bool:
    """A complete FunASR model folder. A download cut short keeps the config but not model.pt, and
    FunASR then runs on random weights and writes gibberish without any error."""
    weights = path / "model.pt"
    has_config = (path / "configuration.json").is_file() or (path / "config.yaml").is_file()
    return has_config and weights.is_file() and weights.stat().st_size > 0


def _funasr_model_dir(alias: str) -> tuple[str, str]:
    """Download a FunASR model and return (local_dir, hub), trying HuggingFace then ModelScope.

    FunASR swallows download errors and then fails with a misleading
    "model 'ct-punc' is not registered", so models are fetched here first
    and a failure reports what actually went wrong.
    """
    from funasr.download.name_maps_from_hub import name_maps_hf, name_maps_ms

    errors: list[str] = []
    try:
        from huggingface_hub import snapshot_download as hf_download

        repo = name_maps_hf.get(alias, alias)
        path = Path(hf_download(repo))
        if not _is_funasr_model_dir(path):
            path = Path(hf_download(repo, force_download=True))  # the cached copy is missing files
        if _is_funasr_model_dir(path):
            return str(path), "hf"
        errors.append(f"HuggingFace: incomplete model folder {path}")
    except Exception as exc:  # network, auth, interrupted download, ...
        errors.append(f"HuggingFace: {exc}")
    try:
        from modelscope.hub.snapshot_download import snapshot_download as ms_download

        path = Path(ms_download(name_maps_ms.get(alias, alias)))
        if _is_funasr_model_dir(path):
            return str(path), "ms"
        errors.append(f"ModelScope: incomplete model folder {path}")
    except Exception as exc:
        errors.append(f"ModelScope: {exc}")
    raise RuntimeError(f"Could not download FunASR model '{alias}'. " + " | ".join(errors))


class FunASRParaformer(ASRProvider):
    """Paraformer-zh + FSMN-VAD + CT-Punc on PyTorch (FunASR): same model as SherpaParaformerASR, ~2 GB."""

    def __init__(self, model_name: str = "paraformer-zh") -> None:
        self.model_name = model_name
        self._model: Any = None

    def _get_model(self) -> Any:
        if self._model is None:
            from funasr import AutoModel

            if isinstance(AutoModel, type) and self.model_name in _FUNASR_MODEL_CACHE:
                self._model = _FUNASR_MODEL_CACHE[self.model_name]
            else:
                model_dir, model_hub = _funasr_model_dir(self.model_name)
                vad_dir, vad_hub = _funasr_model_dir("fsmn-vad")
                punc_dir, punc_hub = _funasr_model_dir("ct-punc")
                self._model = AutoModel(
                    model=model_dir,
                    hub=model_hub,
                    vad_model=vad_dir,
                    vad_kwargs={"max_single_segment_time": 6000, "hub": vad_hub},
                    punc_model=punc_dir,
                    punc_kwargs={"hub": punc_hub},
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
                pred_timestamp=True,  # real per-character times, otherwise sentences snap to 6-second blocks
            )

        chars: list[_Char] = []
        for item in results or []:
            if not isinstance(item, dict):
                continue
            sentences = item.get("sentence_info") or []
            full_text = str(item.get("text", ""))
            # When FunASR falls back to a single unpunctuated VAD segment, use the punctuated full text.
            if len(sentences) == 1 and full_text and not re.search(r"[，。？！；]", str(sentences[0].get("text", ""))):
                sentences = [{**sentences[0], "text": full_text}]
            elif not sentences and full_text:
                sentences = [{"text": full_text, "start": 0, "end": 4000, "timestamp": item.get("timestamp")}]
            for sent in sentences:
                start_ms = float(sent.get("start", 0.0))
                chars += _timed_chars(
                    str(sent.get("text", "")),
                    start_ms / 1000.0,
                    float(sent.get("end", start_ms + 500.0)) / 1000.0,
                    [(s / 1000.0, e / 1000.0) for s, e in sent.get("timestamp") or []],
                )
        return _speech_cues(chars)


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


def _speech_pcm(audio_path: Path) -> tuple[Any, int, list[tuple[float, float]]]:
    """The audio as 16 kHz mono floats, its sample rate, and the windows where someone speaks."""
    import wave

    import numpy as np

    with tempfile.TemporaryDirectory(prefix="sherpa_") as tmp_dir:
        wav_path = Path(tmp_dir) / "audio_16k.wav"
        subprocess.run(
            ["ffmpeg", "-y", "-i", str(audio_path), "-vn", "-ar", "16000", "-ac", "1", "-acodec", "pcm_s16le",
             str(wav_path)],
            check=True,
            capture_output=True,
            text=True,
        )
        with wave.open(str(wav_path), "rb") as wf:
            sr = wf.getframerate()
            pcm = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
        total_sec = len(pcm) / float(sr) if sr > 0 else 0.0
        return pcm, sr, _detect_speech_windows(wav_path, total_sec)


def _paraformer_units(tokens: list[str], starts: list[float], w_start: float, w_end: float) -> list[tuple[float, float]]:
    """One (start, end) per spoken unit, Latin word pieces ("ev@@", "ery") joined into one word.

    Paraformer marks each character where its predictor fires, and at a breath that mark can land one
    character early or late. A gap between two marks would then cut a name in two ("我叫林 / 雨"), so
    the units of one speech window touch: each runs from the previous mark to its own. Subtitles are cut
    at punctuation and at the silences between windows instead."""
    words: list[tuple[str, float]] = []
    pending: tuple[str, float] | None = None
    for token, start in zip(tokens, starts):
        text, start = (pending[0] + token, pending[1]) if pending else (token, start)
        if text.endswith("@@"):
            pending = (text[:-2], start)
            continue
        pending = None
        words.append((text, start))
    if pending:
        words.append(pending)
    span = w_end - w_start
    units = []
    for i, (_, mark) in enumerate(words):
        start = words[i - 1][1] if i else max(0.0, mark - 0.25)
        end = min(span, mark + 0.3) if i == len(words) - 1 else mark
        units.append((round(w_start + start, 3), round(w_start + max(start, end), 3)))
    return units


class SherpaParaformerASR(ASRProvider):
    """Paraformer-zh on ONNX Runtime (sherpa-onnx), with CT-Transformer punctuation: FunASR's accuracy,
    loaded in about two seconds."""

    def __init__(self) -> None:
        self._recognizer: Any = None
        self._punct: Any = None

    def _load(self) -> None:
        if self._recognizer is not None:
            return
        key = PARAFORMER_ONNX[0]
        if key not in _SHERPA_MODEL_CACHE:
            import sherpa_onnx

            threads = max(2, min(8, os.cpu_count() or 4))
            model = onnx_model_dir(*PARAFORMER_ONNX)
            punct = onnx_model_dir(*PUNCT_ONNX)
            _SHERPA_MODEL_CACHE[key] = (
                sherpa_onnx.OfflineRecognizer.from_paraformer(
                    paraformer=str(model / "model.int8.onnx"), tokens=str(model / "tokens.txt"), num_threads=threads
                ),
                sherpa_onnx.OfflinePunctuation(
                    sherpa_onnx.OfflinePunctuationConfig(
                        model=sherpa_onnx.OfflinePunctuationModelConfig(
                            ct_transformer=str(punct / "model.onnx"), num_threads=min(threads, 4)
                        )
                    )
                ),
            )
        self._recognizer, self._punct = _SHERPA_MODEL_CACHE[key]

    def transcribe(self, audio_path: Path) -> list[Segment]:
        if self._recognizer is None or self._punct is None:
            self._load()
        pcm, sr, windows = _speech_pcm(audio_path)
        windows = [(a, b) for a, b in windows if min(len(pcm), int(b * sr)) - int(a * sr) >= int(sr * 0.15)]
        streams = []
        for w_start, w_end in windows:
            stream = self._recognizer.create_stream()
            stream.accept_waveform(sr, pcm[int(w_start * sr):min(len(pcm), int(w_end * sr))])
            streams.append(stream)
        if streams:
            self._recognizer.decode_streams(streams)  # one call: ONNX Runtime batches the windows
        chars: list[_Char] = []
        for (w_start, w_end), stream in zip(windows, streams):
            result = stream.result
            text = to_simplified_chinese(result.text)
            if not text:
                continue
            units = _paraformer_units(list(result.tokens), list(result.timestamps), w_start, w_end)
            chars += _timed_chars(self._punct.add_punctuation(text), w_start, w_end, units)
        return _speech_cues(chars)


def _token_chars(tokens: list[str], starts: list[float], w_start: float, w_end: float) -> list[_Char]:
    """SenseVoice gives each token a start time only, so a token lasts until the next one, 0.4s at most."""
    if len(tokens) != len(starts):
        return []
    ends = [*starts[1:], w_end - w_start]
    out: list[_Char] = []
    for token, start, end in zip(tokens, starts, ends):
        text = to_simplified_chinese(token.replace("▁", " ")) or " "
        start += w_start
        end = min(w_start + end, start + 0.4, w_end) if text[0].isalnum() else start
        out.append((text, start, max(start, end)))
    return out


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

        chars: list[_Char] = []
        for w_start, w_end in windows:
            i0 = max(0, int(w_start * sr))
            i1 = min(len(pcm), int(w_end * sr))
            if i1 - i0 < int(sr * 0.15):
                continue
            stream = recognizer.create_stream()
            stream.accept_waveform(sr, pcm[i0:i1])
            recognizer.decode_stream(stream)
            result = stream.result
            chars += _token_chars(result.tokens, result.timestamps, w_start, w_end) or _timed_chars(
                result.text, w_start, w_end
            )
        return _speech_cues(chars)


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
                from huggingface_hub.errors import LocalEntryNotFoundError

                try:
                    self._model = WhisperModel(
                        self.model_size,
                        device=self.device,
                        compute_type=self.compute_type,
                        local_files_only=True,
                    )
                except LocalEntryNotFoundError:
                    # Not downloaded yet (setup only fetches the default model): download it now.
                    self._model = WhisperModel(
                        self.model_size,
                        device=self.device,
                        compute_type=self.compute_type,
                        local_files_only=False,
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
                word_timestamps=True,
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
