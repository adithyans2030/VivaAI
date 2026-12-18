"""Subject Schemas."""

from datetime import datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.document import DocumentResponse
from app.services.proctoring import ProctoringMode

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
    # Advisory by default; "required" (opt-in) holds each new question until proctoring is running.
    proctoring_mode: ProctoringMode = "advisory"


class SubjectCreate(SubjectBase):
    pass


class SubjectUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=2, max_length=255)
    code: Optional[str] = Field(None, min_length=2, max_length=50)
    description: Optional[str] = Field(None, max_length=2000)
    school: Optional[School] = None
    program: Optional[str] = Field(None, max_length=255)
    proctoring_mode: Optional[ProctoringMode] = None


class SubjectResponse(SubjectBase):
    id: str
    teacher_id: str
    created_at: datetime
    updated_at: datetime
    document_count: Optional[int] = 0

    model_config = ConfigDict(from_attributes=True)


class SubjectDetailResponse(SubjectResponse):
    documents: List[DocumentResponse] = []

    model_config = ConfigDict(from_attributes=True)
