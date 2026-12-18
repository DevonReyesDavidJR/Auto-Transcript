"""A model that is not on the machine yet is downloaded, not reported as missing."""
from huggingface_hub.errors import LocalEntryNotFoundError

from backend.providers.ai import asr


def test_snapshot_reads_the_cache_first(monkeypatch):
    calls = []

    def fake(repo, **kw):
        calls.append(kw.get("local_files_only", False))
        return "/cache/" + repo

    monkeypatch.setattr("huggingface_hub.snapshot_download", fake)
    assert asr.hf_snapshot("org/model") == "/cache/org/model"
    assert calls == [True]  # cached: no network


def test_snapshot_downloads_a_model_not_cached_yet(monkeypatch):
    calls = []

    def fake(repo, **kw):
        calls.append(kw.get("local_files_only", False))
        if kw.get("local_files_only"):
            raise LocalEntryNotFoundError("Cannot find an appropriate cached snapshot folder")
        return "/downloaded/" + repo

    monkeypatch.setattr("huggingface_hub.snapshot_download", fake)
    assert asr.hf_snapshot("org/model", revision="abc") == "/downloaded/org/model"
    assert calls == [True, False]


def test_whisper_downloads_a_model_not_cached_yet(monkeypatch):
    import faster_whisper

    made = []

    class FakeWhisper:
        def __init__(self, size, device, compute_type, local_files_only):
            made.append(local_files_only)
            if local_files_only:
                raise LocalEntryNotFoundError("Cannot find an appropriate cached snapshot folder")

    monkeypatch.setattr(faster_whisper, "WhisperModel", FakeWhisper)
    asr._WHISPER_MODEL_CACHE.clear()
    asr.FasterWhisperASR(model_size="large-v3")._get_model()
    assert made == [True, False]
