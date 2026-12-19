"""Whether proctoring was actually running, as far as the server can tell.

Detection happens in the student's browser, so the server cannot see behaviour directly. What it can
see is whether the browser keeps reporting. Every ~15 s the browser sends a heartbeat over the viva's
WebSocket (camera on, face detector loaded, tab visible, frames analysed). From those the server keeps:

- coverage: the share of the viva, from the first question to the end, during which healthy
  heartbeats kept arriving. A browser that stops reporting, or blocks proctoring, now shows up as
  low coverage instead of looking like a clean viva.
- unmonitored stretches: recorded by the server as `unmonitored` events, which a student cannot
  suppress, with the reason (no signal, camera off, detector off, tab hidden, page reloaded).
- a clock anchor, to place browser-reported events on the server's timeline and against the
  question that was open.

Heartbeats are measured with the browser's own monotonic clock (performance.now). Timing them by
arrival would be wrong: the WebSocket handler processes one message at a time, so heartbeats sent
while an answer is graded arrive in a burst afterwards. The server bounds the claimed clock by real
time (it can never claim more than has passed since the viva was created), and judges the end of the
viva and required-mode freshness by its own clock.

Limit (documented in docs/security.md): a student who writes a script to forge healthy heartbeats can
still fake coverage. Phase 1 closes passive suppression (blocking requests, disabling the script,
switching the camera off); server-verified checks are Phase 2.

Required mode (opt-in per subject) uses the same signal: a new question is only handed out while a
healthy heartbeat is recent. It never blocks an answer that is already being given, nor the end of a viva.
"""

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.models.proctoring import ProctorEvent
from app.models.session import VivaSession
from app.models.turn import Turn
from app.schemas.proctoring import ProctorHeartbeat
from app.services.proctoring import severity_for, summarize

HEARTBEAT_INTERVAL_MS = 15_000  # the browser's cadence (lib/proctor/session.ts)
# Two missed heartbeats and a bit: longer than this between healthy heartbeats is a gap.
MAX_HEARTBEAT_GAP_MS = 40_000
# Heartbeats closer together than this (by the browser's clock) are ignored, so they can't be used
# to inflate counters; a legitimate browser sends one every 15 s, or one early when asked.
MIN_HEARTBEAT_SPACING_MS = 4_000
MAX_FRAMES_PER_SECOND = 6  # the browser analyses 4 a second
CLOCK_TOLERANCE = timedelta(seconds=5)
# Shorter unmonitored stretches only count toward coverage; they don't get their own timeline entry.
MIN_GAP_EVENT_MS = 10_000
# Required mode: a healthy heartbeat at most this old lets the next question start.
REQUIRED_FRESHNESS = timedelta(seconds=40)

# Coverage levels. Advisory: they decide which vivas are listed for review, nothing else.
COVERAGE_FULL = 0.75
COVERAGE_PARTIAL = 0.25
FACE_VISIBLE_MIN = 0.8
FACE_FRAMES_MIN_SAMPLE = 40

PROCTORED_MODES = ("advisory", "required")


def _aware(dt: datetime) -> datetime:
    """SQLite returns naive datetimes; they are stored in UTC."""
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _ms(delta: timedelta) -> int:
    return int(delta.total_seconds() * 1000)


def _parse(value: Optional[str]) -> Optional[datetime]:
    return _aware(datetime.fromisoformat(value)) if value else None


def is_proctored(session: VivaSession) -> bool:
    return session.proctoring_mode in PROCTORED_MODES


def health_problem(hb: ProctorHeartbeat, frames: int) -> Optional[str]:
    """Why this heartbeat does not show working proctoring, or None if it does."""
    if not hb.camera:
        return "camera_off"
    if not hb.detector:
        return "detector_off"
    if not hb.visible:
        return "tab_hidden"
    if frames <= 0:
        return "no_frames"
    return None


