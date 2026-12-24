"""Teacher reports, grade overrides, and audit trails."""

import asyncio
import csv
import io
from datetime import datetime, timezone
from typing import Annotated, Any, Dict, List

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import ensure_session_access, ensure_subject_owner, get_current_user, require_role
from app.core.database import get_db
from app.models.audit import AuditLog, ScoreOverride
from app.models.session import AuthenticityLikelihood, SessionStatus, VivaSession
from app.models.subject import Subject
from app.models.turn import Turn
from app.models.user import User, UserRole
from app.schemas.report import (
    SessionReport,
    TeacherNoteUpdate,
    TeacherOverrideRequest,
    WithdrawReleaseRequest,
)
from app.schemas.turn import TurnResponse
from app.services.bloom import level_label
from app.services.lti import schedule_grade_sync
from app.services.proctoring_monitor import coverage_text
from app.services.report_pdf import build_session_pdf
from app.services.student_view import withheld_total, withheld_turn_fields
from app.services.syllabus import parse_units, unit_cell

router = APIRouter(prefix="/reports", tags=["reports"])

ADVISORY_EXPORT_NOTE = (
    "Authenticity columns are ADVISORY ONLY: indicators to prompt a conversation with the student, "
    "not evidence of misconduct. They never change scores. See docs/authenticity-methodology.md for limitations."
)


@router.get("/sessions/{session_id}", response_model=SessionReport)
async def get_session_report(
    session_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> SessionReport:
    """Get the comprehensive viva report for a session."""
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
            detail="Access denied to this viva report",
        )

    report = SessionReport(
        session_id=session.id,
        subject_id=session.subject_id,
        subject_name=session.subject.name if session.subject else "Unknown",
        student_id=session.student_id,
        student_name=session.student.full_name if session.student else "Unknown",
        date=session.created_at,
        total_score=session.total_score,
        authenticity_likelihood=session.overall_authenticity_likelihood,
        authenticity_confidence=session.overall_authenticity_confidence,
        authenticity_reasons=session.overall_authenticity_reasons or [],
        teacher_notes=session.teacher_notes,
        turns=[TurnResponse.model_validate(t) for t in session.turns],
        analytics=session.final_report or {},
        grades_released_at=session.grades_released_at,
        results_status=session.results_status,
    )
    if current_user.role == UserRole.STUDENT:
        # Same rule as GET /sessions/{id}: the authenticity analysis and teacher notes are teacher-only,
        # and the score, rubric and feedback wait for the teacher to release the results.
        released = session.grades_released
        report = report.model_copy(
            update={
                "total_score": withheld_total(report.total_score, released),
                "authenticity_likelihood": AuthenticityLikelihood.UNKNOWN,
                "authenticity_confidence": None,
                "authenticity_reasons": [],
                "teacher_notes": None,
                "analytics": {},
                "turns": [
                    t.model_copy(
                        update={
                            "authenticity_likelihood": AuthenticityLikelihood.UNKNOWN,
                            "authenticity_confidence": None,
                            "authenticity_reasons": None,
                            "word_timestamps": None,
                            **withheld_turn_fields(released),
                        }
                    )
                    for t in report.turns
                ],
            }
        )
    return report


@router.post("/sessions/{session_id}/notes")
async def update_teacher_notes(
    session_id: str,
    payload: TeacherNoteUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    teacher: Annotated[User, Depends(require_role([UserRole.TEACHER, UserRole.ADMIN]))],
) -> Dict[str, str]:
    """Add or update teacher advisory notes for a viva session."""
    stmt = select(VivaSession).where(VivaSession.id == session_id)
    session = (await db.execute(stmt)).scalar_one_or_none()
    if not session:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session with id '{session_id}' not found",
        )
    await ensure_session_access(db, teacher, session)

    prev_notes = session.teacher_notes
    session.teacher_notes = payload.teacher_notes

    # Add audit log
    audit = AuditLog(
        user_id=teacher.id,
        action="UPDATE_TEACHER_NOTES",
        entity_type="viva_session",
        entity_id=session.id,
        previous_state={"teacher_notes": prev_notes},
        new_state={"teacher_notes": payload.teacher_notes},
    )
    db.add(audit)
    await db.flush()

    return {"message": "Teacher notes updated successfully"}


