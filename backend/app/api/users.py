"""Student accounts managed by teachers: class-list import, roster, password resets."""

import asyncio
import csv
import io
import secrets
from typing import Annotated, Dict, List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from pydantic import EmailStr, TypeAdapter, ValidationError
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_role
from app.core.database import get_db
from app.core.security import get_password_hash
from app.models.session import SessionStatus, VivaSession
from app.models.subject import Subject
from app.models.user import User, UserRole
from app.schemas.user import (
    ImportedStudent,
    SkippedRow,
    StudentImportResult,
    StudentRosterItem,
    TemporaryPassword,
    normalize_register_number,
)

router = APIRouter(prefix="/users", tags=["users"])

MAX_IMPORT_BYTES = 1_000_000
MAX_IMPORT_ROWS = 1000

# Accepted spellings for each CSV column (compared lower-case, spaces/dots/hyphens as underscores).
COLUMN_ALIASES: Dict[str, set] = {
    "register_number": {"register_number", "register_no", "reg_no", "regno", "roll_number", "roll_no", "rollno"},
    "full_name": {"full_name", "name", "student_name"},
    "email": {"email", "email_address", "mail"},
}

# No 0/O, 1/l/I: temporary passwords are read off a printed list.
_PASSWORD_ALPHABET = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKMNPQRSTUVWXYZ23456789"
_email_adapter = TypeAdapter(EmailStr)

TeacherOrAdmin = Annotated[User, Depends(require_role([UserRole.TEACHER]))]


def temporary_password(length: int = 10) -> str:
    return "".join(secrets.choice(_PASSWORD_ALPHABET) for _ in range(length))


def _canonical(header: str) -> Optional[str]:
    key = header.strip().lower().replace(" ", "_").replace(".", "_").replace("-", "_")
    for column, aliases in COLUMN_ALIASES.items():
        if key in aliases:
            return column
    return None


@router.post("/students/import", response_model=StudentImportResult)
async def import_students(
    _: TeacherOrAdmin,
    db: Annotated[AsyncSession, Depends(get_db)],
    file: UploadFile = File(..., description="CSV with columns: register number, name, email"),
) -> StudentImportResult:
    """Create student accounts from a class list. Each gets a temporary password to change at first login.

    Rows whose register number or email already exists are skipped, never overwritten.
    """
    raw = await file.read(MAX_IMPORT_BYTES + 1)
    if len(raw) > MAX_IMPORT_BYTES:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="CSV must be under 1 MB")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Save the CSV as UTF-8 and try again")

    reader = csv.reader(io.StringIO(text))
    header = next(reader, None)
    columns = [_canonical(h) for h in header] if header else []
    missing = [c for c in COLUMN_ALIASES if c not in columns]
    if missing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"CSV header must include: register_number, full_name, email (missing: {', '.join(missing)})",
        )
    index = {c: columns.index(c) for c in COLUMN_ALIASES}

    rows: List[tuple] = []
    skipped: List[SkippedRow] = []
    seen_numbers: set = set()
    seen_emails: set = set()
    for line_no, cells in enumerate(reader, start=2):
        if not any(cell.strip() for cell in cells):
            continue
        if len(rows) + len(skipped) >= MAX_IMPORT_ROWS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=f"At most {MAX_IMPORT_ROWS} students per file"
            )

        def cell(name: str) -> str:
            i = index[name]
            return cells[i].strip() if i < len(cells) else ""

        raw_number = cell("register_number")
        try:
            number = normalize_register_number(raw_number)
        except ValueError as e:
            skipped.append(SkippedRow(row=line_no, register_number=raw_number or None, reason=str(e)))
            continue
        name, email = cell("full_name"), cell("email").lower()
        if not number:
            skipped.append(SkippedRow(row=line_no, reason="Register number is empty"))
            continue
        if len(name) < 2:
            skipped.append(SkippedRow(row=line_no, register_number=number, reason="Name is missing"))
            continue
        try:
            _email_adapter.validate_python(email)
        except ValidationError:
            skipped.append(SkippedRow(row=line_no, register_number=number, reason="Email is not valid"))
            continue
        if number in seen_numbers or email in seen_emails:
            skipped.append(SkippedRow(row=line_no, register_number=number, reason="Duplicate row in this file"))
            continue
        seen_numbers.add(number)
        seen_emails.add(email)
        rows.append((line_no, number, name, email))

    if rows:
        existing = (
            await db.execute(
                select(User.register_number, func.lower(User.email)).where(
                    or_(
                        User.register_number.in_([r[1] for r in rows]),
                        func.lower(User.email).in_([r[3] for r in rows]),
                    )
                )
            )
        ).all()
        taken_numbers = {n for n, _ in existing if n}
        taken_emails = {e for _, e in existing}
        fresh = []
        for line_no, number, name, email in rows:
            if number in taken_numbers:
                skipped.append(
                    SkippedRow(row=line_no, register_number=number, reason="Register number already has an account")
                )
            elif email in taken_emails:
                skipped.append(SkippedRow(row=line_no, register_number=number, reason="Email already has an account"))
            else:
                fresh.append((number, name, email))
        rows = fresh

    # bcrypt is deliberately slow; hash in worker threads so a class list does not stall the server.
    passwords = [temporary_password() for _ in rows]
    hashes = await asyncio.gather(*(asyncio.to_thread(get_password_hash, p) for p in passwords))

    created: List[ImportedStudent] = []
    for (number, name, email), password, hashed in zip(rows, passwords, hashes):
        db.add(
            User(
                email=email,
                register_number=number,
                full_name=name,
                hashed_password=hashed,
                role=UserRole.STUDENT,
                is_active=True,
                must_change_password=True,
            )
        )
        created.append(
            ImportedStudent(register_number=number, full_name=name, email=email, temporary_password=password)
        )
    await db.flush()

    skipped.sort(key=lambda s: s.row)
    return StudentImportResult(created=created, skipped=skipped)


