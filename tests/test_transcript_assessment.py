import asyncio
import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from classsimvr.app import app
from classsimvr.database import get_session
from classsimvr.models import AssessmentJob, AuthAccount, Base, Report, Session, Trainee, Turn
from classsimvr.routes import assessment as routes
from classsimvr.routes.microphone import ListeningCoordinator, MicrophoneStartBody, get_microphone_manager
from classsimvr.services import transcript_assessment as assessment
from classsimvr.services.auth import create_access_token
from classsimvr.services.session_contracts import ClassroomContext


@pytest.fixture
def database(monkeypatch):
    monkeypatch.setenv("AUTH_JWT_SECRET", "assessment-test-bearer-key-only-for-isolated-tests")
    monkeypatch.delenv("ASSESSMENT_APPROVED_SCORE_ANCHORS", raising=False)
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    db_factory = sessionmaker(bind=engine)
    with db_factory() as db:
        headers = []
        for number in (1, 2):
            email = f"fixture{number}@example.invalid"
            trainee = Trainee(full_name=f"Teacher {number}", email=email)
            db.add(trainee)
            db.flush()
            account = AuthAccount(trainee_id=trainee.trainee_id, username=f"fixture{number}",
                                  email=email, password_hash="unused", is_active=True)
            db.add(account)
            db.flush()
            token, _ = create_access_token(account)
            headers.append({"Authorization": f"Bearer {token}"})
        db.add_all([
            Session(trainee_id=1, session_mode="assessment", status="running", grade="Grade 4", subject="Mathematics"),
            Session(trainee_id=2, session_mode="assessment", status="running", grade="Grade 4", subject="Science"),
            Session(trainee_id=1, session_mode="practice", status="running"),
        ])
        db.commit()
    return db_factory, headers


