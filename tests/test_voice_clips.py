import io
import threading
import wave
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from classsimvr.app import app
from classsimvr.database import get_session
from classsimvr.models import AuthAccount, Base, Session, Trainee, Turn, VoiceClipReceipt
from classsimvr.routes.microphone import ListeningCoordinator, get_microphone_manager
from classsimvr.services.auth import create_access_token
from classsimvr.services.contracts import BehaviorResponse
from classsimvr.services.microphone_commands import CommandResult

VOICE = "/api/v1/sessions/1/voice"
POLL = "/microphone/responses?session_id=db:1"


def wav(frames=1600, rate=16000, width=2, channels=1):
    data = io.BytesIO()
    with wave.open(data, "wb") as stream:
        stream.setparams((channels, width, rate, 0, "NONE", ""))
        stream.writeframes(bytes([32]) * frames * width * channels)
    return data.getvalue()


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTH_JWT_SECRET", "isolated-voice-clip-test-secret-123456789")
    factory = sessionmaker(create_engine(f"sqlite:///{(tmp_path / 'voice.db').as_posix()}"))
    Base.metadata.create_all(factory.kw["bind"])
    now = datetime.now(timezone.utc)
    with factory.begin() as db:
        tokens = []
        for number in (1, 2):
            email = f"test{number}@example.invalid"
            db.add(Trainee(trainee_id=number, full_name="Test", email=email))
            account = AuthAccount(trainee_id=number, username=f"user{number}", email=email,
                                  password_hash="unused", is_active=True)
            db.add(account)
            db.flush()
            tokens.append("Bearer " + create_access_token(account)[0])
        db.add(Session(session_id=1, trainee_id=1, grade="Grade 4", subject="Mathematics",
                       session_mode="assessment", status="running",
                       assessment_started_at=now - timedelta(seconds=5),
                       assessment_ended_at=now + timedelta(seconds=60)))
    headers = {"Authorization": tokens[0], "Content-Type": "audio/wav",
               "X-Request-Id": str(uuid4()), "X-Clip-Sequence": "1",
               "X-Capture-Started-At": (now - timedelta(seconds=1.1)).isoformat(),
               "X-Capture-Ended-At": (now - timedelta(seconds=1)).isoformat()}

    def database():
        with factory() as db:
            yield db

    manager = ListeningCoordinator()
    manager.listener._transcriber = Mock()
    manager.listener._transcriber.transcribe.return_value = "Maria, stand up."
    manager.router.handle = Mock(return_value=CommandResult("maria-sandoval", [
        BehaviorResponse(persona_id="maria-sandoval", dialogue="", emotion="neutral", action="STAND", speak=False)
    ]))
    monkeypatch.setitem(app.dependency_overrides, get_session, database)
    monkeypatch.setitem(app.dependency_overrides, get_microphone_manager, lambda: manager)
    yield TestClient(app), headers, tokens[1], manager, factory
    manager.shutdown()


def test_capabilities_auth_queue_and_exact_replay(setup):
    client, headers, other, manager, factory = setup
    for method, path in (("get", VOICE + "/capabilities"), ("post", VOICE + "/clips"), ("get", POLL)):
        call = getattr(client, method)
        assert call(path, headers={k: v for k, v in headers.items() if k != "Authorization"}).status_code == 401
        assert call(path, headers={**headers, "Authorization": other}).status_code == 404
    assert client.get(VOICE + "/capabilities", headers=headers).json() == {"protocol": 1, "next_sequence": 1}
    def post(**changes):
        return client.post(VOICE + "/clips", content=wav(), headers={**headers, **changes})
    assert post(**{"X-Clip-Sequence": "2"}).status_code == 409
    assert post().status_code == 200
    assert post().status_code == 200
    assert post(**{"X-Request-Id": str(uuid4())}).status_code == 409
    assert post(**{"X-Clip-Sequence": "2"}).status_code == 409
    assert client.post(VOICE + "/clips", content=wav(1599), headers=headers).status_code == 409
    assert client.get(VOICE + "/capabilities", headers=headers).json()["next_sequence"] == 2
    manager.router.handle.assert_called_once()
    audio, rate = manager.listener._transcriber.transcribe.call_args.args
    assert rate == 16000 and len(audio) == 1600 * 4
    assert client.get("/microphone/responses").json()["items"] == []
    assert client.get(POLL).status_code == 401
    item, = client.get(POLL + "&drain=false", headers=headers).json()["items"]
    assert item["transcript"] == "Maria, stand up."
    assert client.get(POLL, headers=headers).json()["items"] == [item]
    assert post().status_code == 200
    assert client.get(POLL, headers=headers).json()["items"] == []
    with factory.begin() as db:
        teacher, student = db.scalars(select(Turn).order_by(Turn.turn_id)).all()
        assert teacher.t_offset_s == pytest.approx(3.9)
        assert teacher.t_end_offset_s == pytest.approx(4)
        assert student.t_offset_s >= 5
        db.get(Session, 1).status = "paused"
    assert client.get(VOICE + "/capabilities", headers=headers).status_code == 409
    assert post().status_code == 409


