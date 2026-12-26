from urllib.parse import urlsplit

import pytest
import os
import time
from fastapi import FastAPI
from fastapi.testclient import TestClient
from itsdangerous import TimestampSigner

from classsimvr.routes.microphone import MicrophoneResponseQueue, MicrophoneStopResponse
from classsimvr.services.contracts import BehaviorResponse
from classsimvr.services.tts import TextToSpeechService


@pytest.fixture
def cloud(tmp_path, monkeypatch):
    from classsimvr.routes.tts_media import install_tts_media
    from classsimvr.services.tts_media import TTSMedia

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://classroom.example")
    monkeypatch.setenv("JWT_SECRET", "fixture-signing-secret-for-test-environment")
    monkeypatch.delenv("TTS_MEDIA_SECRET", raising=False)
    media = TTSMedia.from_env(root=tmp_path)
    public = tmp_path / "audio"
    public.mkdir()
    (public / "previous.mp3").write_bytes(b"legacy")
    app = FastAPI()
    install_tts_media(app, media)
    service = TextToSpeechService(media=media)

    async def render(text, voice, path):
        path.write_bytes(b"fake-mp3")

    monkeypatch.setattr(service, "_save_audio", render)
    return service, TestClient(app), public


def test_cloud_microphone_reply_uses_ready_mp3_in_the_students_registered_voice(cloud, monkeypatch):
    from classsimvr.services.behavior import BehaviorService
    from classsimvr.services.microphone_commands import MicrophoneCommandRouter

    service, client, _ = cloud
    voices = []

    async def render(text, voice, path):
        voices.append(voice)
        path.write_bytes(b"ethan-mp3")

    monkeypatch.setattr(service, "_save_audio", render)
    router = MicrophoneCommandRouter(behavior=BehaviorService(client=object()), tts=service)
    reply, = router.handle("Ethan, please stand up.", session_id="db:12").responses

    assert (reply.persona_id, reply.action, reply.speak) == ("ethan-luna", "STAND", True)
    assert reply.audio_url.startswith("https://classroom.example/api/v1/media/tts/")
    assert reply.audio_url.endswith(".mp3")
    assert client.get(reply.audio_url).content == b"ethan-mp3"
    assert voices == ["fil-PH-AngeloNeural"]


@pytest.mark.parametrize("dialogue", ["Private classroom reply", "Yes, Ma'am!"])
def test_cloud_media_supports_headerless_playback_and_denies_unsigned_audio(cloud, dialogue):
    service, client, public = cloud
    url = service.synthesize(dialogue, "db:12-persona")
    assert url.startswith("https://classroom.example/api/v1/media/tts/")
    assert url.endswith(".mp3")
    file, = service.output_dir.glob("*.mp3")
    assert not file.is_relative_to(public)
    response = client.get(url)
    assert response.content == b"fake-mp3"
    assert response.headers["content-type"] == "audio/mpeg"
    assert "no-store" in response.headers["cache-control"]
    assert client.head(url).headers["content-length"] == "8"
    partial = client.get(url, headers={"Range": "bytes=2-4"})
    assert partial.status_code == 206 and partial.content == b"ke-"
    assert partial.headers["content-range"] == "bytes 2-4/8"
    for path in ("/audio/previous.mp3", "/audio/" + file.name,
                 "/api/v1/media/tts/" + file.name):
        assert client.get(path).status_code == 404
    token_path = urlsplit(url).path
    damaged = token_path.rsplit("/", 1)[0] + "/x" + token_path.rsplit("/", 1)[1]
    assert client.get(damaged).status_code == 404


def test_delayed_poll_issues_fresh_playback_window(cloud, monkeypatch):
    service, client, _ = cloud
    now = 1000
    monkeypatch.setattr(TimestampSigner, "get_timestamp", lambda self: now)
    url = service.synthesize("Private reply", "db:4-student")
    reply = BehaviorResponse(persona_id="student", dialogue="Private reply", speak=True,
                             emotion="neutral", action="TALK", audio_url=url)
    queue = MicrophoneResponseQueue(items=[
        MicrophoneStopResponse(transcript="Question", target="student", responses=[reply])
    ])
    now += 3600
    assert client.get(url).status_code == 404
    delivered = queue.model_dump(mode="json")["items"][0]["responses"][0]["audio_url"]
    assert delivered != url and client.get(delivered).content == b"fake-mp3"
    assert client.get(url).status_code == 404