@pytest.mark.parametrize("teaching_seconds", [60, 3000])
def test_owned_timed_microphone_to_report(database, monkeypatch, teaching_seconds):
    db_factory, headers = database
    now = [datetime(2026, 1, 1, tzinfo=timezone.utc)]
    monkeypatch.setattr(routes, "utc_now", lambda: now[0])
    monkeypatch.setattr(assessment, "utc_now", lambda: now[0])
    monkeypatch.setattr(assessment, "SessionLocal", db_factory)
    # The background assessment route passes its own session factory into the
    # microphone drain; keep that boundary on the isolated test database too.
    monkeypatch.setattr(routes, "SessionLocal", db_factory)
    coordinator = ListeningCoordinator()
    coordinator.listener = Mock()
    coordinator.listener.start.return_value = {"state": "listening"}
    coordinator.listener.current_command_timing.return_value = (None, {})
    coordinator.listener.has_pending_assessment_audio.return_value = False
    coordinator.router = Mock(wraps=coordinator.router)
    coordinator.router.handle = Mock(return_value=SimpleNamespace(
        target="maria-sandoval", responses=[SimpleNamespace(
            persona_id="maria-sandoval", dialogue="The parts are equal.", emotion="curious",
            action="NONE", speak=True, audio_url="/audio/maria.mp3",
        ).__dict__],
    ))
    # Use the exact production queue object contract.
    from classsimvr.services.contracts import BehaviorResponse
    coordinator.router.handle.return_value.responses = [
        BehaviorResponse.model_validate(reply) for reply in coordinator.router.handle.return_value.responses
    ]
    calls = []

    def evaluate(context, events, anchors):
        calls.append((context, events))
        if len(calls) == 1:
            raise TimeoutError("Mock provider unavailable")
        event_id = events[0]["event_id"]
        return assessment.Feedback.model_validate({
            "findings": [{"code": "1.5.1", "interpretation": "The teacher asks for a fraction explanation.",
                          "event_ids": [event_id], "score": 4}],
            "recommendations": [{
                "opportunity": "Ask students to justify equal parts.",
                "rationale": "Reasoning helps show whether they understand fractions.",
                "strategy": "Compare two drawings and ask which one shows equal halves.",
                "event_ids": [event_id],
            }],
        }), "mock-openai"

    def worker(*args):
        return assessment.run_job(*args, db_factory=db_factory, evaluator=evaluate)

    def database_override():
        with db_factory() as db:
            yield db

    monkeypatch.setattr(routes, "run_job", worker)
    app.dependency_overrides[get_session] = database_override
    app.dependency_overrides[get_microphone_manager] = lambda: coordinator
    # The job drains the production singleton in-process.
    monkeypatch.setattr("classsimvr.routes.microphone.get_microphone_manager", lambda: coordinator)

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
            path = "/api/v1/sessions/1/assessment"
            setup = {"starting_seconds": 10, "assessment_seconds": teaching_seconds, "notice_version": assessment.NOTICE}
            assert (await http.post(path + "/window", json=setup)).status_code == 401
            assert (await http.post(path + "/window", headers=headers[1], json=setup)).status_code == 404
            assert (await http.post("/api/v1/sessions/3/assessment/window", headers=headers[0], json=setup)).status_code == 409
            opened = await http.post(path + "/window", headers=headers[0], json=setup)
            assert opened.json()["seconds_until_start"] == 10
            assert opened.json()["assessment_seconds"] == teaching_seconds
            assert (await http.post(path, headers=headers[0])).status_code == 409
            coordinator.start(MicrophoneStartBody(session_id="db:1"),
                              classroom_context=ClassroomContext.from_selection("Grade 4", "Mathematics", "assessment"))

            def speech(text):
                stamp = assessment.time.perf_counter()
                coordinator.listener.current_speech_bounds.return_value = (stamp - 0.4, stamp - 0.1)
                coordinator._on_transcription(text)

            speech("Before countdown finishes")
            now[0] += timedelta(seconds=15)
            speech("Maria, why do fractions need equal parts?")
            now[0] += timedelta(seconds=teaching_seconds - 6)
            assert (await http.post(path, headers=headers[0])).status_code == 409
            speech("Maria, explain the final example.")
            now[0] += timedelta(seconds=2)
            speech("After assessment")
            with db_factory() as db:
                events = list(db.scalars(select(Turn).order_by(Turn.turn_id)))
                assert [e.source for e in events] == [assessment.TEACHER_SOURCE, assessment.STUDENT_SOURCE] * 2
                assert events[1].student_actor_tag == "maria-sandoval"
                assert all(e.session_id == 1 and 4 <= e.t_offset_s < 6 for e in events[:2])
                assert all(teaching_seconds - 2 < e.t_offset_s < teaching_seconds for e in events[2:])
                assert events[0].t_end_offset_s < events[1].t_offset_s
            queued = await http.post(path, headers=headers[0])
            assert queued.status_code == 202, queued.text
            job_id = queued.json()["job_id"]
            assert (await http.get(f"/api/v1/assessment/jobs/{job_id}", headers=headers[1])).status_code == 404
            status = await http.get(f"/api/v1/assessment/jobs/{job_id}", headers=headers[0])
            assert status.json()["status"] == "failed"
            assert (await http.get("/api/v1/sessions/1/report", headers=headers[0])).status_code == 404
            assert (await http.post(path, headers=headers[0])).json()["job_id"] == job_id
            status = await http.get(f"/api/v1/assessment/jobs/{job_id}", headers=headers[0])
            assert status.json()["status"] == "completed"
            assert (await http.post(path, headers=headers[0])).json()["job_id"] == job_id
            assert (await http.get("/api/v1/sessions/1/report", headers=headers[1])).status_code == 404
            report = (await http.get("/api/v1/sessions/1/report", headers=headers[0])).json()
            feedback = report["transcript_feedback"]
            assert feedback["overall_score"] == 100 and feedback["duration_seconds"] == teaching_seconds
            assert feedback["observed_indicator_count"] == 1
            assert feedback["indicator_count"] == 10
            assert feedback["coverage_label"] == "Very Limited Evidence"
            assert feedback["scoring_policy"] == "classsimvr-provisional-v1"
            assert set(feedback["qualitative"]) == set()
            assert len(report["indicators"]) == 10
            rated = next(i for i in report["indicators"] if i["bti_code"] == "1.5.1")
            assert rated["observed"] and rated["score"] == 4
            assert rated["evidence"][0]["event_id"] == feedback["indicator_evidence_refs"]["1.5.1"][0]
            assert all(not i["observed"] and i["score"] is None for i in report["indicators"] if i is not rated)
            assert all(i["not_observed_reason"] for i in report["indicators"] if not i["observed"])
            history = await http.get("/api/v1/assessment/reports?limit=20&offset=0", headers=headers[0])
            assert history.status_code == 200
            summary = history.json()["items"][0]
            assert summary["overall_score"] == 100
            assert summary["observed_indicator_count"] == 1
            assert summary["indicator_count"] == 10
            assert summary["coverage_label"] == "Very Limited Evidence"
            assert "2.6.1" in feedback["titles"]
            assert feedback["recommendations"][0]["evidence"][0]["text"] == "Maria, why do fractions need equal parts?"
            assert (await http.delete(path + "/window", headers=headers[1])).status_code == 404
            assert (await http.delete(path + "/window", headers=headers[0])).status_code == 204
            assert (await http.get("/api/v1/sessions/1/report", headers=headers[0])).status_code == 409
        assert len(calls) == 2
        assert calls[0][0] == {
            "grade": "Grade 4", "education_level": "Elementary", "subject": "Mathematics",
            "strand": None, "session_mode": "assessment", "mode": "assessment",
        }
        with db_factory() as db:
            assert len(list(db.scalars(select(Report)))) == 1
            assert len(list(db.scalars(select(AssessmentJob)))) == 1

    try:
        asyncio.run(exercise())
    finally:
        app.dependency_overrides.clear()


