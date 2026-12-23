import pytest


@pytest.fixture(autouse=True)
def _no_backup_translators(monkeypatch):
    """Tests never reach Microsoft, Yandex or MyMemory: a test that wants them sets its own."""
    monkeypatch.setattr("backend.providers.ai.free_backups.BACKUPS", ())
