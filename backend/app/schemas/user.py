"""User Pydantic Schemas."""

import re
from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.models.user import UserRole

# Letters, digits, '/' and '-' (e.g. 2347123 or 23/MSAM/045); stored upper-case.
REGISTER_NUMBER_PATTERN = re.compile(r"^[A-Z0-9][A-Z0-9/-]{2,31}$")


def normalize_register_number(value: Optional[str]) -> Optional[str]:
    """Trim and upper-case a register number; None/blank stays None. Raises ValueError if malformed."""
    if value is None:
        return None
    cleaned = value.strip().upper()
    if not cleaned:
        return None
    if not REGISTER_NUMBER_PATTERN.match(cleaned):
        raise ValueError("Register number must be 3-32 letters, digits, '/' or '-'")
    return cleaned


class UserBase(BaseModel):
    email: EmailStr
    full_name: str = Field(..., min_length=2, max_length=255)
    role: UserRole = UserRole.STUDENT
    register_number: Optional[str] = None


class UserRegister(BaseModel):
    """Public self-registration schema. Role is omitted and strictly forced to STUDENT on the server."""

    email: EmailStr
    full_name: str = Field(..., min_length=2, max_length=255)
    password: str = Field(..., min_length=8, max_length=128)


class UserAdminCreate(BaseModel):
    """Admin-only user creation schema for provisioning teachers and administrators."""

    email: EmailStr
    full_name: str = Field(..., min_length=2, max_length=255)
    password: str = Field(..., min_length=8, max_length=128)
    role: UserRole = UserRole.TEACHER


class UserCreate(UserBase):
    """Internal user creation schema with 8-character minimum password."""

    password: str = Field(..., min_length=8, max_length=128)


class UserLogin(BaseModel):
    email: EmailStr
    password: str


class UserUpdate(BaseModel):
    full_name: Optional[str] = Field(None, min_length=2, max_length=255)
    password: Optional[str] = Field(None, min_length=8, max_length=128)
    is_active: Optional[bool] = None


class PasswordChange(BaseModel):
    current_password: str
    new_password: str = Field(..., min_length=8, max_length=128)


class UserResponse(UserBase):
    id: str
    is_active: bool
    must_change_password: bool = False
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class StudentRosterItem(BaseModel):
    """A student as teachers see them: identity plus viva activity in the teacher's own subjects."""

    id: str
    register_number: Optional[str] = None
    full_name: str
    email: str
    is_active: bool
    awaiting_first_login: bool  # still on the temporary password from an import or reset
    viva_count: int = 0
    completed_count: int = 0
    average_score: Optional[float] = None
    last_viva_at: Optional[datetime] = None


class ImportedStudent(BaseModel):
    register_number: str
    full_name: str
    email: str
    temporary_password: str


class SkippedRow(BaseModel):
    row: int
    register_number: Optional[str] = None
    reason: str


class StudentImportResult(BaseModel):
    created: List[ImportedStudent]
    skipped: List[SkippedRow]


class TemporaryPassword(BaseModel):
    register_number: Optional[str] = None
    temporary_password: str