def test_railway_defaults_to_signed_https_and_requires_a_key(tmp_path, monkeypatch):
    from classsimvr.services.tts_media import TTSMedia

    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    monkeypatch.setenv("RAILWAY_PUBLIC_DOMAIN", "classroom.example")
    monkeypatch.setenv("JWT_SECRET", "")
    monkeypatch.setenv("TTS_MEDIA_SECRET", "")
    with pytest.raises(ValueError, match="secret"):
        TTSMedia.from_env(root=tmp_path)
    monkeypatch.setenv("JWT_SECRET", "fixture-signing-secret-for-test-environment")
    assert TTSMedia.from_env(root=tmp_path).base_url == "https://classroom.example"
    monkeypatch.setenv("PUBLIC_BASE_URL", "http://127.0.0.1:8000")
    with pytest.raises(ValueError, match="HTTPS"):
        TTSMedia.from_env(root=tmp_path)


def test_signed_playback_tokens_are_not_logged_or_left_in_uvicorn_access_logs(cloud, caplog):
    service, client, _ = cloud
    url = service.synthesize("Private reply", "db:4-student")
    token = urlsplit(url).path.rsplit("/", 1)[-1]

    assert client.get(url).status_code == 200
    assert token not in caplog.text
    entrypoint = __import__("pathlib").Path(__file__).resolve().parents[1] / "docker" / "entrypoint.sh"
    assert "--no-access-log" in entrypoint.read_text(encoding="utf-8")


def test_private_tts_cleanup_removes_only_expired_unreferenced_files(cloud):
    service, _, _ = cloud
    old_file = service.synthesize("Old response", "db:4-student")
    protected_file = service.synthesize("Queued response", "db:5-student")
    fresh_file = service.synthesize("Fresh response", "db:6-student")
    media = service.media
    old_path = media.output_dir / media.filename_from_url(old_file)
    protected_path = media.output_dir / media.filename_from_url(protected_file)
    fresh_path = media.output_dir / media.filename_from_url(fresh_file)
    assert old_path and protected_path and fresh_path
    stale = time.time() - service.media.retention_seconds - 10
    os.utime(old_path, (stale, stale))
    os.utime(protected_path, (stale, stale))

    deleted = media.cleanup_expired(protected_filenames={protected_path.name}, now=time.time())

    assert deleted == 1
    assert not old_path.exists()
    assert protected_path.exists()
    assert fresh_path.exists()


def test_refreshing_queued_tts_url_renews_file_retention(cloud):
    service, _, _ = cloud
    url = service.synthesize("Queued response", "db:7-student")
    path = service.media.output_dir / service.media.filename_from_url(url)
    assert path
    stale = time.time() - 10_000
    os.utime(path, (stale, stale))

    refreshed = service.media.refresh_queued_url(url)

    assert refreshed
    assert path.stat().st_mtime > stale


def test_cleanup_scan_protects_pending_audio_and_fails_closed_on_malformed_receipts(cloud):
    import json
    from unittest.mock import Mock

    from scripts.cleanup_private_tts import queued_media_filenames

    service, _, _ = cloud
    url = service.synthesize("Queued response", "db:8-student")
    row = {"responses": [{"audio_url": url}]}
    db = Mock()
    db.execute.return_value.scalars.return_value = [json.dumps(row)]
    protected = queued_media_filenames(db, service.media)
    assert protected == {service.media.filename_from_url(url)}

    db.execute.return_value.scalars.return_value = ["not-json"]
    with pytest.raises(RuntimeError, match="cleanup aborted"):
        queued_media_filenames(db, service.media)
