from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session as DbSession
from sqlalchemy.pool import StaticPool

from classsimvr.app import app
from classsimvr.database import get_session
from classsimvr.models import AuthAccount, Base, Report, Session, Trainee
from classsimvr.services.auth import create_access_token


@pytest.fixture
def history_api(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "assessment-history-test-secret-32chars-minimum")
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)

    def database():
        with DbSession(engine) as db:
            yield db

    app.dependency_overrides[get_session] = database
    with DbSession(engine) as db:
        owner = Trainee(full_name="Teacher One", email="teacher@example.com")
        other = Trainee(full_name="Teacher Two", email="other@example.com")
        db.add_all([owner, other])
        db.flush()
        owner_account = AuthAccount(trainee_id=owner.trainee_id, username="teacher1", email=owner.email,
                                    password_hash="test-hash", is_active=True)
        other_account = AuthAccount(trainee_id=other.trainee_id, username="teacher2", email=other.email,
                                    password_hash="test-hash", is_active=True)
        db.add_all([owner_account, other_account])
        db.flush()
        owner_token = create_access_token(owner_account)[0]
        other_token = create_access_token(other_account)[0]
        now = datetime.now(timezone.utc)

        def add_record(*, trainee_id, mode="assessment", status="completed", offset=0, score=84):
            ended = now - timedelta(days=offset)
            session = Session(
                trainee_id=trainee_id,
                grade="Grade 4",
                subject="Mathematics",
                session_mode=mode,
                status=status,
                assessment_status="gradable",
                assessment_started_at=ended - timedelta(seconds=120),
                assessment_ended_at=ended,
                completed_at=ended if status == "completed" else None,
            )
            db.add(session)
            db.flush()
            report = Report(
                session_id=session.session_id,
                summary="Clear explanations supported by examples.",
                next_focus="Check for understanding more often.",
                transcript_feedback={
                    "mode": "assessment",
                    "grade": "Grade 4",
                    "subject": "Mathematics",
                    "duration_seconds": 120,
                    "overall_score": score,
                    "titles": {},
                    "findings": {},
                    "qualitative": {},
                    "recommendations": [],
                },
                created_at=ended,
            )
            db.add(report)
            return session

        newest = add_record(trainee_id=owner.trainee_id, offset=0)
        older = add_record(trainee_id=owner.trainee_id, offset=3, score=None)
        other_record = add_record(trainee_id=other.trainee_id, offset=1)
        add_record(trainee_id=owner.trainee_id, mode="practice", offset=2)
        add_record(trainee_id=owner.trainee_id, status="abandoned", offset=4)
        db.commit()
        newest_id, older_id, other_id = newest.session_id, older.session_id, other_record.session_id

    yield TestClient(app), engine, owner_token, other_token, newest_id, older_id, other_id
    app.dependency_overrides.clear()


def test_authenticated_history_lists_only_owned_completed_assessment_reports(history_api):
    http, _, owner_token, _, newest_id, older_id, _ = history_api

    response = http.get("/api/v1/assessment/reports", headers={"Authorization": f"Bearer {owner_token}"})

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 2
    assert [item["report_id"] for item in body["items"]] == [newest_id, older_id]
    assert body["items"][0]["grade"] == "Grade 4"
    assert body["items"][0]["subject"] == "Mathematics"
    assert body["items"][0]["duration_seconds"] == 120
    assert body["items"][0]["overall_score"] == 84
    assert body["items"][1]["overall_score"] is None


def test_history_paginates_without_changing_total_or_sort_order(history_api):
    http, _, owner_token, _, newest_id, older_id, _ = history_api
    headers = {"Authorization": f"Bearer {owner_token}"}
    first = http.get("/api/v1/assessment/reports?limit=1&offset=0", headers=headers)
    second = http.get("/api/v1/assessment/reports?limit=1&offset=1", headers=headers)
    empty = http.get("/api/v1/assessment/reports?limit=1&offset=2", headers=headers)
    assert first.status_code == second.status_code == empty.status_code == 200
    assert first.json()["total"] == second.json()["total"] == empty.json()["total"] == 2
    assert [row["report_id"] for row in first.json()["items"]] == [newest_id]
    assert [row["report_id"] for row in second.json()["items"]] == [older_id]
    assert empty.json()["items"] == []
    assert http.get("/api/v1/assessment/reports?limit=101", headers=headers).status_code == 422


def test_history_requires_authentication_and_does_not_expose_another_teachers_report(history_api):
    http, _, owner_token, other_token, newest_id, older_id, _ = history_api

    assert http.get("/api/v1/assessment/reports").status_code == 401
    assert http.get(
        f"/api/v1/sessions/{newest_id}/report", headers={"Authorization": f"Bearer {other_token}"}
    ).status_code == 404
    owner_items = http.get(
        "/api/v1/assessment/reports", headers={"Authorization": f"Bearer {owner_token}"}
    ).json()["items"]
    assert {item["report_id"] for item in owner_items} == {newest_id, older_id}


def test_view_report_returns_the_saved_report_without_queuing_evaluation(history_api):
    http, _, owner_token, _, newest_id, _, _ = history_api

    response = http.get(
        f"/api/v1/sessions/{newest_id}/report", headers={"Authorization": f"Bearer {owner_token}"}
    )

    assert response.status_code == 200
    assert response.json()["session_id"] == newest_id
    assert response.json()["summary"] == "Clear explanations supported by examples."
    assert response.json()["transcript_feedback"]["overall_score"] == 84


def test_delete_soft_hides_only_the_owned_report_and_saved_report_is_not_regenerated(history_api):
    http, engine, owner_token, _, newest_id, older_id, _ = history_api

    response = http.delete(
        f"/api/v1/assessment/reports/{newest_id}", headers={"Authorization": f"Bearer {owner_token}"}
    )

    assert response.status_code == 204
    assert http.delete(
        f"/api/v1/assessment/reports/{newest_id}", headers={"Authorization": f"Bearer {owner_token}"}
    ).status_code == 404
    listed = http.get("/api/v1/assessment/reports", headers={"Authorization": f"Bearer {owner_token}"}).json()
    assert listed["total"] == 1
    assert listed["items"][0]["report_id"] == older_id
    assert http.get(
        f"/api/v1/sessions/{newest_id}/report", headers={"Authorization": f"Bearer {owner_token}"}
    ).status_code == 404
    with DbSession(engine) as db:
        hidden = db.get(Report, newest_id)
        assert hidden is not None
        assert hidden.deleted_at is not None


def test_delete_cannot_hide_another_teachers_report(history_api):
    http, engine, owner_token, _, _, _, other_report_id = history_api

    response = http.delete(
        f"/api/v1/assessment/reports/{other_report_id}", headers={"Authorization": f"Bearer {owner_token}"}
    )

    assert response.status_code == 404
    with DbSession(engine) as db:
        assert db.get(Report, other_report_id).deleted_at is None
