"""Subject management routes."""

import shutil
from pathlib import Path
from typing import Annotated, List

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_user, require_role
from app.core.config import settings
from app.core.database import get_db
from app.models.document import Document
from app.models.session import VivaSession
from app.models.subject import Subject
from app.models.user import User, UserRole
from app.schemas.subject import SubjectCreate, SubjectDetailResponse, SubjectResponse, SubjectUpdate
from app.services.identity_models import SETUP_HINT, models_ready
from app.services.rag import get_rag_store
from app.services.syllabus import check_syllabus, parse_outcomes, parse_units

router = APIRouter(prefix="/subjects", tags=["subjects"])


def _ensure_checks_can_run() -> None:
    """Refuse to switch the checks on where they would silently never run."""
    if not models_ready():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=SETUP_HINT)


async def _ensure_code_free(db: AsyncSession, code: str) -> None:
    """Codes are stored upper-case, so the check must compare the upper-cased code."""
    if (await db.execute(select(Subject.id).where(Subject.code == code))).first():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Subject code '{code}' already exists",
        )


@router.get("", response_model=List[SubjectResponse])
async def list_subjects(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> List[SubjectResponse]:
    """List available subjects."""
    stmt = (
        select(
            Subject,
            func.count(Document.id).label("doc_count"),
        )
        .outerjoin(Document, Subject.id == Document.subject_id)
        .group_by(Subject.id)
        .order_by(Subject.name)
    )
    result = await db.execute(stmt)
    subjects_with_counts = []
    for subject, doc_count in result.all():
        subj_dict = SubjectResponse.model_validate(subject)
        subj_dict.document_count = doc_count
        subjects_with_counts.append(subj_dict)

    return subjects_with_counts


@router.post("", response_model=SubjectResponse, status_code=status.HTTP_201_CREATED)
async def create_subject(
    subject_in: SubjectCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    teacher: Annotated[User, Depends(require_role([UserRole.TEACHER, UserRole.ADMIN]))],
) -> Subject:
    """Create a new subject (Teacher/Admin only)."""
    code = subject_in.code.strip().upper()
    await _ensure_code_free(db, code)
    if subject_in.identity_checks:
        _ensure_checks_can_run()

    subject = Subject(
        name=subject_in.name,
        code=code,
        description=subject_in.description,
        school=subject_in.school,
        program=subject_in.program.strip(),
        bloom_min=subject_in.bloom_min,
        bloom_max=subject_in.bloom_max,
        course_outcomes=[o.model_dump() for o in subject_in.course_outcomes],
        units=[u.model_dump() for u in subject_in.units],
        proctoring_mode=subject_in.proctoring_mode,
        identity_checks=subject_in.identity_checks,
        teacher_id=teacher.id,
    )
    db.add(subject)
    await db.flush()
    await db.refresh(subject)
    return subject


@router.get("/{subject_id}", response_model=SubjectDetailResponse)
async def get_subject(
    subject_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> Subject:
    """Get subject details along with documents."""
    stmt = select(Subject).where(Subject.id == subject_id).options(selectinload(Subject.documents))
    subject = (await db.execute(stmt)).scalar_one_or_none()
    if not subject:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Subject with id '{subject_id}' not found",
        )
    return subject


@router.put("/{subject_id}", response_model=SubjectResponse)
async def update_subject(
    subject_id: str,
    subject_in: SubjectUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    teacher: Annotated[User, Depends(require_role([UserRole.TEACHER, UserRole.ADMIN]))],
) -> Subject:
    """Update subject information."""
    stmt = select(Subject).where(Subject.id == subject_id)
    subject = (await db.execute(stmt)).scalar_one_or_none()
    if not subject:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Subject with id '{subject_id}' not found",
        )
    if teacher.role != UserRole.ADMIN and subject.teacher_id != teacher.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only modify subjects you created",
        )
    # Checked before anything changes, so a rejected update leaves the subject as it was.
    if subject_in.identity_checks and not subject.identity_checks:
        _ensure_checks_can_run()
    new_min = subject_in.bloom_min if subject_in.bloom_min is not None else subject.bloom_min
    new_max = subject_in.bloom_max if subject_in.bloom_max is not None else subject.bloom_max
    if new_min > new_max:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"The lowest Bloom's level (L{new_min}) cannot be higher than the highest (L{new_max})",
        )
    # Units may only refer to outcomes the subject has, whichever of the two lists is being replaced.
    new_outcomes = (
        subject_in.course_outcomes
        if subject_in.course_outcomes is not None
        else parse_outcomes(subject.course_outcomes)
    )
    new_units = subject_in.units if subject_in.units is not None else parse_units(subject.units)
    try:
        check_syllabus(new_units, new_outcomes)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc

    if subject_in.name is not None:
        subject.name = subject_in.name
    if subject_in.code is not None:
        code = subject_in.code.strip().upper()
        if code != subject.code:
            await _ensure_code_free(db, code)
        subject.code = code
    if subject_in.description is not None:
        subject.description = subject_in.description
    if subject_in.school is not None:
        subject.school = subject_in.school
    if subject_in.program is not None:
        subject.program = subject_in.program.strip()
    # Applies from the next question asked, including in vivas already under way.
    subject.bloom_min, subject.bloom_max = new_min, new_max
    # Applies from the next question asked; questions already asked keep their unit and outcome tags.
    if subject_in.course_outcomes is not None:
        subject.course_outcomes = [o.model_dump() for o in new_outcomes]
    if subject_in.units is not None:
        subject.units = [u.model_dump() for u in new_units]
    if subject_in.proctoring_mode is not None:
        # Applies to vivas started from now on; each viva keeps the mode it was taken under.
        subject.proctoring_mode = subject_in.proctoring_mode
    if subject_in.identity_checks is not None:
        subject.identity_checks = subject_in.identity_checks  # likewise, from the next viva on

    await db.flush()
    await db.refresh(subject)
    return subject


@router.delete("/{subject_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_subject(
    subject_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    teacher: Annotated[User, Depends(require_role([UserRole.TEACHER, UserRole.ADMIN]))],
) -> None:
    """Delete a subject and its associated documents."""
    stmt = select(Subject).where(Subject.id == subject_id)
    subject = (await db.execute(stmt)).scalar_one_or_none()
    if not subject:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Subject with id '{subject_id}' not found",
        )
    if teacher.role != UserRole.ADMIN and subject.teacher_id != teacher.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only delete subjects you created",
        )

    # Remove stored files and vectors; the DB cascade only removes rows.
    docs = (await db.execute(select(Document).where(Document.subject_id == subject_id))).scalars().all()
    rag = get_rag_store()
    for doc in docs:
        await rag.delete_document(subject_id, doc.id)
        Path(doc.file_path).unlink(missing_ok=True)

    # The cascade also deletes the subject's vivas: remove their recordings and snapshots too.
    session_ids = (await db.execute(select(VivaSession.id).where(VivaSession.subject_id == subject_id))).scalars().all()
    for sid in session_ids:
        for media_dir in (settings.AUDIO_STORAGE_PATH / sid, settings.PROCTORING_STORAGE_PATH / sid):
            shutil.rmtree(media_dir, ignore_errors=True)

    await db.delete(subject)
    await db.flush()