@router.post("/sessions/{session_id}/override")
async def override_score_or_flag(
    session_id: str,
    payload: TeacherOverrideRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    teacher: Annotated[User, Depends(require_role([UserRole.TEACHER, UserRole.ADMIN]))],
) -> Dict[str, Any]:
    """Teacher override for a turn score or authenticity flag with audit recording."""
    stmt = select(VivaSession).where(VivaSession.id == session_id)
    session = (await db.execute(stmt)).scalar_one_or_none()
    if not session:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session with id '{session_id}' not found",
        )
    await ensure_session_access(db, teacher, session)

    original_score = session.total_score or 0.0
    original_flag = session.overall_authenticity_likelihood.value

    if payload.turn_id:
        turn_stmt = select(Turn).where(Turn.id == payload.turn_id, Turn.session_id == session_id)
        turn = (await db.execute(turn_stmt)).scalar_one_or_none()
        if not turn:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Turn '{payload.turn_id}' not found in session",
            )
        original_score = turn.score_0_10 or 0.0
        original_flag = turn.authenticity_likelihood.value
        turn.score_0_10 = payload.new_score
        if payload.new_authenticity:
            turn.authenticity_likelihood = payload.new_authenticity

        # Recalculate session total score as average of turns
        all_turns_stmt = select(Turn).where(Turn.session_id == session_id)
        turns = (await db.execute(all_turns_stmt)).scalars().all()
        scored_turns = [t.score_0_10 for t in turns if t.score_0_10 is not None and t.question_type != "warmup"]
        if scored_turns:
            session.total_score = round(sum(scored_turns) / len(scored_turns), 2)
    else:
        session.total_score = payload.new_score
        if payload.new_authenticity:
            session.overall_authenticity_likelihood = payload.new_authenticity

    override_record = ScoreOverride(
        session_id=session.id,
        turn_id=payload.turn_id,
        teacher_id=teacher.id,
        original_score=original_score,
        new_score=payload.new_score,
        original_authenticity=original_flag,
        new_authenticity=payload.new_authenticity.value if payload.new_authenticity else None,
        reason=payload.reason,
    )
    db.add(override_record)

    # Log audit entry
    audit = AuditLog(
        user_id=teacher.id,
        action="SCORE_OVERRIDE",
        entity_type="score_override",
        entity_id=session.id,
        previous_state={"score": original_score, "authenticity": original_flag},
        new_state={"score": payload.new_score, "authenticity": payload.new_authenticity},
        reason=payload.reason,
    )
    db.add(audit)
    await db.flush()
    if session.lti_resource_link_id and session.grades_released:
        # Released results are already in Moodle, so the change follows them there. (Before release,
        # the score goes to Moodle when the teacher releases it.) Commit first: the Moodle sync runs
        # in its own transaction and must see the new score.
        await db.commit()
        schedule_grade_sync(session.id)

    return {
        "message": "Override applied and recorded in audit log",
        "updated_session_score": session.total_score,
        "updated_session_flag": session.overall_authenticity_likelihood,
    }


def _release(session: VivaSession, teacher: User, db: AsyncSession) -> None:
    """Mark a graded viva's results as released, with an audit entry. The caller commits."""
    session.grades_released_at = datetime.now(timezone.utc)
    session.grades_released_by = teacher.id
    db.add(
        AuditLog(
            user_id=teacher.id,
            action="GRADES_RELEASED",
            entity_type="viva_session",
            entity_id=session.id,
            previous_state={"results_status": "awaiting_approval"},
            new_state={"results_status": "released", "total_score": session.total_score},
            reason="Teacher approved the results for the student",
        )
    )


@router.post("/sessions/{session_id}/release")
async def release_results(
    session_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    teacher: Annotated[User, Depends(require_role([UserRole.TEACHER, UserRole.ADMIN]))],
) -> Dict[str, Any]:
    """Approve a viva's results: the student can then see the score and feedback, and a viva started
    from Moodle has its score sent to the gradebook. Releasing twice changes nothing."""
    session = (await db.execute(select(VivaSession).where(VivaSession.id == session_id))).scalar_one_or_none()
    if not session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Session with id '{session_id}' not found")
    await ensure_session_access(db, teacher, session)

    state = session.results_status
    if state == "not_finished":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="This viva was not finished, so it has no results."
        )
    if state == "grading":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This viva is still being graded. Its results can be released once grading finishes.",
        )
    if state == "awaiting_approval":
        _release(session, teacher, db)
        await db.commit()
        if session.lti_resource_link_id:
            schedule_grade_sync(session.id)
    return {
        "session_id": session.id,
        "results_status": session.results_status,
        "grades_released_at": session.grades_released_at,
    }


@router.post("/sessions/{session_id}/withdraw")
async def withdraw_results(
    session_id: str,
    payload: WithdrawReleaseRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    teacher: Annotated[User, Depends(require_role([UserRole.TEACHER, UserRole.ADMIN]))],
) -> Dict[str, Any]:
    """Take released results back: the student no longer sees the score or feedback until they are
    released again. Withdrawing results that are not released changes nothing.

    A score already sent to Moodle stays in Moodle's gradebook (VivaIQ does not remove it); the
    response says so, and releasing again sends the current score.
    """
    session = (await db.execute(select(VivaSession).where(VivaSession.id == session_id))).scalar_one_or_none()
    if not session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Session with id '{session_id}' not found")
    await ensure_session_access(db, teacher, session)

    if session.grades_released:
        released_at = session.grades_released_at
        session.grades_released_at = None
        session.grades_released_by = None
        db.add(
            AuditLog(
                user_id=teacher.id,
                action="GRADES_WITHDRAWN",
                entity_type="viva_session",
                entity_id=session.id,
                previous_state={
                    "results_status": "released",
                    "released_at": released_at.isoformat() if released_at else None,
                },
                new_state={"results_status": "awaiting_approval"},
                reason=payload.reason,
            )
        )
        await db.commit()
    return {
        "session_id": session.id,
        "results_status": session.results_status,
        "grades_released_at": session.grades_released_at,
        # When Moodle received the score; it is still there and has to be removed in Moodle.
        "moodle_grade_sent_at": session.lti_grade_synced_at if session.lti_resource_link_id else None,
    }


