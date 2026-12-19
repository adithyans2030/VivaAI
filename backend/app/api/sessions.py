"""Viva Session API routes."""

from typing import Annotated, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import ensure_session_access, get_current_user
from app.core.database import get_db
from app.models.lti import LtiResourceLink
from app.models.session import AuthenticityLikelihood, SessionStatus, VivaSession
from app.models.subject import Subject
from app.models.user import User, UserRole
from app.schemas.session import (
    ConsentUpdate,
    SessionCreate,
    SessionDetailResponse,
    SessionListItem,
    SessionResponse,
)
from app.services import auth_state
from app.services.identity_checks import record_agreement
from app.services.lti import LtiError, get_launch
from app.services.student_view import for_student

router = APIRouter(prefix="/sessions", tags=["sessions"])


@router.post("", response_model=SessionResponse, status_code=status.HTTP_201_CREATED)
async def create_session(
    session_in: SessionCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    student: Annotated[User, Depends(get_current_user)],
) -> VivaSession:
    """Create a new viva examination session for a student."""
    # Check subject existence
    stmt = select(Subject).where(Subject.id == session_in.subject_id)
    subject = (await db.execute(stmt)).scalar_one_or_none()
    if not subject:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Subject with id '{session_in.subject_id}' not found",
        )

    lti_resource_link_id = None
    if session_in.lti_launch_id:
        try:
            launch = await get_launch(db, session_in.lti_launch_id, student)
        except LtiError as e:
            raise HTTPException(status_code=e.status_code, detail=str(e))
        link = (
            (
                await db.execute(select(LtiResourceLink).where(LtiResourceLink.id == launch.resource_link_id))
            ).scalar_one_or_none()
            if launch.kind == "resource" and launch.resource_link_id
            else None
        )
        if link is None or link.subject_id != subject.id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="This Moodle activity is set up for a different subject",
            )
        lti_resource_link_id = link.id

    session = VivaSession(
        student_id=student.id,
        subject_id=session_in.subject_id,
        status=SessionStatus.CREATED,
        recording_consent=False,
        lti_resource_link_id=lti_resource_link_id,
        proctoring_mode=subject.proctoring_mode,
    )
    db.add(session)
    await db.flush()
    await db.refresh(session)
    return session


@router.post("/{session_id}/consent", response_model=SessionResponse)
async def update_session_consent(
    session_id: str,
    consent_in: ConsentUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    student: Annotated[User, Depends(get_current_user)],
) -> VivaSession:
    """Record the student's consent to recording and, where the subject asks, to the voice and photo checks."""
    stmt = select(VivaSession).where(VivaSession.id == session_id).options(selectinload(VivaSession.subject))
    session = (await db.execute(stmt)).scalar_one_or_none()
    if not session:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session with id '{session_id}' not found",
        )

    if session.student_id != student.id and student.role != UserRole.ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only provide consent for your own examination session",
        )

    session.recording_consent = consent_in.recording_consent
    if session.status == SessionStatus.CREATED:  # settled before the viva starts, then fixed
        record_agreement(session, session.subject, consent_in.recording_consent and consent_in.identity_checks_consent)
    await db.flush()
    await db.refresh(session)
    return session


