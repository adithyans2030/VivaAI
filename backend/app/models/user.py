"""User model."""

from enum import Enum
from typing import TYPE_CHECKING, List, Optional

from sqlalchemy import Boolean, String, false
from sqlalchemy import Enum as SQLEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

if TYPE_CHECKING:
    from app.models.session import VivaSession
    from app.models.subject import Subject


class UserRole(str, Enum):
    STUDENT = "student"
    TEACHER = "teacher"
    ADMIN = "admin"


class User(Base):
    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    # University register (roll) number, stored upper-case. Students sign in with it or their email.
    register_number: Mapped[Optional[str]] = mapped_column(String(32), unique=True, index=True, nullable=True)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[UserRole] = mapped_column(
        SQLEnum(UserRole),
        default=UserRole.STUDENT,
        nullable=False,
        index=True,
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # Set for imported accounts (temporary password) until the user picks their own.
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false(), nullable=False)

    # Relationships
    created_subjects: Mapped[List["Subject"]] = relationship(
        "Subject",
        back_populates="teacher",
        cascade="all, delete-orphan",
    )
    viva_sessions: Mapped[List["VivaSession"]] = relationship(
        "VivaSession",
        back_populates="student",
        cascade="all, delete-orphan",
        # A viva also names the teacher who released its results; this is the student's own vivas.
        foreign_keys="VivaSession.student_id",
    )
