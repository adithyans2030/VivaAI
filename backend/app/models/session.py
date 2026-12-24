"""VivaSession model."""

from datetime import datetime
from enum import Enum
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, String, Text
from sqlalchemy import Enum as SQLEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

if TYPE_CHECKING:
    from app.models.audit import ScoreOverride
    from app.models.proctoring import ProctorEvent
    from app.models.subject import Subject
    from app.models.turn import Turn
    from app.models.user import User


class SessionStatus(str, Enum):
    CREATED = "created"
    WARMUP = "warmup"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class AuthenticityLikelihood(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    UNKNOWN = "unknown"


class VivaSession(Base):
    __tablename__ = "viva_sessions"

    student_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    subject_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("subjects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    status: Mapped[SessionStatus] = mapped_column(
        SQLEnum(SessionStatus),
        default=SessionStatus.CREATED,
        nullable=False,
        index=True,
    )
    recording_consent: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    # Baseline acoustic / speech metrics captured during warmup
    warmup_baseline: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)

    # Aggregated results
    total_score: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    overall_authenticity_likelihood: Mapped[AuthenticityLikelihood] = mapped_column(
        SQLEnum(AuthenticityLikelihood),
        default=AuthenticityLikelihood.UNKNOWN,
        nullable=False,
    )
    overall_authenticity_confidence: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    overall_authenticity_reasons: Mapped[Optional[List[str]]] = mapped_column(JSON, nullable=True)

    # Proctoring (advisory, teacher-only). started_at is None when the browser never ran proctoring,
    # e.g. vivas taken before proctoring existed. Concern: none | low | medium | high.
    proctoring_started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    proctoring_concern: Mapped[Optional[str]] = mapped_column(String(8), nullable=True)
    proctoring_reasons: Mapped[Optional[List[str]]] = mapped_column(JSON, nullable=True)
    # The subject's mode when the viva was created (off | advisory | required); None for older vivas.
    proctoring_mode: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    # Heartbeats arrive over the viva's WebSocket and are timed by the server's clock, so a browser
    # that stops reporting shows up as missing coverage instead of looking like a clean viva.
    proctoring_heartbeat_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    proctoring_healthy_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    # Share of the viva (first question to the end) that proctoring was demonstrably running, 0..1
    proctoring_coverage: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    # Counters and monitoring state; see services/proctoring_monitor.py
    proctoring_stats: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)
    # Voice and photo checks: {"status": ..., "voice": ..., "photos": ...}; None when the subject did not
    # ask for them. Holds similarity figures only, never voice or face vectors. See services/identity_checks.py
    identity_checks: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)

    # Set when the viva was started from a Moodle activity: its score goes to that activity's gradebook column.
    lti_resource_link_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("lti_resource_links.id", ondelete="SET NULL"), nullable=True, index=True
    )
    lti_grade_synced_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    lti_grade_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # Teacher review & overrides
    teacher_notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    final_report: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)
    # Set when a teacher approves the results. Until then the student sees no score, feedback or
    # rubric, and nothing is sent to Moodle. Released by None: released before approval existed.
    grades_released_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    grades_released_by: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    @property
    def results_status(self) -> str:
        """not_finished | grading | awaiting_approval | released.

        A finished viva is graded in the background; its final report is written once every answer has
        a grade, and only then can a teacher approve the results for the student to see.
        """
        if self.status != SessionStatus.COMPLETED:
            return "not_finished"
        if self.final_report is None:
            return "grading"
        if self.grades_released_at is None:
            return "awaiting_approval"
        return "released"

    @property
    def grades_released(self) -> bool:
        return self.grades_released_at is not None

    # Relationships
    student: Mapped["User"] = relationship("User", back_populates="viva_sessions", foreign_keys=[student_id])
    subject: Mapped["Subject"] = relationship("Subject", back_populates="sessions")
    turns: Mapped[List["Turn"]] = relationship(
        "Turn",
        back_populates="session",
        cascade="all, delete-orphan",
        order_by="Turn.turn_number",
    )
    proctor_events: Mapped[List["ProctorEvent"]] = relationship(
        "ProctorEvent",
        back_populates="session",
        cascade="all, delete-orphan",
        order_by="ProctorEvent.offset_ms",
    )
    score_overrides: Mapped[List["ScoreOverride"]] = relationship(
        "ScoreOverride",
        back_populates="session",
        cascade="all, delete-orphan",
    )
