"""Voice and photo checks: was it the same, single person for the whole viva?

Everything else in proctoring relies on what the student's browser chooses to report. These checks use
evidence the server handles itself:

- Voice: after the viva, the recorded answers are compared with each other (services/voice_check.py).
- Photos: at random moments the server asks the browser for a camera picture, over the viva's WebSocket.
  The student's page cannot know when. A picture must arrive within seconds, by HTTP: the WebSocket
  handler is busy while an answer is graded, so a reply sent that way would look late when it wasn't.
  After the viva the pictures are compared with each other (services/face_check.py).

Opt-in twice, because comparing voices and faces is processing biometric data: a teacher switches it on
for a subject, and the student agrees to it in the consent dialog. Nothing runs without both. Voice and
face vectors exist only in memory while the comparison runs; the database gets similarity figures, and
photos that turned out fine are deleted straight away, except one for the teacher to recognise the
student by. What remains follows the normal retention period.

The result is advisory: events on the proctoring timeline for a teacher to look at and listen to. It
shows whether the person changed, not who they are.

VivaSession.identity_checks["status"]:
  declined     the subject asked for the checks and the student's browser did not send agreement
  unavailable  agreed, but the server has no model files installed
  on           agreed; the viva is running
  pending      the viva ended; the comparison is queued or running (resumed after a restart)
  done / failed
"""

import asyncio
import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.logging import logger
from app.models.proctoring import ProctorEvent
from app.models.session import SessionStatus, VivaSession
from app.models.subject import Subject
from app.services.face_check import FaceResult, OpenCVFaceReader, Photo, compare_faces
from app.services.identity_models import FACE_DETECTOR, FACE_RECOGNISER, SPEAKER, models_ready
from app.services.proctoring import severity_for
from app.services.proctoring_monitor import (
    REQUIRED_FRESHNESS,
    _aware,
    is_proctored,
    refresh_summary,
    server_offset_ms,
    turn_at,
)
from app.services.stt import read_pcm16_wav
from app.services.voice_check import Answer, VoiceResult, compare_voices
from app.services.voice_print import VoicePrinter

PHOTO_KIND = "photo_check"
MAX_PHOTOS = 12
# Seconds. The first picture comes early, so there is something to compare the later ones with.
FIRST_PHOTO_AFTER = (10.0, 30.0)
NEXT_PHOTO_AFTER = (40.0, 120.0)
RETRY_AFTER = (5.0, 15.0)  # proctoring is not healthy right now: coverage already records that
REPLY_WITHIN = timedelta(seconds=20)  # what the browser is told
REPLY_GRACE = timedelta(seconds=10)  # a slow upload is not held against anyone

_random = random.SystemRandom()  # not guessable from earlier requests
_background: Set["asyncio.Task[None]"] = set()


def status_of(session: VivaSession) -> Optional[str]:
    return (session.identity_checks or {}).get("status")


def record_agreement(session: VivaSession, subject: Optional[Subject], agreed: bool) -> None:
    """Called with the student's consent, before the viva starts."""
    if subject is None or not subject.identity_checks or not is_proctored(session):
        session.identity_checks = None
    elif not agreed:
        session.identity_checks = {"status": "declined"}
    else:
        session.identity_checks = {"status": "on" if models_ready() else "unavailable"}


# --------------------------------------------------------------------------- photos, during the viva


async def request_photo(db: AsyncSession, session_id: str) -> Tuple[Optional[str], bool]:
    """Record a new photo request if one makes sense now. Returns (its id or None, whether to keep going)."""
    session = (
        await db.execute(
            select(VivaSession).where(VivaSession.id == session_id).options(selectinload(VivaSession.turns))
        )
    ).scalar_one_or_none()
    if session is None or status_of(session) != "on" or session.status == SessionStatus.CANCELLED:
        return None, False
    asked = (
        await db.execute(
            select(func.count(ProctorEvent.id)).where(
                ProctorEvent.session_id == session_id, ProctorEvent.kind == PHOTO_KIND
            )
        )
    ).scalar_one()
    if asked >= MAX_PHOTOS:
        return None, False
    now = datetime.now(timezone.utc)
    healthy_at = _aware(session.proctoring_healthy_at) if session.proctoring_healthy_at else None
    if not session.turns or healthy_at is None or now - healthy_at > REQUIRED_FRESHNESS:
        return None, True  # no question yet, or the camera is not reported as working: try again soon
    event = ProctorEvent(
        session_id=session_id,
        kind=PHOTO_KIND,
        severity="none",
        offset_ms=server_offset_ms(session, now),
        detail={"status": "requested"},
        occurred_at=now,
        turn_number=turn_at(session.turns, now),
    )
    db.add(event)
    await db.commit()
    return event.id, True


async def mark_unanswered(db: AsyncSession, event_id: str) -> None:
    event = (await db.execute(select(ProctorEvent).where(ProctorEvent.id == event_id))).scalar_one_or_none()
    if event is not None and (event.detail or {}).get("status") == "requested":
        event.detail = {"status": "unanswered"}
        event.severity = "low"
        await db.commit()


