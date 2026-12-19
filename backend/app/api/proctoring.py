"""Proctoring events: the student's browser reports them, teachers review them.

Face detection runs in the student's browser, so no video reaches the server: only events, and a
small JPEG snapshot at camera-flagged moments. The summary is advisory and teacher-only, like the
authenticity analysis; students see live warnings during the viva but never the summary.
"""

import asyncio
import base64
import binascii
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import ensure_session_access, get_current_user
from app.core.config import settings
from app.core.database import get_db
from app.models.proctoring import ProctorEvent
from app.models.session import SessionStatus, VivaSession
from app.models.turn import Turn
from app.models.user import User, UserRole
from app.schemas.proctoring import (
    MAX_SNAPSHOT_BYTES,
    ProctorBatchResult,
    ProctorEventBatch,
    ProctorEventOut,
    ProctoringReport,
    ProctorPhoto,
)
from app.services.identity_checks import is_awaited, status_of
from app.services.proctoring import SERVER_KINDS, SNAPSHOT_KINDS, severity_for
from app.services.proctoring_monitor import (
    coverage_level,
    face_visible_share,
    refresh_summary,
    server_time,
    turn_at,
    window_start_of,
)

router = APIRouter(prefix="/sessions", tags=["proctoring"])

MAX_EVENTS_PER_SESSION = 400
MAX_SNAPSHOTS_PER_SESSION = 40
# Per kind, so one kind can't fill the session's allowance and crowd out the rest. `started` is sent
# once per page load; a few reloads are normal, hundreds are an attempt to use up the limit.
KIND_LIMITS = {"started": 5}
DEFAULT_KIND_LIMIT = 80
# Events still queued in the browser when the viva ends may arrive a little later.
LATE_EVENT_GRACE = timedelta(minutes=10)
JPEG_MAGIC = b"\xff\xd8\xff"


async def _load_session(db: AsyncSession, session_id: str) -> VivaSession:
    session = (await db.execute(select(VivaSession).where(VivaSession.id == session_id))).scalar_one_or_none()
    if not session:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Session with id '{session_id}' not found")
    return session


def _aware(dt: datetime) -> datetime:
    """SQLite returns naive datetimes; they are stored in UTC."""
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _decode_snapshot(b64: str) -> bytes:
    try:
        data = base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Snapshot is not valid base64")
    if len(data) > MAX_SNAPSHOT_BYTES or not data.startswith(JPEG_MAGIC):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Snapshot must be a JPEG under 200 KB"
        )
    return data