def test_long_evidence_window_preserves_order_and_rejects_partial_grading(database):
    factory, _ = database
    with factory() as db:
        for second in range(0, 3000, 10):
            db.add(Turn(session_id=1, source=assessment.TEACHER_SOURCE, teacher_text="Explain your reasoning.",
                        t_offset_s=second, t_end_offset_s=second + 1))
        db.flush()
        events = assessment._window_events(db, 1, 3000)
        assert [e["t_start_s"] for e in events] == list(range(0, 3000, 10))
        for event in events:
            db.get(Turn, event["event_id"]).teacher_text = "Teaching example. " * 100
        db.flush()
        with pytest.raises(ValueError, match="exceeds the evaluator input limit"):
            assessment._window_events(db, 1, 3000)


def test_invalid_citations_and_supported_scores():
    events = [{"event_id": 1, "kind": "teacher_transcript", "text": "Explain why.",
               "t_start_s": 1, "t_end_s": 2}]
    finding = assessment.Finding(code="1.5.1", interpretation="Prompts for reasoning.", event_ids=[99], score=3)
    feedback = assessment.Feedback(findings=[finding], recommendations=[])
    with pytest.raises(ValueError, match="known teacher evidence"):
        assessment.build_report(feedback, events, {})
    finding.event_ids = [1]
    indicators, details = assessment.build_report(feedback, events, {"1.5.1": ["a", "b", "c", "d"]})
    assert next(item for item in indicators if item["bti_code"] == "1.5.1")["score"] == 3
    assert details["findings"]["1.5.1"]["evidence"][0]["text"] == "Explain why."
    finding.code = "unapproved"
    with pytest.raises(ValueError, match="Unknown"):
        assessment.build_report(feedback, events, {})


