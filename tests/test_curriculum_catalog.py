from fastapi.testclient import TestClient

from classsimvr.app import app
from classsimvr.services.session_contracts import ClassroomContext


def test_versioned_curriculum_catalog_contains_three_levels_and_no_college():
    response = TestClient(app).get("/api/v1/curriculum")

    assert response.status_code == 200
    body = response.json()
    assert body["version"]
    levels = body["education_levels"]
    assert [level["id"] for level in levels] == ["elementary", "junior_high", "senior_high"]
    assert all(level["name"] != "College" for level in levels)
    assert [grade["id"] for grade in levels[0]["grades"]] == [str(n) for n in range(1, 7)]
    assert [grade["id"] for grade in levels[1]["grades"]] == [str(n) for n in range(7, 11)]
    assert all(len(grade["subjects"]) == 9 for grade in levels[1]["grades"])
    assert {subject["label"] for subject in levels[1]["grades"][0]["subjects"]} == {
        "English", "Filipino", "Mathematics", "Science", "Araling Panlipunan",
        "TLE (Technology and Livelihood Education)", "Music and Arts", "PE and Health",
        "ESP (Edukasyon sa Pagpapakatao)",
    }
    assert [grade["id"] for grade in levels[2]["grades"]] == ["11", "12"]
    for grade in levels[2]["grades"]:
        assert [strand["id"] for strand in grade["strands"]] == ["GAS", "ABM", "HUMSS"]
        assert all(len(strand["subjects"]) == 8 for strand in grade["strands"])
        assert all(not any("immersion" in subject["label"].lower() for subject in strand["subjects"])
                   for strand in grade["strands"])


def test_senior_high_strand_context_is_complete_and_grade_specific():
    context = ClassroomContext.from_selection(
        "Grade 11", "creative_writing", "assessment", "senior_high", "HUMSS"
    )

    assert context.prompt_context() == {
        "grade": "Grade 11",
        "education_level": "Senior High",
        "subject": "Creative Writing / Malikhaing Pagsulat",
        "strand": "HUMSS",
        "session_mode": "assessment",
    }


def test_catalog_lists_existing_elementary_subjects_unchanged():
    body = TestClient(app).get("/api/v1/curriculum").json()
    elementary = body["education_levels"][0]
    by_grade = {grade["id"]: {subject["id"] for subject in grade["subjects"]}
                for grade in elementary["grades"]}

    assert by_grade["1"] == {"Language", "ReadingAndLiteracy", "Mathematics", "GMRC", "Makabansa"}
    assert by_grade["6"] == {
        "English", "Filipino", "Mathematics", "Science", "AralingPanlipunan", "GMRC",
        "EPP", "MusicAndArts", "PhysicalEducationAndHealth",
    }


def test_curriculum_route_is_registered_once_in_openapi():
    openapi_paths = app.openapi()["paths"]
    openapi_path = openapi_paths["/api/v1/curriculum"]

    # OpenAPI stores each canonical path once; included FastAPI routers are
    # represented by the generated schema rather than direct app.routes entries.
    assert sum(path == "/api/v1/curriculum" for path in openapi_paths) == 1
    assert list(openapi_path) == ["get"]