def _gap_event(session: VivaSession, stats: Dict[str, Any], start: datetime, end: datetime, reason: str):
    duration = _ms(end - start)
    if duration < MIN_GAP_EVENT_MS:
        return None
    anchor = _parse(stats.get("anchor"))
    return ProctorEvent(
        session_id=session.id,
        kind="unmonitored",
        severity=severity_for("unmonitored", duration),
        offset_ms=max(0, _ms(start - anchor)) if anchor else 0,
        duration_ms=duration,
        detail={"reason": reason},
        occurred_at=start,
    )


def record_heartbeat(
    session: VivaSession, hb: ProctorHeartbeat, now: datetime, window_start: Optional[datetime]
) -> List[ProctorEvent]:
    """Fold one heartbeat into the session's monitoring state. Returns unmonitored stretches that just ended.

    `window_start` is when the first question was asked (None before that): coverage and gaps only
    count from there, so time spent loading the face model before the viva begins is not held against anyone.
    """
    stats: Dict[str, Any] = dict(session.proctoring_stats or {})
    if stats.get("ended_at") or not is_proctored(session):
        return []

    created = _aware(session.created_at) if session.created_at else now
    if now - timedelta(milliseconds=hb.offset_ms) < created - CLOCK_TOLERANCE:
        # Claims proctoring has run longer than the viva has existed: not believable, ignore it.
        stats["rejected_heartbeats"] = stats.get("rejected_heartbeats", 0) + 1
        session.proctoring_stats = stats
        return []

    events: List[ProctorEvent] = []
    if hb.run != stats.get("run"):
        # First heartbeat, or the page was reloaded (its clock restarted). Time in between is unmonitored.
        if stats.get("run") is not None and window_start and not stats.get("gap_since"):
            last_seen = _aware(session.proctoring_heartbeat_at) if session.proctoring_heartbeat_at else now
            stats["gap_since"] = max(last_seen, window_start).isoformat()
            stats["gap_reason"] = "reloaded"
        stats.update(run=hb.run, anchor=(now - timedelta(milliseconds=hb.offset_ms)).isoformat())
        prev_offset: Optional[int] = None
    else:
        prev_offset = stats.get("last_offset")
        if prev_offset is not None and hb.offset_ms - prev_offset < MIN_HEARTBEAT_SPACING_MS:
            return []  # too soon (or going backwards): ignored, state unchanged
        # Network and server delays only make a heartbeat look late, so the earliest estimate is the best.
        implied = now - timedelta(milliseconds=hb.offset_ms)
        current = _parse(stats.get("anchor"))
        if current is None or implied < current:
            stats["anchor"] = implied.isoformat()
    anchor = _parse(stats["anchor"])
    if anchor is None:  # set in both branches above
        return []

    delta = hb.offset_ms - prev_offset if prev_offset is not None else None
    frame_cap = ((delta or HEARTBEAT_INTERVAL_MS) * MAX_FRAMES_PER_SECOND) // 1000
    frames = min(hb.frames, frame_cap)
    face_frames = min(hb.face_frames, frames)
    problem = health_problem(hb, frames)
    interval_end = anchor + timedelta(milliseconds=hb.offset_ms)
    interval_start = anchor + timedelta(milliseconds=prev_offset) if prev_offset is not None else interval_end

    covered = delta is not None and delta <= MAX_HEARTBEAT_GAP_MS and problem is None
    if covered:
        if window_start:
            start = max(interval_start, window_start)
            if interval_end > start:
                stats["covered_ms"] = stats.get("covered_ms", 0) + _ms(interval_end - start)
        gap_since = _parse(stats.pop("gap_since", None))
        reason = stats.pop("gap_reason", "no_signal")
        if gap_since:
            event = _gap_event(session, stats, gap_since, interval_start, reason)
            if event:
                events.append(event)
    elif window_start and not stats.get("gap_since") and (problem is not None or delta is not None):
        # Not covered: either proctoring isn't working, or heartbeats stopped for too long. (A healthy
        # first heartbeat of a page load just starts the clock; it opens nothing.)
        stats["gap_since"] = max(interval_start, window_start).isoformat()
        stats["gap_reason"] = problem or "no_signal"

    stats["last_offset"] = hb.offset_ms
    stats["heartbeats"] = stats.get("heartbeats", 0) + 1
    stats["frames"] = stats.get("frames", 0) + frames
    stats["face_frames"] = stats.get("face_frames", 0) + face_frames
    session.proctoring_stats = stats  # a new dict, so SQLAlchemy sees the change
    session.proctoring_heartbeat_at = now
    if problem is None:
        session.proctoring_healthy_at = now
    if session.proctoring_started_at is None:
        session.proctoring_started_at = now
    return events