@pytest.mark.parametrize("data,changes,status", [
    (b"garbage", {}, 422), (wav(rate=8000), {}, 422), (wav(channels=2), {}, 422),
    (wav(width=1), {}, 422), (wav(0), {}, 422), (wav()[:-1], {}, 422),
    (wav(192001), {}, 413), (bytes(500000), {}, 413),
    (wav(), {"Content-Type": "application/octet-stream"}, 415),
    (wav(), {"X-Clip-Sequence": "0"}, 422), (wav(), {"X-Request-Id": "bad"}, 422),
    (wav(), {"X-Capture-Started-At": "2026-01-01"}, 422),
])
def test_invalid_clip_does_not_consume_sequence(setup, data, changes, status):
    client, headers, _, manager, _ = setup
    response = client.post(VOICE + "/clips", headers={**headers, **changes}, content=data)
    assert response.status_code == status, response.text
    assert client.get(VOICE + "/capabilities", headers=headers).json()["next_sequence"] == 1
    manager.listener._transcriber.transcribe.assert_not_called()


def test_close_waits_for_late_transcription(setup):
    client, headers, _, manager, factory = setup
    entered, release = threading.Event(), threading.Event()
    def transcribe(*args):
        entered.set()
        assert release.wait(8)
        return "Maria, stand up."
    manager.listener._transcriber.transcribe.side_effect = transcribe
    with ThreadPoolExecutor(2) as workers:
        upload = workers.submit(client.post, VOICE + "/clips", headers=headers, content=wav())
        assert entered.wait(4)
        try:
            blocked = client.post(VOICE + "/clips", headers=headers, content=wav())
            assert blocked.status_code == 409 and blocked.json()["detail"]["code"] == "clip_in_flight"
            with factory.begin() as db:
                session = db.get(Session, 1)
                session.assessment_ended_at = datetime.now(timezone.utc)
                session.status = "ending"
            drained = workers.submit(manager.drain_assessment_evidence, "db:1", 0, db_factory=factory)
            with pytest.raises(TimeoutError):
                drained.result(timeout=0.15)
        finally:
            release.set()
        assert upload.result().status_code == 200
        assert drained.result(timeout=3)
    with factory() as db:
        teacher, = db.scalars(select(Turn)).all()
        assert teacher.t_offset_s == pytest.approx(3.9) and teacher.source == "assessment:whisper"


def test_transcription_failure_blocks_drain_until_exact_retry(setup):
    client, headers, _, manager, factory = setup
    manager.listener._transcriber.transcribe.side_effect = RuntimeError("private details")
    response = client.post(VOICE + "/clips", headers=headers, content=wav())
    assert response.status_code == 503 and "private details" not in response.text
    assert not manager.drain_assessment_evidence("db:1", 0, db_factory=factory)
    assert client.get(POLL, headers=headers).json()["items"] == []
    manager.router.handle.assert_not_called()
    manager.listener._transcriber.transcribe.side_effect = None
    assert client.post(VOICE + "/clips", headers=headers, content=wav()).status_code == 200
    assert manager.drain_assessment_evidence("db:1", 0, db_factory=factory)


def test_router_failure_retries_exact_clip_and_publishes_once(setup):
    client, headers, _, manager, factory = setup
    manager.router.handle.side_effect = [RuntimeError("temporary route failure"), CommandResult("maria-sandoval", [
        BehaviorResponse(persona_id="maria-sandoval", dialogue="Yes, Ma'am!", emotion="neutral",
                         action="TALK", speak=True, audio_url="https://audio.example.invalid/reply.mp3")
    ])]

    first = client.post(VOICE + "/clips", headers=headers, content=wav())
    assert first.status_code == 503
    with factory() as db:
        receipt = db.get(VoiceClipReceipt, (1, 1))
        assert receipt.status == "route_retry"
        assert receipt.transcript == "Maria, stand up."

    retry = client.post(VOICE + "/clips", headers=headers, content=wav())
    assert retry.status_code == 200
    assert manager.listener._transcriber.transcribe.call_count == 1
    assert manager.router.handle.call_count == 2

    item, = client.get(POLL, headers=headers).json()["items"]
    assert item["responses"][0]["dialogue"] == "Yes, Ma'am!"
    assert client.get(POLL, headers=headers).json()["items"] == []
    assert client.post(VOICE + "/clips", headers=headers, content=wav()).status_code == 200
    assert manager.router.handle.call_count == 2