@router.get("", response_model=List[SessionListItem])
async def list_sessions(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    subject_id: Optional[str] = Query(None),
    student_id: Optional[str] = Query(None),
    status_filter: Optional[SessionStatus] = Query(None),
    flag_level: Optional[AuthenticityLikelihood] = Query(None),
) -> List[SessionListItem]:
    """List sessions with optional filtering. Students only see their own sessions."""
    stmt = (
        select(VivaSession)
        .options(selectinload(VivaSession.student), selectinload(VivaSession.subject))
        .order_by(VivaSession.created_at.desc())
    )

    if current_user.role == UserRole.STUDENT:
        stmt = stmt.where(VivaSession.student_id == current_user.id)
    elif current_user.role == UserRole.TEACHER:
        # Teachers see only sessions in subjects they own.
        stmt = stmt.join(Subject, Subject.id == VivaSession.subject_id).where(Subject.teacher_id == current_user.id)
    if student_id and current_user.role != UserRole.STUDENT:
        stmt = stmt.where(VivaSession.student_id == student_id)

    if subject_id:
        stmt = stmt.where(VivaSession.subject_id == subject_id)
    if status_filter:
        stmt = stmt.where(VivaSession.status == status_filter)
    if flag_level:
        stmt = stmt.where(VivaSession.overall_authenticity_likelihood == flag_level)

    result = await db.execute(stmt)
    items = [
        SessionListItem.model_validate(s).model_copy(
            update={
                "student_name": s.student.full_name if s.student else None,
                "student_register_number": s.student.register_number if s.student else None,
                "subject_name": s.subject.name if s.subject else None,
                "subject_code": s.subject.code if s.subject else None,
            }
        )
        for s in result.scalars().all()
    ]
    if current_user.role == UserRole.STUDENT:
        items = [for_student(i) for i in items]
    return items


@router.get("/{session_id}", response_model=SessionDetailResponse)
async def get_session_details(
    session_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> SessionDetailResponse:
    """Retrieve full details of a session, including questions, audio, and rubric scores."""
    stmt = (
        select(VivaSession)
        .where(VivaSession.id == session_id)
        .options(
            selectinload(VivaSession.turns),
            selectinload(VivaSession.student),
            selectinload(VivaSession.subject),
        )
    )
    session = (await db.execute(stmt)).scalar_one_or_none()
    if not session:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session with id '{session_id}' not found",
        )
    await ensure_session_access(db, current_user, session)

    if current_user.role == UserRole.STUDENT and session.student_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied to this viva session",
        )

    detail = SessionDetailResponse.model_validate(session)
    detail.student_name = session.student.full_name if session.student else None
    detail.student_register_number = session.student.register_number if session.student else None
    detail.subject_name = session.subject.name if session.subject else None
    detail.subject_code = session.subject.code if session.subject else None
    return for_student(detail) if current_user.role == UserRole.STUDENT else detail


@router.get("/{session_id}/state")
async def get_session_recovery_state(
    session_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
):
    """Retrieve lightweight state payload for student reconnection recovery."""
    from app.services.session_state import get_viva_orchestrator

    session = (await db.execute(select(VivaSession).where(VivaSession.id == session_id))).scalar_one_or_none()
    if not session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Session with id '{session_id}' not found")
    await ensure_session_access(db, current_user, session)

    orchestrator = get_viva_orchestrator()
    try:
        return await orchestrator.get_recovery_state(db, session_id)
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(e),
        )


@router.post("/{session_id}/ws-ticket")
async def generate_websocket_ticket(
    session_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> dict:
    """Generate a single-use, 30-second ticket for authenticating WebSocket connections (WS-2.3)."""

    stmt = select(VivaSession).where(VivaSession.id == session_id)
    session = (await db.execute(stmt)).scalar_one_or_none()
    if not session:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session with id '{session_id}' not found",
        )
    await ensure_session_access(db, current_user, session)

    # Access control: Only the student or a teacher/admin can request a ticket
    if current_user.role == UserRole.STUDENT and session.student_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only connect to your own examination session",
        )

    if session.status in [SessionStatus.COMPLETED, SessionStatus.CANCELLED]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot connect to a session that is already {session.status.value}",
        )

    ticket = await auth_state.issue_ticket(
        db, session_id=session.id, user_id=current_user.id, role=current_user.role.value
    )
    return {"ticket": ticket, "expires_in": auth_state.TICKET_TTL_SECONDS}


@router.get("/{session_id}/turns/{turn_id}/audio")
async def get_session_turn_audio(
    session_id: str,
    turn_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
):
    """Stream candidate audio recording for teacher review with auth and range request support (WS-7)."""
    from app.api.audio import get_turn_audio

    return await get_turn_audio(
        session_id=session_id,
        turn_id=turn_id,
        db=db,
        current_user=current_user,
    )