def close_monitoring(session: VivaSession, now: datetime, window_start: Optional[datetime]) -> List[ProctorEvent]:
    """The viva has ended: close any open unmonitored stretch and fix the coverage window."""
    stats: Dict[str, Any] = dict(session.proctoring_stats or {})
    if stats.get("ended_at") or not is_proctored(session):
        return []
    events: List[ProctorEvent] = []
    if window_start:
        last = _aware(session.proctoring_heartbeat_at) if session.proctoring_heartbeat_at else None
        gap_since = _parse(stats.pop("gap_since", None))
        reason = stats.pop("gap_reason", "no_signal")
        if gap_since is None and (last is None or now - last > timedelta(milliseconds=MAX_HEARTBEAT_GAP_MS)):
            gap_since, reason = max(last or window_start, window_start), "no_signal"
        if gap_since:
            event = _gap_event(session, stats, gap_since, now, reason)
            if event:
                events.append(event)
        stats["window_ms"] = max(0, _ms(now - window_start))
    stats["ended_at"] = now.isoformat()
    session.proctoring_stats = stats
    return events


def server_time(session: VivaSession, offset_ms: int, now: datetime) -> datetime:
    """Server-clock estimate of a browser-reported moment (receive time if no heartbeat has set the clock yet)."""
    anchor = _parse((session.proctoring_stats or {}).get("anchor"))
    if anchor is None:
        return now
    return min(anchor + timedelta(milliseconds=offset_ms), now)


def server_offset_ms(session: VivaSession, when: datetime) -> int:
    """The other way round: a server-clock moment as an offset on the proctoring clock."""
    anchor = _parse((session.proctoring_stats or {}).get("anchor"))
    return max(0, _ms(when - anchor)) if anchor else 0


def turn_at(turns: Sequence[Turn], when: datetime) -> Optional[int]:
    """The question that was open at `when` (None before the first question)."""
    current = None
    for t in sorted(turns, key=lambda t: t.turn_number):
        if t.created_at and _aware(t.created_at) <= when:
            current = t.turn_number
    return current


def window_start_of(turns: Iterable[Turn]) -> Optional[datetime]:
    times = [_aware(t.created_at) for t in turns if t.created_at]
    return min(times) if times else None


def coverage_of(session: VivaSession, window_start: Optional[datetime], now: datetime) -> Optional[float]:
    if not is_proctored(session) or window_start is None:
        return None
    stats = session.proctoring_stats or {}
    window_ms = stats.get("window_ms") if stats.get("ended_at") else max(0, _ms(now - window_start))
    if not window_ms:
        return None
    return round(min(1.0, stats.get("covered_ms", 0) / window_ms), 3)


def coverage_level(mode: Optional[str], started_at: Optional[datetime], coverage: Optional[float]) -> Optional[str]:
    """full | partial | none for proctored vivas; None when not applicable (proctoring off, or older vivas)."""
    if mode not in PROCTORED_MODES:
        return None
    if started_at is None:
        return "none"
    if coverage is None:
        return None  # the viva hasn't started its first question yet
    if coverage >= COVERAGE_FULL:
        return "full"
    return "partial" if coverage >= COVERAGE_PARTIAL else "none"