def test_publish_failure_retries_without_rerunning_student_router(setup, monkeypatch):
    client, headers, _, manager, factory = setup
    original_publish = manager.publish_clip
    calls = 0

    def fail_once(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("temporary database publish failure")
        return original_publish(*args, **kwargs)

    monkeypatch.setattr(manager, "publish_clip", fail_once)
    assert client.post(VOICE + "/clips", headers=headers, content=wav()).status_code == 503
    with factory() as db:
        receipt = db.get(VoiceClipReceipt, (1, 1))
        assert receipt.status == "route_retry"
        assert receipt.processing_stage == "publishing"
        assert receipt.response_json

    assert client.post(VOICE + "/clips", headers=headers, content=wav()).status_code == 200
    manager.router.handle.assert_called_once()
    item, = client.get(POLL, headers=headers).json()["items"]
    assert item["responses"][0]["action"] == "STAND"
    assert client.get(POLL, headers=headers).json()["items"] == []


@pytest.mark.parametrize("stage", ["transcription", "routing"])
def test_stale_processing_receipt_recovers_from_saved_stage(setup, stage):
    client, headers, _, manager, factory = setup
    with factory.begin() as db:
        receipt = VoiceClipReceipt(
            session_id=1, sequence=1, request_id=headers["X-Request-Id"],
            fingerprint="placeholder", status="processing", processing_stage=stage,
            transcript="Maria, stand up." if stage == "routing" else None,
            updated_at=datetime.now(timezone.utc) - timedelta(minutes=10),
        )
        db.add(receipt)

    # The existing receipt is accepted only when request identity and audio match.
    from classsimvr.services.voice_clips import ClipHeaders, clip_fingerprint
    with factory.begin() as db:
        receipt = db.get(VoiceClipReceipt, (1, 1))
        receipt.fingerprint = clip_fingerprint(wav(), ClipHeaders.parse(headers))

    response = client.post(VOICE + "/clips", headers=headers, content=wav())
    assert response.status_code == 200
    assert manager.listener._transcriber.transcribe.call_count == (1 if stage == "transcription" else 0)
    assert manager.router.handle.call_count == 1
    assert client.get(POLL, headers=headers).json()["items"]


def test_legacy_failed_receipt_recovers_only_for_exact_clip(setup):
    client, headers, _, manager, factory = setup
    from classsimvr.services.voice_clips import ClipHeaders, clip_fingerprint
    with factory.begin() as db:
        receipt = VoiceClipReceipt(
            session_id=1, sequence=1, request_id=headers["X-Request-Id"], fingerprint="pending",
            status="failed", processing_stage="routing", transcript="Maria, stand up.",
            updated_at=datetime.now(timezone.utc),
        )
        db.add(receipt)
    with factory.begin() as db:
        receipt = db.get(VoiceClipReceipt, (1, 1))
        receipt.fingerprint = clip_fingerprint(wav(), ClipHeaders.parse(headers))

    conflict = client.post(VOICE + "/clips", headers={**headers, "X-Request-Id": str(uuid4())}, content=wav())
    assert conflict.status_code == 409
    recovered = client.post(VOICE + "/clips", headers=headers, content=wav())
    assert recovered.status_code == 200
    manager.listener._transcriber.transcribe.assert_not_called()
    manager.router.handle.assert_called_once()


def test_unresolved_routing_receipt_blocks_assessment_drain(setup):
    client, headers, _, manager, factory = setup
    manager.router.handle.side_effect = RuntimeError("temporary route failure")
    assert client.post(VOICE + "/clips", headers=headers, content=wav()).status_code == 503
    assert not manager.drain_assessment_evidence("db:1", 0, db_factory=factory)


def test_chunked_oversize_and_capture_duration_mismatch(setup):
    client, headers, _, manager, _ = setup
    response = client.post(VOICE + "/clips", headers=headers,
                           content=iter((bytes(250_000), bytes(250_000))))
    assert response.status_code == 413
    assert client.post(VOICE + "/clips", headers=headers, content=wav(32_000)).status_code == 422
    manager.listener._transcriber.transcribe.assert_not_called()


def test_practice_routes_real_taglish_command_without_assessment_evidence(setup):
    client, headers, _, manager, factory = setup
    from classsimvr.services.microphone_commands import MicrophoneCommandRouter

    manager.router.handle = MicrophoneCommandRouter.handle.__get__(manager.router)
    manager.listener._transcriber.transcribe.return_value = "Maria, pakitayo."
    tts_event_loop_state = []
    def synthesize(*args, **kwargs):
        try:
            import asyncio
            asyncio.get_running_loop()
        except RuntimeError:
            tts_event_loop_state.append(False)
        else:
            tts_event_loop_state.append(True)
        return "https://audio.example.invalid/test.mp3"
    manager.router.tts.synthesize = synthesize
    with factory.begin() as db:
        db.get(Session, 1).session_mode = "practice"
    assert client.post(VOICE + "/clips", headers=headers, content=wav()).status_code == 200
    item, = client.get(POLL, headers=headers).json()["items"]
    assert item["responses"][0]["action"] == "STAND"
    assert tts_event_loop_state == [False]
    with factory() as db:
        assert db.scalar(select(Turn)) is None

