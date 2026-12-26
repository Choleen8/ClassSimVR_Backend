import json
from types import SimpleNamespace

import pytest

from classsimvr.services.behavior import LESSON_NOTES_INSTRUCTIONS, BehaviorService
from classsimvr.services.microphone_commands import MicrophoneCommandRouter
from classsimvr.services.session_contracts import ClassroomContext
from classsimvr.services.student_registry import StudentRegistry
from classsimvr.services.token_budget import TokenBudget

LESSON = "Demand is the quantity that buyers want at a given price."
QUESTION = "Ethan, what is demand?"
CONTEXT = ClassroomContext("Grade 11", "Applied Economics", "practice", "senior_high", "ABM")


class FakeModels:
    def __init__(self):
        self.calls = []

    def generate_content(self, **kwargs):
        payload = json.loads(kwargs["contents"])
        self.calls.append((payload, kwargs["config"]["system_instruction"]))
        return SimpleNamespace(usage=None, text=json.dumps({
            "persona_id": payload["persona_id"], "dialogue": "An answer, Ma'am.", "emotion": "calm",
            "action": "NONE", "speak": True, "subject_relation": "RELATED",
        }))


@pytest.fixture
def classroom(monkeypatch):
    def build(enabled=None):
        if enabled is None:
            monkeypatch.delenv("LESSON_MEMORY_ENABLED", raising=False)
        else:
            monkeypatch.setenv("LESSON_MEMORY_ENABLED", enabled)
        models = FakeModels()
        tts = SimpleNamespace(synthesize=lambda *args, **kwargs: "http://localhost/audio/a.mp3")
        behavior = BehaviorService(
            client=SimpleNamespace(models=models), budget=TokenBudget(reserve_prompt_overhead=True)
        )
        router = MicrophoneCommandRouter(behavior=behavior, tts=tts)

        def say(text, session_id="db:1"):
            return router.handle(text, session_id=session_id, classroom_context=CONTEXT)

        return router, models, say
    return build


def test_lecture_is_silent_and_reaches_the_student_who_is_asked(classroom):
    router, models, say = classroom("true")

    lecture = say(LESSON)
    assert (lecture.target, lecture.responses, models.calls) == ("none", [], [])

    assert say(QUESTION).target == "ethan-luna"
    payload, instruction = models.calls[-1]
    assert payload["lesson_notes"] == LESSON
    assert payload["trainee_input"] == QUESTION
    assert instruction.endswith(LESSON_NOTES_INSTRUCTIONS)


@pytest.mark.parametrize("setting", [None, "false", "", "0"])
def test_setting_off_keeps_the_existing_prompt(classroom, setting):
    router, models, say = classroom(setting)
    say(LESSON)
    say(QUESTION)
    payload, instruction = models.calls[-1]
    assert router.registry.get_lesson_notes("db:1") == ""
    assert "lesson_notes" not in payload
    assert "lesson_notes" not in instruction


def test_only_the_lesson_differs_between_on_and_off(classroom):
    prompts = []
    for setting in ("false", "true"):
        _, models, say = classroom(setting)
        for number in range(60):
            say(f"Point number {number} says buyers want more mangoes when the price goes down.")
        say(QUESTION)
        prompts.append(models.calls[-1][0])
    off, on = prompts
    notes = on.pop("lesson_notes")
    assert on == off
    assert len(notes) <= StudentRegistry.LESSON_NOTES_MAX_CHARS
    assert "Point number 59 " in notes and "Point number 0 " not in notes


def test_commands_questions_to_one_student_and_fillers_are_not_lesson_notes(classroom):
    router, _, say = classroom("true")
    for text in ("Huh?", "Thank you.", "Stand up.", QUESTION, "Maria, stand up."):
        say(text)
    assert router.registry.get_lesson_notes("db:1") == ""


def test_incidental_student_name_in_the_lecture_is_kept(classroom):
    router, _, say = classroom("true")
    text = "For example, Juan bought three mangoes at the market."
    assert say(text).responses == []
    assert router.registry.get_lesson_notes("db:1") == text


def test_lessons_are_separate_per_session_and_cleared_on_reset(classroom):
    router, models, say = classroom("true")
    say(LESSON)
    say(QUESTION, session_id="db:2")
    assert "lesson_notes" not in models.calls[-1][0]

    router.registry.reset_session("db:1", "ethan-luna")
    assert router.registry.get_lesson_notes("db:1") == LESSON
    router.registry.reset_session("db:1")
    assert router.registry.get_lesson_notes("db:1") == ""


def test_oversized_text_is_cut_from_the_oldest_side():
    registry = StudentRegistry()
    registry.record_lesson_note("s", "oldest " + "word " * 1000 + "newest")
    notes = registry.get_lesson_notes("s")
    assert len(notes) <= registry.LESSON_NOTES_MAX_CHARS
    assert notes.startswith("word ") and notes.endswith(" newest")