def _write_file(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


@router.post("/{session_id}/proctoring/events", response_model=ProctorBatchResult)
async def record_proctor_events(
    session_id: str,
    batch: ProctorEventBatch,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> ProctorBatchResult:
    """Store events from the student's own viva. Only the student taking the viva may report them."""
    session = await _load_session(db, session_id)
    if current_user.role != UserRole.STUDENT or session.student_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Only the student taking this viva can report events"
        )
    if session.status == SessionStatus.CANCELLED or (
        session.status == SessionStatus.COMPLETED
        and datetime.now(timezone.utc) - _aware(session.updated_at) > LATE_EVENT_GRACE
    ):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This viva is no longer running")
    if session.proctoring_mode == "off":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Proctoring is off for this subject")

    # Decode every snapshot first so one malformed image rejects the batch before anything is stored.
    snapshots = [_decode_snapshot(e.snapshot_b64) if e.snapshot_b64 else None for e in batch.events]

    by_kind = dict(
        (
            await db.execute(
                select(ProctorEvent.kind, func.count(ProctorEvent.id))
                .where(ProctorEvent.session_id == session_id, ProctorEvent.kind.not_in(SERVER_KINDS))
                .group_by(ProctorEvent.kind)
            )
        ).all()
    )
    with_snapshot = (
        await db.execute(
            select(func.count(ProctorEvent.snapshot_path)).where(
                ProctorEvent.session_id == session_id, ProctorEvent.kind.not_in(SERVER_KINDS)
            )
        )
    ).scalar_one()
    stored = sum(by_kind.values())
    snapshot_room = max(0, MAX_SNAPSHOTS_PER_SESSION - with_snapshot)
    turns = (await db.execute(select(Turn).where(Turn.session_id == session_id))).scalars().all()
    now = datetime.now(timezone.utc)

    accepted = dropped = 0
    for event_in, image in zip(batch.events, snapshots):
        kind = event_in.kind
        if stored >= MAX_EVENTS_PER_SESSION or by_kind.get(kind, 0) >= KIND_LIMITS.get(kind, DEFAULT_KIND_LIMIT):
            dropped += 1
            continue
        occurred_at = server_time(session, event_in.offset_ms, now)
        event = ProctorEvent(
            session_id=session_id,
            kind=kind,
            severity=severity_for(kind, event_in.duration_ms),
            offset_ms=event_in.offset_ms,
            duration_ms=event_in.duration_ms,
            detail=event_in.detail,
            occurred_at=occurred_at,
            turn_number=turn_at(turns, occurred_at),
        )
        db.add(event)
        await db.flush()  # assigns the id used as the snapshot's file name
        if image is not None and kind in SNAPSHOT_KINDS and snapshot_room > 0:
            relative = f"{session_id}/{event.id}.jpg"
            await asyncio.to_thread(_write_file, settings.PROCTORING_STORAGE_PATH / relative, image)
            event.snapshot_path = relative
            snapshot_room -= 1
        if kind == "started" and session.proctoring_started_at is None:
            session.proctoring_started_at = now
        by_kind[kind] = by_kind.get(kind, 0) + 1
        stored += 1
        accepted += 1

    if dropped:
        # Not silent: going over the limit is itself something for the teacher to see.
        stats = dict(session.proctoring_stats or {})
        stats["dropped_events"] = stats.get("dropped_events", 0) + dropped
        session.proctoring_stats = stats
    if accepted or dropped:
        await db.flush()
        await refresh_summary(db, session, now)
        await db.flush()
    return ProctorBatchResult(accepted=accepted)


@router.post("/{session_id}/proctoring/photos/{request_id}", status_code=status.HTTP_204_NO_CONTENT)
async def answer_photo_request(
    session_id: str,
    request_id: str,
    photo: ProctorPhoto,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> None:
    """The camera picture the server asked for over the WebSocket. One answer per request, within seconds."""
    now = datetime.now(timezone.utc)
    session = await _load_session(db, session_id)
    if current_user.role != UserRole.STUDENT or session.student_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Only the student taking this viva can send photos"
        )
    event = (
        await db.execute(
            select(ProctorEvent).where(ProctorEvent.id == request_id, ProctorEvent.session_id == session_id)
        )
    ).scalar_one_or_none()
    if event is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No such photo request")
    if status_of(session) != "on" or not is_awaited(event, now):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This photo is no longer needed")
    image = _decode_snapshot(photo.image_b64)
    relative = f"{session_id}/{event.id}.jpg"
    await asyncio.to_thread(_write_file, settings.PROCTORING_STORAGE_PATH / relative, image)
    event.snapshot_path = relative
    event.detail = {"status": "received"}
    await db.flush()


async def _teacher_session(db: AsyncSession, user: User, session_id: str) -> VivaSession:
    session = await _load_session(db, session_id)
    if user.role == UserRole.STUDENT:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Proctoring results are for teachers")
    await ensure_session_access(db, user, session)
    return session


@router.get("/{session_id}/proctoring", response_model=ProctoringReport)
async def get_proctoring_report(
    session_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> ProctoringReport:
    """Advisory summary and event timeline for a viva (teacher who owns the subject, or admin)."""
    session = await _teacher_session(db, current_user, session_id)
    turns = (await db.execute(select(Turn).where(Turn.session_id == session_id))).scalars().all()
    events = (
        (
            await db.execute(
                select(ProctorEvent)
                .where(ProctorEvent.session_id == session_id)
                .order_by(ProctorEvent.occurred_at, ProctorEvent.offset_ms, ProctorEvent.created_at)
            )
        )
        .scalars()
        .all()
    )
    return ProctoringReport(
        session_id=session.id,
        mode=session.proctoring_mode,
        started_at=session.proctoring_started_at,
        window_started_at=window_start_of(turns),
        concern=session.proctoring_concern,
        coverage=session.proctoring_coverage,
        coverage_level=coverage_level(
            session.proctoring_mode, session.proctoring_started_at, session.proctoring_coverage
        ),
        face_visible=face_visible_share(session),
        identity_checks=session.identity_checks,
        reasons=session.proctoring_reasons or [],
        events=[
            ProctorEventOut.model_validate(e).model_copy(update={"has_snapshot": bool(e.snapshot_path)}) for e in events
        ],
    )


@router.get("/{session_id}/proctoring/events/{event_id}/snapshot")
async def get_proctor_snapshot(
    session_id: str,
    event_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> FileResponse:
    """The snapshot taken when an event was flagged."""
    await _teacher_session(db, current_user, session_id)
    event = (
        await db.execute(select(ProctorEvent).where(ProctorEvent.id == event_id, ProctorEvent.session_id == session_id))
    ).scalar_one_or_none()
    root = settings.PROCTORING_STORAGE_PATH.resolve()
    path = (root / event.snapshot_path).resolve() if event and event.snapshot_path else None
    if path is None or root not in path.parents or not path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No snapshot for this event")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, no-store"})
