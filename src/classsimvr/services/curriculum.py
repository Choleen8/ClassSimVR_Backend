"""Authoritative, versioned curriculum catalog shared by session validation and clients."""

from __future__ import annotations

from typing import Any

CATALOG_VERSION = "2026.1"

ELEMENTARY_SUBJECTS: dict[str, tuple[int, int, str]] = {
    "Language": (1, 1, "Language"),
    "ReadingAndLiteracy": (1, 1, "Reading and Literacy"),
    "English": (2, 6, "English"),
    "Filipino": (2, 6, "Filipino"),
    "Mathematics": (1, 6, "Mathematics"),
    "Science": (3, 6, "Science"),
    "Makabansa": (1, 3, "Makabansa"),
    "AralingPanlipunan": (4, 6, "Araling Panlipunan"),
    "GMRC": (1, 6, "Good Manners and Right Conduct"),
    "EPP": (4, 6, "Edukasyong Pantahanan at Pangkabuhayan"),
    "MusicAndArts": (4, 6, "Music and Arts"),
    "PhysicalEducationAndHealth": (4, 6, "Physical Education and Health"),
}

JUNIOR_HIGH_SUBJECTS = (
    ("English", "English"),
    ("Filipino", "Filipino"),
    ("Mathematics", "Mathematics"),
    ("Science", "Science"),
    ("AralingPanlipunan", "Araling Panlipunan"),
    ("TLE", "TLE (Technology and Livelihood Education)"),
    ("MusicAndArts", "Music and Arts"),
    ("PEHealth", "PE and Health"),
    ("ESP", "ESP (Edukasyon sa Pagpapakatao)"),
)

SENIOR_HIGH_STRANDS: dict[str, tuple[tuple[str, str], ...]] = {
    "GAS": (
        ("humanities_1", "Humanities 1"),
        ("humanities_2", "Humanities 2"),
        ("social_science_1", "Social Science 1"),
        ("applied_economics", "Applied Economics"),
        ("organization_management", "Organization and Management"),
        ("disaster_readiness_risk_reduction", "Disaster Readiness and Risk Reduction"),
        ("elective_1", "Elective 1 (from any Track/Strand)"),
        ("elective_2", "Elective 2 (from any Track/Strand)"),
    ),
    "ABM": (
        ("applied_economics", "Applied Economics"),
        ("business_ethics_social_responsibility", "Business Ethics and Social Responsibility"),
        ("fundamentals_abm_1", "Fundamentals of Accountancy, Business and Management 1"),
        ("fundamentals_abm_2", "Fundamentals of Accountancy, Business and Management 2"),
        ("business_math", "Business Math"),
        ("business_finance", "Business Finance"),
        ("organization_management", "Organization and Management"),
        ("principles_marketing", "Principles of Marketing"),
    ),
    "HUMSS": (
        ("creative_writing", "Creative Writing / Malikhaing Pagsulat"),
        ("world_religions", "Introduction to World Religions and Belief Systems"),
        ("creative_nonfiction", "Creative Nonfiction"),
        ("trends_networks_critical_thinking", "Trends, Networks, and Critical Thinking in the 21st Century Culture"),
        ("philippine_politics_governance", "Philippine Politics and Governance"),
        ("community_engagement", "Community Engagement, Solidarity, and Citizenship"),
        ("disciplines_social_sciences", "Disciplines and Ideas in the Social Sciences"),
        ("disciplines_applied_social_sciences", "Disciplines and Ideas in the Applied Social Sciences"),
    ),
}

LEVEL_NAMES = {
    "elementary": "Elementary",
    "junior_high": "Junior High",
    "senior_high": "Senior High",
}


def _subject_rows(subjects: tuple[tuple[str, str], ...]) -> list[dict[str, str]]:
    return [{"id": subject_id, "label": label} for subject_id, label in subjects]


def catalog_payload() -> dict[str, Any]:
    elementary_grades = []
    for grade in range(1, 7):
        subjects = [
            {"id": subject_id, "label": label}
            for subject_id, (first, last, label) in ELEMENTARY_SUBJECTS.items()
            if first <= grade <= last
        ]
        elementary_grades.append({"id": str(grade), "name": f"Grade {grade}", "subjects": subjects})

    junior_grades = [
        {"id": str(grade), "name": f"Grade {grade}", "subjects": _subject_rows(JUNIOR_HIGH_SUBJECTS)}
        for grade in range(7, 11)
    ]
    senior_grades = [
        {
            "id": str(grade),
            "name": f"Grade {grade}",
            "strands": [
                {"id": strand, "name": strand, "subjects": _subject_rows(subjects)}
                for strand, subjects in SENIOR_HIGH_STRANDS.items()
            ],
        }
        for grade in (11, 12)
    ]
    return {
        "version": CATALOG_VERSION,
        "education_levels": [
            {"id": "elementary", "name": LEVEL_NAMES["elementary"], "grades": elementary_grades},
            {"id": "junior_high", "name": LEVEL_NAMES["junior_high"], "grades": junior_grades},
            {"id": "senior_high", "name": LEVEL_NAMES["senior_high"], "grades": senior_grades},
        ],
    }


def infer_education_level(grade: str | None) -> str | None:
    if not grade or not grade.startswith("Grade "):
        return None
    try:
        number = int(grade.removeprefix("Grade "))
    except ValueError:
        return None
    if 1 <= number <= 6:
        return "elementary"
    if 7 <= number <= 10:
        return "junior_high"
    if 11 <= number <= 12:
        return "senior_high"
    return None


def resolve_selection(
    grade: str | None, education_level: str | None, subject_id: str | None, strand: str | None,
) -> tuple[str, str, str | None, str]:
    """Return canonical level id, subject label, canonical strand, and grade label."""
    level = education_level or infer_education_level(grade)
    if level not in LEVEL_NAMES or not grade or not subject_id:
        raise ValueError("a valid grade, education level, and subject are required")
    try:
        grade_number = int(grade.removeprefix("Grade "))
    except ValueError as error:
        raise ValueError("grade must be Grade 1 through Grade 12") from error
    if grade != f"Grade {grade_number}" or infer_education_level(grade) != level:
        raise ValueError("grade does not belong to the selected education level")

    if level == "elementary":
        details = ELEMENTARY_SUBJECTS.get(subject_id)
        if strand or not details or not details[0] <= grade_number <= details[1]:
            raise ValueError("subject is not available for the selected elementary grade")
        return level, details[2], None, grade
    if level == "junior_high":
        if strand:
            raise ValueError("junior high sessions do not use a strand")
        subject = dict(JUNIOR_HIGH_SUBJECTS).get(subject_id)
        if not subject:
            raise ValueError("subject is not available for the selected junior high grade")
        return level, subject, None, grade

    subjects = SENIOR_HIGH_STRANDS.get(strand or "")
    subject = dict(subjects or ()).get(subject_id)
    if not subject:
        raise ValueError("subject is not available for the selected senior high strand")
    return level, subject, strand, grade
