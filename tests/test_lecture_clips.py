from unittest.mock import Mock
from uuid import uuid4

import pytest
from test_lesson_memory import classroom  # noqa: F401
from test_voice_clips import POLL, VOICE, setup, wav  # noqa: F401

from classsimvr.models import Session
from classsimvr.services.microphone_commands import MicrophoneCommandRouter

LESSON = "Demand is the quantity that buyers want at a given price."


@pytest.fixture
def lecture(setup, monkeypatch):
    """Upload clips through the real endpoint with a real router; only STT, AI and TTS are fake."""
    client, headers, _, manager, factory = setup
    with factory.begin() as db:
        db.get(Session, 1).session_mode = "practice"

    def build(enabled="true"):
        monkeypatch.setenv("LESSON_MEMORY_ENABLED", enabled)
        behavior, tts = Mock(), Mock()
        manager.router = MicrophoneCommandRouter(behavior=behavior, tts=tts)
        manager.router.handle = Mock(wraps=manager.router.handle)
        speech = manager.listener._transcriber.transcribe
        sequence = 0

        def send(heard, mode="lecture", **overrides):
            nonlocal sequence
            sequence += 1
            speech.side_effect = heard if isinstance(heard, Exception) else None
            speech.return_value = heard
            clip = {**headers, "X-Request-Id": str(uuid4()), "X-Clip-Sequence": str(sequence), **overrides}
            if mode:
                clip["X-Clip-Mode"] = mode
            send.last = clip
            return client.post(f"{VOICE}/clips", content=wav(), headers=clip)

        def poll():
            return client.get(POLL, headers={"Authorization": headers["Authorization"]}).json()["items"]

        return send, poll, manager.router, behavior, tts, client
    return build


@pytest.mark.parametrize("heard", [
    LESSON, "Maria, stand up.", "Everyone, please sit down.", "Who can answer?", "Ethan, what is demand?",
])
def test_lecture_is_saved_and_no_student_reacts(lecture, heard):
    send, poll, router, behavior, tts, _ = lecture()
    assert send(heard).json() == {"status": "processed", "sequence": 1, "lesson_saved": True}
    assert router.registry.get_lesson_notes("db:1") == heard
    assert router.registry.get_classroom_question("db:1") == ""
    router.handle.assert_not_called()
    assert behavior.mock_calls == [] and tts.mock_calls == []
    assert [item["responses"] for item in poll()] == [[]]


@pytest.mark.parametrize("mode", [None, "asking"])
def test_asking_mode_and_older_clients_still_reach_students(lecture, mode):
    send, _, router, *_ = lecture()
    router.handle = Mock(return_value=Mock(target="none", responses=[]))
    assert send("Maria, stand up.", mode).json() == {"status": "processed", "sequence": 1}
    router.handle.assert_called_once()


def test_unsaved_lecture_is_reported_and_the_next_clip_is_accepted(lecture):
    send, _, router, *_ = lecture()
    for heard in (RuntimeError("model failed"), "", "Huh?"):
        response = send(heard)
        assert (response.status_code, response.json()["lesson_saved"]) == (200, False)
    assert send(LESSON).json()["lesson_saved"] is True
    assert router.registry.get_lesson_notes("db:1") == LESSON


def test_transcription_errors_in_asking_mode_are_still_retried(lecture):
    send, *_ = lecture()
    assert send(RuntimeError("model failed"), None).status_code == 503


def test_lecture_is_not_reported_saved_when_lesson_memory_is_off(lecture):
    send, _, router, *_ = lecture("false")
    assert send(LESSON).json()["lesson_saved"] is False
    router.handle.assert_not_called()


def test_repeated_upload_does_not_duplicate_the_lesson(lecture):
    send, _, router, *_, client = lecture()
    send(LESSON)
    again = client.post(f"{VOICE}/clips", content=wav(), headers=send.last)
    assert again.json()["lesson_saved"] is True
    assert router.registry.get_lesson_notes("db:1") == LESSON


@pytest.mark.parametrize("question", [
    "Maria, did you understand the lesson?", "Did you understand the lesson, Maria?",
    "Maria, have you understood our lesson?", "Maria, naintindihan mo ba ang lesson?",
    "Naiintindihan mo ba, Maria?", "Maria, nakuha mo ba ang lesson?",
])
def test_named_student_can_be_asked_if_the_lesson_was_understood(classroom, question):
    router, models, say = classroom("true")
    router.record_lecture("db:1", LESSON)
    result = say(question)
    assert result.target == "maria-sandoval"
    assert models.calls[-1][0]["lesson_notes"] == LESSON
    assert result.responses[-1].dialogue == "An answer, Ma'am."


def test_understanding_check_does_not_start_a_reply_per_student(classroom):
    _, models, say = classroom("true")
    say("Everyone, did you understand the lesson?")
    say("Photosynthesis helps us understand plants.")
    assert models.calls == []