def coverage_text(session: VivaSession) -> str:
    """One line for exports: "92% (full)", "Proctoring off", or "Not proctored"."""
    if session.proctoring_mode == "off":
        return "Proctoring off"
    level = coverage_level(session.proctoring_mode, session.proctoring_started_at, session.proctoring_coverage)
    if session.proctoring_coverage is None:
        return "Not proctored" if level == "none" else "Not measured"
    return f"{round(session.proctoring_coverage * 100)}% ({level})"


def face_visible_share(session: VivaSession) -> Optional[float]:
    stats = session.proctoring_stats or {}
    frames = stats.get("frames", 0)
    if frames < FACE_FRAMES_MIN_SAMPLE:
        return None
    return round(stats.get("face_frames", 0) / frames, 3)


async def refresh_summary(db: AsyncSession, session: VivaSession, now: Optional[datetime] = None) -> None:
    """Recompute concern, coverage and reasons from everything recorded so far."""
    now = now or datetime.now(timezone.utc)
    events = (await db.execute(select(ProctorEvent).where(ProctorEvent.session_id == session.id))).scalars().all()
    turns = (await db.execute(select(Turn).where(Turn.session_id == session.id))).scalars().all()
    stats = session.proctoring_stats or {}

    concern, reasons = summarize(events, dropped=stats.get("dropped_events", 0))
    coverage = coverage_of(session, window_start_of(turns), now)
    lead: List[str] = []
    if coverage is not None and coverage < COVERAGE_FULL:
        lead.append(f"Proctoring was confirmed running for {round(coverage * 100)}% of the viva")
    face = face_visible_share(session)
    if face is not None and face < FACE_VISIBLE_MIN:
        lead.append(f"One face was visible in {round(face * 100)}% of the camera frames checked")
    session.proctoring_concern = concern
    session.proctoring_reasons = lead + reasons
    session.proctoring_coverage = coverage


async def load_for_monitoring(db: AsyncSession, session_id: str) -> Optional[VivaSession]:
    return (
        await db.execute(
            select(VivaSession).where(VivaSession.id == session_id).options(selectinload(VivaSession.turns))
        )
    ).scalar_one_or_none()


def _place(events: List[ProctorEvent], turns: Sequence[Turn]) -> None:
    for e in events:
        if e.occurred_at is not None:
            e.turn_number = turn_at(turns, e.occurred_at)


async def handle_heartbeat(db: AsyncSession, session_id: str, hb: ProctorHeartbeat) -> None:
    """WebSocket heartbeat: update monitoring state and store any unmonitored stretch that just ended."""
    session = await load_for_monitoring(db, session_id)
    if session is None or not is_proctored(session):
        return
    now = datetime.now(timezone.utc)
    events = record_heartbeat(session, hb, now, window_start_of(session.turns))
    if events:
        _place(events, session.turns)
        db.add_all(events)
        await db.flush()
        await refresh_summary(db, session, now)
    await db.commit()


async def finish_proctoring(db: AsyncSession, session: VivaSession) -> None:
    """Called when a viva is finalized (session.turns must be loaded). Does not commit."""
    if not is_proctored(session):
        return
    now = datetime.now(timezone.utc)
    events = close_monitoring(session, now, window_start_of(session.turns))
    if events:
        _place(events, session.turns)
        db.add_all(events)
    await db.flush()
    await refresh_summary(db, session, now)


async def holds_next_question(db: AsyncSession, session_id: str) -> bool:
    """Required mode: True when the next question must wait for proctoring to report as working.

    Never holds back the end of a viva: once every question is answered, it may finish.
    """
    session = await load_for_monitoring(db, session_id)
    if session is None or session.proctoring_mode != "required":
        return False
    healthy_at = _aware(session.proctoring_healthy_at) if session.proctoring_healthy_at else None
    if healthy_at and datetime.now(timezone.utc) - healthy_at <= REQUIRED_FRESHNESS:
        return False
    answered = all(t.transcript is not None and t.score_0_10 is not None for t in session.turns)
    if answered and len(session.turns) >= settings.MAX_QUESTIONS:
        return False
    return True
