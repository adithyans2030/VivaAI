"""Subject model."""

from typing import TYPE_CHECKING, Any, Dict, List, Optional

from sqlalchemy import JSON, Boolean, ForeignKey, Integer, String, Text, false
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

if TYPE_CHECKING:
    from app.models.document import Document
    from app.models.session import VivaSession
    from app.models.user import User


class Subject(Base):
    __tablename__ = "subjects"

    name: Mapped[str] = mapped_column(String(255), index=True, nullable=False)
    code: Mapped[str] = mapped_column(String(50), unique=True, index=True, nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    # School / discipline cluster (a key of app.services.bloom.DISCIPLINES): sets how the examiner
    # puts its questions, e.g. IRAC fact patterns for Law.
    school: Mapped[str] = mapped_column(String(40), default="general", server_default="general", nullable=False)
    program: Mapped[str] = mapped_column(String(255), default="", server_default="", nullable=False)
    # Lowest and highest Bloom's level (1 Remember .. 6 Create) the examiner may ask at, set by the
    # teacher: e.g. 1-4 for a first-year course. The ladder moves only within this range.
    bloom_min: Mapped[int] = mapped_column(Integer, default=1, server_default="1", nullable=False)
    bloom_max: Mapped[int] = mapped_column(Integer, default=6, server_default="6", nullable=False)
    # Syllabus, set by the teacher (see app.services.syllabus). course_outcomes: [{code, description,
    # bloom_level}]; units: [{number, title, topics, course_outcomes: [codes]}]. None or empty: the
    # examiner draws from anywhere in the material, as for subjects without a syllabus.
    course_outcomes: Mapped[Optional[List[Dict[str, Any]]]] = mapped_column(JSON, nullable=True)
    units: Mapped[Optional[List[Dict[str, Any]]]] = mapped_column(JSON, nullable=True)
    # off | advisory | required. Required (opt-in) holds back each new question until the student's
    # proctoring is reporting; advisory records what it sees but never holds the viva up.
    proctoring_mode: Mapped[str] = mapped_column(
        String(16), default="advisory", server_default="advisory", nullable=False
    )
    # Compare each viva's voices and random photos with each other after it ends (opt-in, because
    # that is processing biometric data). Needs proctoring on; see services/identity_checks.py.
    identity_checks: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), nullable=False)
    teacher_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )

    # Relationships
    teacher: Mapped["User"] = relationship("User", back_populates="created_subjects")
    documents: Mapped[List["Document"]] = relationship(
        "Document",
        back_populates="subject",
        cascade="all, delete-orphan",
    )
    sessions: Mapped[List["VivaSession"]] = relationship(
        "VivaSession",
        back_populates="subject",
        cascade="all, delete-orphan",
    )