@router.post("/subjects/{subject_id}/release")
async def release_subject_results(
    subject_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    teacher: Annotated[User, Depends(require_role([UserRole.TEACHER, UserRole.ADMIN]))],
) -> Dict[str, Any]:
    """Approve the results of every graded viva in a subject that is waiting for approval.

    Vivas still being graded are left alone and counted, so the teacher can release them later.
    """
    subject = await db.get(Subject, subject_id)
    if not subject:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Subject with id '{subject_id}' not found")
    ensure_subject_owner(teacher, subject)

    finished = (
        (
            await db.execute(
                select(VivaSession).where(
                    VivaSession.subject_id == subject_id,
                    VivaSession.status == SessionStatus.COMPLETED,
                    VivaSession.grades_released_at.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    released: List[str] = []
    still_grading = 0
    for session in finished:
        if session.results_status == "awaiting_approval":
            _release(session, teacher, db)
            released.append(session.id)
        else:
            still_grading += 1
    await db.commit()
    for session in finished:
        if session.id in released and session.lti_resource_link_id:
            schedule_grade_sync(session.id)
    return {"subject_id": subject_id, "released": len(released), "still_grading": still_grading}


def _proctoring_label(session: VivaSession) -> str:
    if session.proctoring_mode == "off":
        return "Proctoring off"
    if session.proctoring_started_at is None:
        return "Not proctored"
    return session.proctoring_concern or "none"


@router.get("/sessions/{session_id}/export/csv")
async def export_session_csv(
    session_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    teacher: Annotated[User, Depends(require_role([UserRole.TEACHER, UserRole.ADMIN]))],
) -> Response:
    """Export session questions, scores, transcripts, and authenticity flags as CSV."""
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
    await ensure_session_access(db, teacher, session)

    output = io.StringIO()
    writer = csv.writer(output)
    student = session.student
    units = parse_units(session.subject.units if session.subject else None)
    student_cells = [
        (student.register_number or "") if student else "",
        student.full_name if student else "Unknown",
    ]
    writer.writerow(
        [
            "Register Number",
            "Student",
            "Turn #",
            "Bloom's Level",
            "Unit",
            "Course Outcome",
            "Topic",
            "Question",
            "Student Transcript",
            "Score (0-10)",
            "Authenticity Likelihood (Advisory)",
            "Authenticity Confidence (Advisory)",
            "Authenticity Reasons (Advisory)",
            "Feedback",
        ]
    )

    for turn in session.turns:
        reasons_str = "; ".join(turn.authenticity_reasons or [])
        writer.writerow(
            [
                *student_cells,
                turn.turn_number,
                level_label(turn.bloom_level),
                unit_cell(units, turn.unit_number),
                turn.course_outcome or "",
                turn.topic,
                turn.question_text,
                turn.transcript or "",
                turn.score_0_10 if turn.score_0_10 is not None else "",
                turn.authenticity_likelihood.value,
                f"{turn.authenticity_confidence:.2f}" if turn.authenticity_confidence is not None else "",
                reasons_str,
                turn.feedback or "",
            ]
        )

    writer.writerow([])
    writer.writerow(["Proctoring concern (Advisory)", _proctoring_label(session)])
    writer.writerow(["Proctoring coverage (Advisory)", coverage_text(session)])
    for reason in session.proctoring_reasons or []:
        writer.writerow(["Proctoring reason (Advisory)", reason])

    # Exports travel without the UI, so the advisory status must travel with them.
    writer.writerow([])
    writer.writerow([ADVISORY_EXPORT_NOTE])
    csv_content = output.getvalue()
    return Response(
        content=csv_content,
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=viva_report_{session_id}.csv"},
    )


@router.get("/sessions/{session_id}/export/pdf")
async def export_session_pdf(
    session_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    teacher: Annotated[User, Depends(require_role([UserRole.TEACHER, UserRole.ADMIN]))],
) -> Response:
    """Export the session report (questions, answers, scores, advisory authenticity) as PDF."""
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
    await ensure_session_access(db, teacher, session)

    pdf_bytes = await asyncio.to_thread(build_session_pdf, session, list(session.turns))
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=viva_report_{session_id}.pdf"},
    )
