from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from .persona_contracts import AssignedPersonaResponse
from .curriculum import ELEMENTARY_SUBJECTS, LEVEL_NAMES, resolve_selection


ELEMENTARY_GRADES = {f"Grade {n}": n for n in range(1, 7)}


@dataclass(frozen=True)
class ClassroomContext:
    grade: str
    subject: str
    session_mode: Literal["practice", "assessment"]
    education_level: str = "elementary"
    strand: str | None = None

    @classmethod
    def from_selection(
        cls, grade: str | None, subject: str | None, mode: str,
        education_level: str | None = None, strand: str | None = None,
    ) -> "ClassroomContext":
        level, subject_label, canonical_strand, canonical_grade = resolve_selection(
            grade, education_level, subject, strand
        )
        if mode not in ("practice", "assessment"):
            raise ValueError("invalid classroom session mode")
        return cls(canonical_grade, subject_label, mode, level, canonical_strand)

    @property
    def subject_label(self) -> str:
        return self.subject

    @property
    def education_level_label(self) -> str:
        return LEVEL_NAMES[self.education_level]

    def prompt_context(self) -> dict[str, str]:
        return {
            "grade": self.grade,
            "education_level": self.education_level_label,
            "subject": self.subject_label,
            "strand": self.strand,
            "session_mode": self.session_mode,
        }


MIN_CLASS_SIZE = 15
MAX_CLASS_SIZE = 30

TOPICS_BY_SUBJECT: dict[str, tuple[str, ...]] = {
    "English": ("Reading comprehension", "Parts of speech", "Oral communication", "Writing a clear paragraph"),
    "Mathematics": ("Fractions and decimals", "Linear equations", "Geometry", "Problem solving"),
    "Science": ("The water cycle", "Matter and its properties", "Ecosystems", "Scientific investigation"),
    "Araling Panlipunan": ("Philippine history", "Culture and identity", "Civic responsibility", "Geography of the Philippines"),
    "Filipino": ("Pag-unawa sa binasa", "Wastong gamit ng wika", "Pagsasalaysay", "Panitikan"),
    "General Mathematics": ("Functions", "Financial mathematics", "Statistics", "Logic and reasoning"),
    "Earth and Life Science": ("Earth systems", "Biodiversity", "Climate and weather", "Life processes"),
    "Practical Research": ("Research problem", "Literature review", "Research design", "Data interpretation"),
}


class StudentGenerationRequest(BaseModel):
    class_size: int = Field(ge=MIN_CLASS_SIZE, le=MAX_CLASS_SIZE)
    seed: int | None = Field(default=None, ge=0, le=2**31 - 1)


class SessionCreate(BaseModel):
    trainee_id: int = Field(gt=0)
    grade: str | None = Field(default=None, max_length=50)
    education_level: Literal["elementary", "junior_high", "senior_high"] | None = None
    subject: str | None = Field(default=None, max_length=100)
    strand: Literal["GAS", "ABM", "HUMSS"] | None = None
    topic: str | None = Field(default=None, max_length=200)
    session_mode: Literal["practice", "assessment"] = "practice"
    competency: str | None = Field(default=None, max_length=4_000)
    lesson_plan: str | None = Field(default=None, max_length=12_000)
    answer_key: str | None = Field(default=None, max_length=12_000)
    class_size: int | None = Field(default=None, ge=MIN_CLASS_SIZE, le=MAX_CLASS_SIZE)
    difficulty: str | None = Field(default=None, max_length=50)

    start_immediately: bool = Field(default=False, exclude=True)

    @model_validator(mode="after")
    def validate_teaching_setup(self) -> "SessionCreate":
        if self.start_immediately or self.subject or self.education_level or self.strand:
            context = ClassroomContext.from_selection(
                self.grade, self.subject, self.session_mode, self.education_level, self.strand
            )
            self.education_level = context.education_level
            self.strand = context.strand
            if self.topic and self.topic not in TOPICS_BY_SUBJECT.get(self.subject, ()):
                raise ValueError("topic is not available for the selected subject")
            return self

        if self.topic and not self.subject:
            raise ValueError("topic requires a subject")
        if self.subject and not self.grade:
            raise ValueError("subject requires a grade level")
        if not self.subject:
            return self

        return self


class SessionResponse(BaseModel):
    session_id: int
    trainee_id: int
    grade: str | None
    education_level: str | None = None
    subject: str | None
    strand: str | None = None
    topic: str | None
    session_mode: Literal["practice", "assessment"]
    competency: str | None
    lesson_plan: str | None
    answer_key: str | None
    class_size: int | None
    difficulty: str | None
    status: str
    created_at: datetime


class TraineeHistoryResponse(BaseModel):
    session_id: int
    trainee_id: int
    grade: str | None
    education_level: str | None = None
    subject: str | None
    strand: str | None = None
    topic: str | None
    session_mode: Literal["practice", "assessment"]
    competency: str | None
    class_size: int | None
    difficulty: str | None
    status: str
    assessment_status: str
    assessment_message: str | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    report_available: bool
    summary: str | None
    next_focus: str | None


class GeneratedClassResponse(BaseModel):
    session_id: int
    class_size: int
    seed: int
    students: list[AssignedPersonaResponse]


class SessionLifecycleResponse(BaseModel):
    session_id: int
    trainee_id: int
    status: str
    class_size: int | None
    started_at: object | None
    paused_at: object | None
    completed_at: object | None
