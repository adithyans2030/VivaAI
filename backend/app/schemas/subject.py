"""Subject Schemas."""

from datetime import datetime
from typing import Any, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.document import DocumentResponse
from app.services.proctoring import ProctoringMode
from app.services.syllabus import CourseOutcome, SyllabusUnit, check_syllabus, parse_outcomes, parse_units

# The keys of app.services.bloom.DISCIPLINES (a test keeps the two in step).
School = Literal[
    "general",
    "sciences_engineering",
    "commerce_management",
    "law",
    "social_sciences_humanities",
    "architecture_education",
]


class SubjectBase(BaseModel):
    name: str = Field(..., min_length=2, max_length=255)
    code: str = Field(..., min_length=2, max_length=50)
    description: str = Field(default="", max_length=2000)
    school: School = "general"
    program: str = Field(default="", max_length=255)
    # Range of Bloom's levels the examiner may ask at (1 Remember .. 6 Create).
    bloom_min: int = Field(default=1, ge=1, le=6)
    bloom_max: int = Field(default=6, ge=1, le=6)
    # Syllabus: course outcomes and units (optional). See app.services.syllabus.
    course_outcomes: List[CourseOutcome] = []
    units: List[SyllabusUnit] = []
    # Advisory by default; "required" (opt-in) holds each new question until proctoring is running.
    proctoring_mode: ProctoringMode = "advisory"
    # Compare voices and random photos after each viva. Opt-in: this processes biometric data.
    identity_checks: bool = False


class SubjectCreate(SubjectBase):
    @model_validator(mode="after")
    def _range_in_order(self) -> "SubjectCreate":
        if self.bloom_min > self.bloom_max:
            raise ValueError("bloom_min cannot be higher than bloom_max")
        check_syllabus(self.units, self.course_outcomes)
        return self


class SubjectUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=2, max_length=255)
    code: Optional[str] = Field(None, min_length=2, max_length=50)
    description: Optional[str] = Field(None, max_length=2000)
    school: Optional[School] = None
    program: Optional[str] = Field(None, max_length=255)
    # Checked against each other, and against the stored value when only one is sent, by the route.
    bloom_min: Optional[int] = Field(None, ge=1, le=6)
    bloom_max: Optional[int] = Field(None, ge=1, le=6)
    # Each replaces the whole list when sent. Checked together with the stored other list by the route.
    course_outcomes: Optional[List[CourseOutcome]] = None
    units: Optional[List[SyllabusUnit]] = None
    proctoring_mode: Optional[ProctoringMode] = None
    identity_checks: Optional[bool] = None


class SubjectResponse(SubjectBase):
    id: str
    teacher_id: str
    created_at: datetime
    updated_at: datetime
    document_count: Optional[int] = 0

    model_config = ConfigDict(from_attributes=True)

    # Stored as JSON: None for subjects without a syllabus. An entry that no longer validates is
    # dropped rather than failing the whole response.
    @field_validator("course_outcomes", mode="before")
    @classmethod
    def _stored_outcomes(cls, value: Any) -> List[CourseOutcome]:
        return parse_outcomes(value)

    @field_validator("units", mode="before")
    @classmethod
    def _stored_units(cls, value: Any) -> List[SyllabusUnit]:
        return parse_units(value)


class SubjectDetailResponse(SubjectResponse):
    documents: List[DocumentResponse] = []

    model_config = ConfigDict(from_attributes=True)
