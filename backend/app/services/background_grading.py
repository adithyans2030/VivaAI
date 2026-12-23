"""Process recorded answers outside the live viva conversation."""

import asyncio
from typing import Any, Dict

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.database import async_session_factory
from app.core.logging import logger
from app.models.session import SessionStatus, VivaSession
from app.models.turn import Turn

_jobs: Dict[str, asyncio.Task[None]] = {}


async def queue_completion(db: AsyncSession, session: VivaSession) -> Dict[str, Any]:
    """Finish the live viva now and prepare its report after pending grades."""
    session.status = SessionStatus.COMPLETED
    await db.commit()
    schedule(session.id)
    return {
        "session_id": session.id,
        "student_id": session.student_id,
        "subject_id": session.subject_id,
        "status": session.status.value,
        "total_score": None,
        "turns_count": len(session.turns),
        "turn_summaries": [],
    }


async def _process(session_id: str, session_factory: Any) -> None:
    from app.services.session_state import get_viva_orchestrator

    orchestrator = get_viva_orchestrator()
    async with session_factory() as db:
        turns = (
            await db.execute(
                select(Turn)
                .where(Turn.session_id == session_id, Turn.transcript.is_not(None), Turn.score_0_10.is_(None))
                .order_by(Turn.turn_number)
            )
        ).scalars().all()
        submissions = [
            (
                t.id, t.transcript, t.word_timestamps or [], t.student_audio_path,
                t.audio_duration_seconds, (t.speech_features or {}).get("pending_onset_latency_seconds"),
            )
            for t in turns
        ]

    for turn_id, transcript, timestamps, audio_path, duration, latency in submissions:
        async with session_factory() as db:
            _, result, _ = await orchestrator.evaluate_turn_submission(
                db, session_id, turn_id, transcript, timestamps, audio_path, duration, latency
            )
            if result.score_0_10 is None or result.grading_status != "completed":
                logger.warning(f"Grading remains pending for turn {turn_id} in session {session_id}.")
                return

    async with session_factory() as db:
        session = (
            await db.execute(
                select(VivaSession).where(VivaSession.id == session_id).options(selectinload(VivaSession.turns))
            )
        ).scalar_one_or_none()
        if session is None or session.status != SessionStatus.COMPLETED or session.final_report is not None:
            return
        if any(t.transcript is not None and t.score_0_10 is None for t in session.turns):
            return
        await orchestrator.finalize_session(db, session)


def schedule(session_id: str, session_factory: Any = async_session_factory) -> None:
    """Serialize work for a viva while allowing different vivas to grade independently."""
    previous = _jobs.get(session_id)

    async def run() -> None:
        if previous is not None:
            await previous
        try:
            await _process(session_id, session_factory)
        except Exception:
            logger.exception(f"Background grading failed for session {session_id}; it can be retried on startup.")

    task = asyncio.create_task(run())
    _jobs[session_id] = task

    def cleanup(done: asyncio.Task[None]) -> None:
        if _jobs.get(session_id) is done:
            _jobs.pop(session_id, None)

    task.add_done_callback(cleanup)


async def resume_pending(session_factory: Any = async_session_factory) -> None:
    """Resume recorded answers and unfinished reports after a restart."""
    async with session_factory() as db:
        pending_turns = (await db.execute(
            select(Turn.session_id).where(Turn.transcript.is_not(None), Turn.score_0_10.is_(None)).distinct()
        )).scalars().all()
        completed = (await db.execute(
            select(VivaSession.id, VivaSession.final_report).where(VivaSession.status == SessionStatus.COMPLETED)
        )).all()
    for session_id in set(pending_turns) | {sid for sid, report in completed if report is None}:
        schedule(session_id, session_factory)
