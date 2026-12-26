import threading

import pytest
from fastapi.testclient import TestClient

from classsimvr.app import app, microphone_manager


@pytest.fixture
def warmup(monkeypatch):
    started, release = threading.Event(), threading.Event()

    def load():
        started.set()
        release.wait(5)

    monkeypatch.setattr(microphone_manager.listener._transcriber, "warmup", load)
    yield started
    release.set()


def test_warmup_loads_in_the_background_when_enabled(warmup, monkeypatch):
    monkeypatch.setenv("WHISPER_WARMUP", "true")
    with TestClient(app) as client:
        assert warmup.wait(5)
        # The model is still loading here, and the server already answers.
        assert client.get("/api/v1/health").status_code == 200


@pytest.mark.parametrize("setting", [None, "false", ""])
def test_warmup_is_off_by_default(warmup, monkeypatch, setting):
    if setting is None:
        monkeypatch.delenv("WHISPER_WARMUP", raising=False)
    else:
        monkeypatch.setenv("WHISPER_WARMUP", setting)
    with TestClient(app):
        assert not warmup.wait(0.2)


def test_failed_warmup_does_not_raise(monkeypatch):
    def fail():
        raise RuntimeError("model unavailable")

    monkeypatch.setattr(microphone_manager.listener._transcriber, "warmup", fail)
    microphone_manager.listener.warmup_transcriber()