async def ask_for_photos(session_id: str, send: Any, session_factory: Any) -> None:
    """Runs beside a connected viva, asking for a picture at random moments. Cancelled on disconnect."""
    delay = FIRST_PHOTO_AFTER
    while True:
        await asyncio.sleep(_random.uniform(*delay))
        try:
            async with session_factory() as db:
                event_id, keep_going = await request_photo(db, session_id)
            if not keep_going:
                return
            if event_id is None:
                delay = RETRY_AFTER
                continue
            await send(
                {
                    "type": "photo_request",
                    "payload": {"id": event_id, "reply_within_s": int(REPLY_WITHIN.total_seconds())},
                }
            )
            await asyncio.sleep((REPLY_WITHIN + REPLY_GRACE).total_seconds() + 1)
            async with session_factory() as db:
                await mark_unanswered(db, event_id)
        except Exception as e:  # never let a check disturb the viva
            logger.error(f"Photo request failed in session {session_id}: {e}")
        delay = NEXT_PHOTO_AFTER


def is_awaited(event: Optional[ProctorEvent], now: datetime) -> bool:
    """Is this a photo request still open for an answer?"""
    return (
        event is not None
        and event.kind == PHOTO_KIND
        and (event.detail or {}).get("status") == "requested"
        and event.occurred_at is not None
        and now - _aware(event.occurred_at) <= REPLY_WITHIN + REPLY_GRACE
    )


# --------------------------------------------------------------------------- comparison, after the viva


@dataclass
class Evidence:
    recordings: List[Tuple[int, str]] = field(default_factory=list)  # (question, path)
    photos: List[Tuple[str, Path]] = field(default_factory=list)  # (event id, path)


def compare(evidence: Evidence) -> Tuple[VoiceResult, FaceResult]:
    """CPU work, off the event loop. The networks are loaded for this run and dropped after it."""
    answers = []
    for turn_number, path in evidence.recordings:
        samples = read_pcm16_wav(path)
        if samples is not None:
            answers.append(Answer(turn_number, samples))
    voice = compare_voices(answers, VoicePrinter(SPEAKER.path).embed) if answers else VoiceResult()

    photos = [Photo(event_id, path.read_bytes()) for event_id, path in evidence.photos if path.is_file()]
    if not photos:
        return voice, FaceResult()
    return voice, compare_faces(photos, OpenCVFaceReader(FACE_DETECTOR.path, FACE_RECOGNISER.path))


_PHOTO_SEVERITY = {
    "repeated": "medium",
    "different_face": "medium",
    "multiple_faces": "medium",
    "no_face": "low",  # looking down or leaning out for a second is ordinary
    "unreadable": "low",
}


def _photo_problem(event_id: str, result: FaceResult) -> Optional[str]:
    faces = result.faces.get(event_id)
    if event_id in result.repeated:
        return "repeated"
    if faces is None:
        return "unreadable"
    if faces == 0:
        return "no_face"
    if faces > 1:
        return "multiple_faces"
    return "different_face" if event_id in result.different else None


async def _load(db: AsyncSession, session_id: str) -> Optional[VivaSession]:
    return (
        await db.execute(
            select(VivaSession)
            .where(VivaSession.id == session_id)
            .options(selectinload(VivaSession.turns), selectinload(VivaSession.proctor_events))
        )
    ).scalar_one_or_none()


def _photo_events(session: VivaSession) -> List[ProctorEvent]:
    events = [e for e in session.proctor_events if e.kind == PHOTO_KIND]
    return sorted(events, key=lambda e: _aware(e.occurred_at or e.created_at))


def _store_voice(db: AsyncSession, session: VivaSession, voice: VoiceResult) -> Dict[str, Any]:
    turns = {t.turn_number: t for t in session.turns}

    def add(kind: str, turn_number: int, detail: Dict[str, Any], duration_ms: Optional[int] = None) -> None:
        asked_at = _aware(turns[turn_number].created_at)
        db.add(
            ProctorEvent(
                session_id=session.id,
                kind=kind,
                severity=severity_for(kind, duration_ms),
                offset_ms=server_offset_ms(session, asked_at),
                duration_ms=duration_ms,
                detail=detail,
                occurred_at=asked_at,
                turn_number=turn_number,
            )
        )

    for n in voice.different:
        add("voice_change", n, {"similarity": voice.similarity[n]})
    for n, stretches in voice.second_voice.items():
        total = sum(end - start for start, end in stretches)
        add("second_voice", n, {"from_s": stretches[0][0], "to_s": stretches[0][1]}, round(total * 1000))
    return {
        "compared": voice.compared,
        "too_short": voice.too_short,
        "different": voice.different,
        "second_voice": sorted(voice.second_voice),
        "similarity": {str(n): s for n, s in voice.similarity.items()},
    }