def test_nonverbal_behavior_is_not_inferred_and_rating_scope_is_saved():
    events = [{"event_id": 7, "kind": "teacher_transcript", "text": "Listen carefully to this explanation.",
               "t_start_s": 1, "t_end_s": 2}]
    feedback = assessment.Feedback(findings=[assessment.Finding(
        code="1.7.1", interpretation="The teacher uses a clear spoken signpost.", event_ids=[7], score=3,
    )], recommendations=[])

    indicators, details = assessment.build_report(feedback, events, assessment.approved_anchors())

    indicator = next(item for item in indicators if item["bti_code"] == "1.7.1")
    assert indicator["observed"] is True
    assert details["indicator_evidence_refs"]["1.7.1"] == [7]
    assert "verbal transcript evidence only" in details["indicator_rating_limitations"]["1.7.1"]
    assert "2.6.1" in details["titles"]


def test_no_speech_stores_not_observed_without_a_provider_call(database):
    db_factory, _ = database
    now = datetime.now(timezone.utc)
    with db_factory() as db:
        session = db.get(Session, 1)
        assessment.arm_window(session, 10, 60, assessment.NOTICE, now - timedelta(seconds=80))
        job = AssessmentJob(session_id=1, status="running", provider=assessment.PROVIDER, started_at=now)
        db.add(job)
        db.commit()
        job_id = job.job_id
    model = Mock(side_effect=AssertionError("No teaching evidence should reach the provider"))
    assessment.run_job(job_id, 1, now, lambda: True, db_factory=db_factory, evaluator=model)
    model.assert_not_called()
    with db_factory() as db:
        report = db.get(Report, 1)
        assert len(report.indicator_scores) == 10
        assert all(not score.observed for score in report.indicator_scores)
        assert report.transcript_feedback["overall_score"] is None
        assert report.transcript_feedback["coverage_label"] == "Insufficient Evidence"
        assert len(report.transcript_feedback["not_observed_reasons"]) == 10
        assert report.transcript_feedback["first_teacher_moment"] is None


def test_failed_worker_persists_safe_stage_diagnostic(database, caplog):
    db_factory, _ = database
    now = datetime.now(timezone.utc)
    with db_factory() as db:
        session = db.get(Session, 1)
        assessment.arm_window(session, 0, 60, assessment.NOTICE, now - timedelta(seconds=60))
        db.add(Turn(session_id=1, source=assessment.TEACHER_SOURCE,
                    teacher_text="Explain the example.", t_offset_s=1, t_end_offset_s=2))
        job = AssessmentJob(session_id=1, status="running", provider=assessment.PROVIDER, started_at=now)
        db.add(job)
        db.commit()
        job_id = job.job_id

    def fail_provider(*_args):
        raise RuntimeError("provider request failed; api_key=sk-test-secret-value")

    caplog.set_level(logging.WARNING, logger="classsimvr.services.transcript_assessment")
    assessment.run_job(job_id, 1, now, lambda: True, db_factory=db_factory, evaluator=fail_provider)

    diagnostic = " ".join(record.getMessage() for record in caplog.records)
    assert "stage=provider_evaluation" in diagnostic
    assert "error_type=RuntimeError" in diagnostic
    assert "sk-test-secret-value" not in diagnostic
    with db_factory() as db:
        failed_job = db.get(AssessmentJob, job_id)
        assert failed_job.status == "failed"
        assert failed_job.error == "provider_evaluation:runtimeerror"
        assert db.get(Report, 1) is None


def test_safe_validation_failure_reason_is_specific_but_never_raw():
    assert assessment._safe_failure_reason(ValueError(
        "Assessment feedback must cite known teacher evidence from transcript events only."
    )) == "invalid_teacher_evidence_reference"
    assert assessment._safe_failure_reason(ValueError("secret-bearing provider output")) == "assessment_validation_error"


@pytest.fixture
def menu_integration(database, monkeypatch):
    factory, headers = database
    now = [datetime(2026, 1, 1, tzinfo=timezone.utc)]
    scheduled = []
    manager = Mock()

    def database_override():
        with factory() as db:
            yield db

    monkeypatch.setitem(app.dependency_overrides, get_session, database_override)
    monkeypatch.setattr("classsimvr.routes.microphone.get_microphone_manager", lambda: manager)
    monkeypatch.setattr(routes, "utc_now", lambda: now[0])
    monkeypatch.setattr(routes, "run_job", lambda *args: scheduled.append(args))
    return factory, headers, now, scheduled, manager


