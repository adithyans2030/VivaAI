"""Proctoring events recorded by the student's browser during a viva.

Face detection runs on the student's device; only these events (and a small snapshot at a flagged
moment) reach the server. They are advisory signals for the teacher, never an automated verdict.
"""

from datetime import datetime
from typing import TYPE_CHECKING, Any, Dict, Optional

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

if TYPE_CHECKING:
    from app.models.session import VivaSession


class ProctorEvent(Base):
    __tablename__ = "proctor_events"

    session_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("viva_sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    # none | low | medium | high, assigned by the server from the kind and duration
    severity: Mapped[str] = mapped_column(String(8), nullable=False)
    # Milliseconds since proctoring started, by the student's clock
    offset_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duration_ms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    detail: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)
    # Relative to PROCTORING_STORAGE_PATH; cleared when the retention policy deletes the file
    snapshot_path: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    # When it happened by the server's clock (estimated from the heartbeats), and the question that
    # was open at the time. None for events from before these were recorded.
    occurred_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    turn_number: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)

    session: Mapped["VivaSession"] = relationship("VivaSession", back_populates="proctor_events")