@router.get("/students", response_model=List[StudentRosterItem])
async def list_students(
    current_user: TeacherOrAdmin,
    db: Annotated[AsyncSession, Depends(get_db)],
    q: Optional[str] = Query(None, description="Search by register number, name or email"),
) -> List[StudentRosterItem]:
    """All student accounts, with viva activity counted only in the caller's own subjects (admins: all)."""
    stmt = select(User).where(User.role == UserRole.STUDENT).order_by(User.register_number, User.full_name)
    if q and q.strip():
        like = f"%{q.strip().lower()}%"
        stmt = stmt.where(
            or_(
                func.lower(User.register_number).like(like),
                func.lower(User.full_name).like(like),
                func.lower(User.email).like(like),
            )
        )
    students = (await db.execute(stmt)).scalars().all()

    sessions_stmt = select(VivaSession.student_id, VivaSession.status, VivaSession.total_score, VivaSession.created_at)
    if current_user.role != UserRole.ADMIN:
        sessions_stmt = sessions_stmt.join(Subject, Subject.id == VivaSession.subject_id).where(
            Subject.teacher_id == current_user.id
        )
    stats: Dict[str, dict] = {}
    for student_id, state, score, created_at in (await db.execute(sessions_stmt)).all():
        s = stats.setdefault(student_id, {"count": 0, "completed": 0, "scores": [], "last": None})
        s["count"] += 1
        if state == SessionStatus.COMPLETED:
            s["completed"] += 1
            if score is not None:
                s["scores"].append(score)
        if s["last"] is None or created_at > s["last"]:
            s["last"] = created_at

    roster = []
    for u in students:
        s = stats.get(u.id, {})
        scores = s.get("scores", [])
        roster.append(
            StudentRosterItem(
                id=u.id,
                register_number=u.register_number,
                full_name=u.full_name,
                email=u.email,
                is_active=u.is_active,
                awaiting_first_login=u.must_change_password,
                viva_count=s.get("count", 0),
                completed_count=s.get("completed", 0),
                average_score=round(sum(scores) / len(scores), 1) if scores else None,
                last_viva_at=s.get("last"),
            )
        )
    return roster


@router.post("/students/{student_id}/reset-password", response_model=TemporaryPassword)
async def reset_student_password(
    student_id: str,
    _: TeacherOrAdmin,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> TemporaryPassword:
    """Give a student who forgot their password a new temporary one (they must change it at next login)."""
    student = (await db.execute(select(User).where(User.id == student_id))).scalar_one_or_none()
    if not student or student.role != UserRole.STUDENT:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Student not found")
    password = temporary_password()
    student.hashed_password = await asyncio.to_thread(get_password_hash, password)
    student.must_change_password = True
    await db.flush()
    return TemporaryPassword(register_number=student.register_number, temporary_password=password)