def test_early_finish_drains_pre_cutoff_speech_and_reuses_the_same_report(menu_integration):
    factory, headers, now, scheduled, manager = menu_integration
    start_request = {"starting_seconds": 10, "assessment_seconds": 120, "notice_version": assessment.NOTICE}
    path = "/api/v1/sessions/1"
    evaluation = Mock(return_value=(assessment.Feedback(findings=[], recommendations=[]), "mock-model"))

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
            assert (await http.post(path + "/assessment/window", headers=headers[0], json=start_request)).status_code == 200
            now[0] += timedelta(seconds=24)
            cutoff = now[0]
            early = path + "/assessment?finish_early=true"
            assert (await http.post(early, headers=headers[1])).status_code == 404
            assert (await http.post(path + "/assessment", headers=headers[0])).status_code == 409
            assert (await http.post("/api/v1/sessions/3/assessment?finish_early=true", headers=headers[0])).status_code == 409
            queued = await http.post(early, headers=headers[0])
            assert queued.status_code == 202, queued.text
            job_id = queued.json()["job_id"]
            now[0] += timedelta(seconds=2)
            assert (await http.post(early, headers=headers[0])).json()["job_id"] == job_id
            assert (await http.post(path + "/assessment", headers=headers[0])).json()["job_id"] == job_id
            assert len(scheduled) == 1

            def drain(session_id, _cutoff_clock, *, db_factory=None):
                assert session_id == "db:1"
                with factory() as db:
                    session = db.get(Session, 1)
                    assert session.status == "ending"
                    assert assessment.utc(session.assessment_ended_at) == cutoff
                    assessment.record_events(db, 1, cutoff - timedelta(seconds=3), cutoff - timedelta(seconds=1),
                                             transcript="Can you show why those fractions are equivalent?")
                    assessment.record_events(db, 1, cutoff - timedelta(seconds=1), cutoff + timedelta(seconds=1),
                                             transcript="Speech crossing the cutoff")
                    assessment.record_events(db, 1, cutoff, now[0], transcript="Speech after the cutoff")
                return True

            manager.drain_assessment_evidence.side_effect = drain
            assessment.run_job(*scheduled.pop(), db_factory=factory, evaluator=evaluation)
            assert (await http.post(early, headers=headers[0])).json()["job_id"] == job_id
            assert len(scheduled) == 0
            report = await http.get(path + "/report", headers=headers[0])
            assert report.status_code == 200, report.text
            assert report.json()["transcript_feedback"]["duration_seconds"] == 14
            events = evaluation.call_args.args[1]
            assert [event["text"] for event in events] == ["Can you show why those fractions are equivalent?"]
            assert events[0]["t_end_s"] == 13
            outcome = await http.post(path + "/abandon", headers=headers[0])
            assert outcome.json()["status"] == "completed"
            assert (await http.get(path + "/report", headers=headers[0])).status_code == 200
            assert len(list((await http.get("/api/v1/trainees/1/history", headers=headers[0])).json())) == 2

    asyncio.run(exercise())
    evaluation.assert_called_once()
    manager.cancel_abandoned_capture.assert_not_called()