async def _store_photos(db: AsyncSession, session: VivaSession, faces: FaceResult) -> Dict[str, Any]:
    ended_at = datetime.fromisoformat((session.identity_checks or {})["ended_at"])
    received: List[ProctorEvent] = []
    unanswered: List[ProctorEvent] = []
    problems = 0
    for event in _photo_events(session):
        status = (event.detail or {}).get("status")
        if status == "requested" and is_awaited(event, ended_at):
            await db.delete(event)  # the viva ended before the answer was due
        elif status in ("requested", "unanswered"):
            # Still "requested" means the connection dropped while the answer was awaited.
            event.detail, event.severity = {"status": "unanswered"}, "low"
            unanswered.append(event)
        elif event.id in faces.faces:
            received.append(event)
            problem = _photo_problem(event.id, faces)
            detail: Dict[str, Any] = {"status": "received", "faces": faces.faces[event.id] or 0}
            if event.id in faces.similarity:
                detail["similarity"] = faces.similarity[event.id]
            if problem:
                problems += 1
                detail["problem"] = problem
                event.severity = _PHOTO_SEVERITY[problem]
            elif event.id == faces.reference:
                detail["reference"] = True
            elif event.snapshot_path:
                # Nothing wrong with it and not needed to recognise the student: don't keep it.
                (settings.PROCTORING_STORAGE_PATH / event.snapshot_path).unlink(missing_ok=True)
                event.snapshot_path = None
            event.detail = detail

    asked = len(received) + len(unanswered)
    if len(unanswered) >= 2 and len(unanswered) * 2 >= asked:
        # One missed picture is a slow network; most of them missing is worth a look.
        for event in unanswered:
            event.severity = "medium"
    return {
        "requested": asked,
        "received": len(received),
        "compared": len(faces.similarity),
        "problems": problems,
        "reference_event_id": faces.reference,
    }


_one_at_a_time: Optional[asyncio.Lock] = None
_lock_loop: Optional[asyncio.AbstractEventLoop] = None


def _queue_lock() -> asyncio.Lock:
    """One comparison at a time, so a class finishing together doesn't slow the vivas still running."""
    global _one_at_a_time, _lock_loop
    loop = asyncio.get_running_loop()
    if _one_at_a_time is None or _lock_loop is not loop:
        _one_at_a_time, _lock_loop = asyncio.Lock(), loop
    return _one_at_a_time


async def run_checks(session_id: str, session_factory: Any) -> None:
    """Compare one finished viva's recordings and photos, and record what was found."""
    async with _queue_lock():
        try:
            async with session_factory() as db:
                session = await _load(db, session_id)
                if session is None or status_of(session) != "pending":
                    return
                evidence = Evidence(
                    [
                        (t.turn_number, t.student_audio_path)
                        for t in sorted(session.turns, key=lambda t: t.turn_number)
                        if t.student_audio_path
                    ],
                    [
                        (e.id, settings.PROCTORING_STORAGE_PATH / e.snapshot_path)
                        for e in _photo_events(session)
                        if e.snapshot_path
                    ],
                )
            # No database session is held while the networks run.
            voice, faces = await asyncio.to_thread(compare, evidence)
            async with session_factory() as db:
                session = await _load(db, session_id)
                if session is None or status_of(session) != "pending":
                    return  # deleted meanwhile
                results = {"voice": _store_voice(db, session, voice), "photos": await _store_photos(db, session, faces)}
                session.identity_checks = {"status": "done", **results}
                await db.flush()
                await refresh_summary(db, session)
                await db.commit()
        except Exception as e:
            logger.exception(f"Voice and photo checks failed for session {session_id}: {e}")
            async with session_factory() as db:
                session = await _load(db, session_id)
                if session is not None and status_of(session) == "pending":
                    session.identity_checks = {"status": "failed"}
                    await db.commit()


def begin_checks(session: VivaSession) -> bool:
    """The viva has ended: queue the comparison. Does not commit; call schedule() once it is committed."""
    if status_of(session) != "on":
        return False
    session.identity_checks = {"status": "pending", "ended_at": datetime.now(timezone.utc).isoformat()}
    return True


def schedule(session_id: str, session_factory: Any = None) -> None:
    from app.core.database import async_session_factory

    task = asyncio.get_running_loop().create_task(run_checks(session_id, session_factory or async_session_factory))
    _background.add(task)
    task.add_done_callback(_background.discard)


async def resume_pending(session_factory: Any) -> None:
    """At startup: finish comparisons that a restart interrupted."""
    async with session_factory() as db:
        rows = (
            await db.execute(
                select(VivaSession.id, VivaSession.identity_checks).where(
                    VivaSession.status == SessionStatus.COMPLETED, VivaSession.identity_checks.is_not(None)
                )
            )
        ).all()
    for session_id, checks in rows:
        if (checks or {}).get("status") == "pending":
            schedule(session_id, session_factory)