@pytest.mark.parametrize("abandon_during_evaluation", [False, True])
def test_assessment_abandon_fences_existing_workers(menu_integration, abandon_during_evaluation):
    factory, headers, now, scheduled, manager = menu_integration
    manager.drain_assessment_evidence.return_value = True
    path = "/api/v1/sessions/1"
    cancel_capture = manager.cancel_abandoned_capture
    with factory() as db:
        assessment.arm_window(db.get(Session, 1), 10, 120, assessment.NOTICE, now[0])
        db.commit()
        now[0] += timedelta(seconds=20)
        assessment.record_events(db, 1, now[0] - timedelta(seconds=3), now[0] - timedelta(seconds=1),
                                 transcript="What makes the groups equal?")

    async def abandon(http):
        assert (await http.post(path + "/abandon")).status_code == 401
        assert (await http.post(path + "/abandon", headers=headers[1])).status_code == 404
        response = await http.post(path + "/abandon", headers=headers[0])
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "abandoned"

    async def enter():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
            queued = await http.post(path + "/assessment?finish_early=true", headers=headers[0])
            assert queued.status_code == 202, queued.text
            if not abandon_during_evaluation:
                await abandon(http)
            return queued.json()["job_id"]

    job_id = asyncio.run(enter())

    def evaluate(*_):
        assert abandon_during_evaluation, "Cancelled jobs must not call the evaluator"
        async def race():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
                await abandon(http)
        asyncio.run(race())
        return assessment.Feedback(findings=[], recommendations=[]), "mock-model"

    model = Mock(side_effect=evaluate)
    assessment.run_job(*scheduled.pop(), db_factory=factory, evaluator=model)
    assert model.call_count == int(abandon_during_evaluation)

    async def verify():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
            await abandon(http)
            assert (await http.post(path + "/assessment?finish_early=true", headers=headers[0])).status_code == 409
            assert (await http.get(path + "/report", headers=headers[0])).status_code == 409
            job = await http.get(f"/api/v1/assessment/jobs/{job_id}", headers=headers[0])
            assert job.json()["status"] == "cancelled"
            history = await http.get("/api/v1/trainees/1/history", headers=headers[0])
            assert all(item["session_id"] != 1 for item in history.json())

    asyncio.run(verify())
    assert cancel_capture.call_count == 2
    with factory() as db:
        assert db.get(Report, 1) is None
        assert len(list(db.scalars(select(Turn).where(Turn.session_id == 1)))) == 1


def test_practice_quit_retries_capture_cleanup_without_starting_a_job(menu_integration):
    factory, headers, _, scheduled, manager = menu_integration
    manager.cancel_abandoned_capture.side_effect = [RuntimeError("mock cleanup failure"), None]
    path = "/api/v1/sessions/3"

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
            assert (await http.post(path + "/abandon", headers=headers[0])).status_code == 503
            assert (await http.post(path + "/abandon", headers=headers[0])).json()["status"] == "abandoned"
            assert (await http.post(path + "/start", headers=headers[0])).status_code == 409
            history = await http.get("/api/v1/trainees/1/history", headers=headers[0])
            assert all(item["session_id"] != 3 for item in history.json())

    asyncio.run(exercise())
    assert not scheduled
    with factory() as db:
        assert db.get(Report, 3) is None
        assert db.scalar(select(AssessmentJob).where(AssessmentJob.session_id == 3)) is None


def test_early_finish_before_teaching_records_insufficient_evidence(menu_integration):
    factory, headers, _, scheduled, manager = menu_integration
    manager.drain_assessment_evidence.return_value = True
    path = "/api/v1/sessions/1/assessment"

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
            window = {"starting_seconds": 10, "assessment_seconds": 120, "notice_version": assessment.NOTICE}
            assert (await http.post(path + "/window", headers=headers[0], json=window)).status_code == 200
            queued = await http.post(path + "?finish_early=true", headers=headers[0])
            assert queued.status_code == 202, queued.text
            model = Mock(side_effect=AssertionError("Do not call the model without evidence"))
            assessment.run_job(*scheduled.pop(), db_factory=factory, evaluator=model)
            model.assert_not_called()
            repeat = await http.post(path + "?finish_early=true", headers=headers[0])
            assert repeat.json()["job_id"] == queued.json()["job_id"]
            assert not scheduled
            report = await http.get("/api/v1/sessions/1/report", headers=headers[0])
            assert report.json()["transcript_feedback"]["duration_seconds"] == 0
            assert all(not indicator["observed"] for indicator in report.json()["indicators"])

    asyncio.run(exercise())
