"""Proctoring coverage (Phase 1): heartbeats, unmonitored stretches, per-kind limits, modes and required mode."""

from datetime import datetime, timedelta, timezone
from typing import AsyncGenerator

import pytest
from httpx import AsyncClient
from starlette.testclient import TestClient

import app.ws.session_handler as ws_handler
from app.core.database import get_db
from app.core.security import create_access_token
from app.main import app
from app.models.session import SessionStatus, VivaSession
from app.models.subject import Subject
from app.models.turn import Turn
from app.models.user import User
from app.schemas.proctoring import ProctorHeartbeat
from app.services.proctoring import severity_for, summarize
from app.services.proctoring_monitor import (
    close_monitoring,
    coverage_level,
    coverage_of,
    record_heartbeat,
)
from tests.conftest import route_background_grading, test_async_session, wait_for_background_grading
from tests.test_websocket import _ticket

T0 = datetime(2026, 12, 18, 10, 0, tzinfo=timezone.utc)


def _auth(user: User) -> dict:
    return {"Authorization": f"Bearer {create_access_token(subject=user.id, role=user.role.value)}"}


def _hb(offset_ms: int, run: str = "r1", **health) -> ProctorHeartbeat:
    fields = {"camera": True, "detector": True, "visible": True, "frames": 60, "face_frames": 60, **health}
    return ProctorHeartbeat(run=run, offset_ms=offset_ms, **fields)


def _session(mode: str = "advisory") -> VivaSession:
    return VivaSession(id="s1", proctoring_mode=mode, created_at=T0 - timedelta(seconds=10))


def _at(seconds: float) -> datetime:
    return T0 + timedelta(seconds=seconds)


# --------------------------------------------------------------------------- heartbeats and coverage


def test_healthy_heartbeats_cover_the_viva() -> None:
    s = _session()
    for i in range(5):
        assert record_heartbeat(s, _hb(1_000 + i * 15_000), _at(i * 15), window_start=T0) == []
    assert s.proctoring_stats["covered_ms"] == 60_000
    assert s.proctoring_started_at == T0 and s.proctoring_healthy_at == _at(60)
    assert coverage_of(s, T0, _at(60)) == 1.0


def test_heartbeats_processed_late_in_a_burst_still_count() -> None:
    """The handler grades an answer before reading the next message, so heartbeats can queue up."""
    s = _session()
    record_heartbeat(s, _hb(1_000), _at(0), window_start=T0)
    # Sent at 15 s intervals, processed together 75 s in
    for n, offset in enumerate((16_000, 31_000, 46_000, 61_000)):
        assert record_heartbeat(s, _hb(offset), _at(75 + n * 0.05), window_start=T0) == []
    assert s.proctoring_stats["covered_ms"] == 60_000
    assert "gap_since" not in s.proctoring_stats


def test_missing_heartbeats_become_an_unmonitored_stretch() -> None:
    s = _session()
    record_heartbeat(s, _hb(1_000), _at(0), window_start=T0)
    assert record_heartbeat(s, _hb(61_000), _at(60), window_start=T0) == []  # 60 s of silence
    [gap] = record_heartbeat(s, _hb(76_000), _at(75), window_start=T0)  # healthy again: the gap closes
    assert gap.kind == "unmonitored" and gap.detail == {"reason": "no_signal"}
    assert gap.duration_ms == 60_000 and gap.severity == "high" and gap.occurred_at == T0
    assert s.proctoring_stats["covered_ms"] == 15_000


def test_camera_off_is_unmonitored_even_while_heartbeats_arrive() -> None:
    s = _session()
    record_heartbeat(s, _hb(1_000), _at(0), window_start=T0)
    record_heartbeat(s, _hb(16_000, camera=False, frames=0, face_frames=0), _at(15), window_start=T0)
    assert s.proctoring_healthy_at == T0
    [gap] = record_heartbeat(s, _hb(31_000), _at(30), window_start=T0)
    assert gap.detail == {"reason": "camera_off"} and gap.duration_ms == 15_000 and gap.severity == "medium"


@pytest.mark.parametrize(
    ("health", "reason"),
    [
        ({"detector": False}, "detector_off"),
        ({"visible": False}, "tab_hidden"),
        ({"frames": 0, "face_frames": 0}, "no_frames"),
    ],
)
def test_unhealthy_reasons(health: dict, reason: str) -> None:
    s = _session()
    record_heartbeat(s, _hb(1_000), _at(0), window_start=T0)
    record_heartbeat(s, _hb(16_000, **health), _at(15), window_start=T0)
    [gap] = record_heartbeat(s, _hb(31_000), _at(30), window_start=T0)
    assert gap.detail == {"reason": reason}


def test_page_reload_is_an_unmonitored_stretch() -> None:
    s = _session()
    record_heartbeat(s, _hb(1_000), _at(0), window_start=T0)
    record_heartbeat(s, _hb(16_000), _at(15), window_start=T0)
    record_heartbeat(s, _hb(500, run="r2"), _at(40), window_start=T0)  # new page: its clock restarted
    [gap] = record_heartbeat(s, _hb(15_500, run="r2"), _at(55), window_start=T0)
    assert gap.detail == {"reason": "reloaded"} and gap.duration_ms == 25_000
    assert s.proctoring_stats["covered_ms"] == 30_000


def test_a_clock_ahead_of_real_time_is_rejected() -> None:
    s = _session()
    assert record_heartbeat(s, _hb(3_600_000), _at(0), window_start=T0) == []
    assert s.proctoring_stats == {"rejected_heartbeats": 1}
    assert s.proctoring_heartbeat_at is None and s.proctoring_started_at is None


def test_heartbeats_too_close_together_are_ignored_and_frames_are_capped() -> None:
    s = _session()
    record_heartbeat(s, _hb(1_000), _at(0), window_start=T0)
    record_heartbeat(s, _hb(2_000), _at(1), window_start=T0)  # 1 s later: ignored
    assert s.proctoring_stats["heartbeats"] == 1
    record_heartbeat(s, _hb(16_000, frames=10_000, face_frames=10_000), _at(15), window_start=T0)
    assert s.proctoring_stats["frames"] == 60 + 90  # at most 6 frames a second


def test_nothing_counts_before_the_first_question() -> None:
    s = _session()
    record_heartbeat(s, _hb(1_000, detector=False), _at(0), window_start=None)
    record_heartbeat(s, _hb(16_000, detector=False), _at(15), window_start=None)
    assert s.proctoring_stats.get("covered_ms", 0) == 0 and "gap_since" not in s.proctoring_stats
    # The first question is asked at 20 s; coverage counts only from there
    record_heartbeat(s, _hb(31_000), _at(30), window_start=_at(20))
    assert s.proctoring_stats["covered_ms"] == 10_000


def test_proctoring_off_records_nothing() -> None:
    s = _session("off")
    assert record_heartbeat(s, _hb(1_000), _at(0), window_start=T0) == []
    assert s.proctoring_stats is None and coverage_of(s, T0, _at(60)) is None


def test_end_of_viva_closes_the_record() -> None:
    s = _session()
    record_heartbeat(s, _hb(1_000), _at(0), window_start=T0)
    record_heartbeat(s, _hb(16_000), _at(15), window_start=T0)
    [gap] = close_monitoring(s, _at(120), window_start=T0)  # nothing for the last 105 s
    assert gap.duration_ms == 105_000 and gap.detail == {"reason": "no_signal"}
    assert s.proctoring_stats["window_ms"] == 120_000
    assert coverage_of(s, T0, _at(500)) == 0.125  # the window is fixed once the viva has ended
    # Closing twice (or a heartbeat after the end) changes nothing
    assert close_monitoring(s, _at(200), window_start=T0) == []
    assert record_heartbeat(s, _hb(200_000), _at(200), window_start=T0) == []


def test_end_of_viva_with_no_heartbeat_at_all() -> None:
    s = _session()
    [gap] = close_monitoring(s, _at(300), window_start=T0)
    assert gap.duration_ms == 300_000 and coverage_of(s, T0, _at(300)) == 0.0


@pytest.mark.parametrize(
    ("mode", "started", "coverage", "level"),
    [
        ("advisory", T0, 0.9, "full"),
        ("required", T0, 0.75, "full"),
        ("advisory", T0, 0.5, "partial"),
        ("advisory", T0, 0.1, "none"),
        ("advisory", None, None, "none"),  # proctoring never started: incomplete, not clean
        ("advisory", T0, None, None),  # no question asked yet
        ("off", T0, 0.9, None),
        (None, None, None, None),  # vivas from before modes existed
    ],
)
def test_coverage_levels(mode, started, coverage, level) -> None:
    assert coverage_level(mode, started, coverage) == level


# --------------------------------------------------------------------------- scoring


class _E:
    def __init__(self, kind: str, duration_ms: int | None = None, detail: dict | None = None):
        self.kind, self.duration_ms, self.detail = kind, duration_ms, detail
        self.severity = severity_for(kind, duration_ms)


def test_dropped_events_and_a_missing_detector_are_never_silent() -> None:
    assert summarize([_E("started")], dropped=12) == (
        "medium",
        ["12 proctoring events were over the limit and not stored"],
    )
    concern, reasons = summarize([_E("started", detail={"camera": True, "detector": False})])
    assert concern == "none"
    assert reasons == ["Face detection could not run on this device, so the camera was not checked"]


def test_unmonitored_stretches_feed_coverage_not_the_concern_level() -> None:
    concern, reasons = summarize([_E("started"), _E("unmonitored", 90_000)])
    assert concern == "none"
    assert reasons == ["Proctoring stopped reporting once (1 min 30 s in total)"]


# --------------------------------------------------------------------------- API


async def _viva(db, teacher: User, student: User, mode: str = "advisory") -> VivaSession:
    subject = Subject(name="Networks", code=f"NW{datetime.now().microsecond}", teacher_id=teacher.id)
    db.add(subject)
    await db.flush()
    session = VivaSession(
        student_id=student.id,
        subject_id=subject.id,
        status=SessionStatus.IN_PROGRESS,
        recording_consent=True,
        proctoring_mode=mode,
    )
    db.add(session)
    await db.commit()
    await db.refresh(session)
    return session


def _events_url(session: VivaSession, suffix: str = "/events") -> str:
    return f"/api/v1/sessions/{session.id}/proctoring{suffix}"


async def test_subject_mode_is_set_by_teachers_and_copied_to_each_viva(
    client: AsyncClient, teacher_user: User, student_user: User
) -> None:
    t = _auth(teacher_user)
    made = await client.post("/api/v1/subjects", json={"name": "Compilers", "code": "CS402"}, headers=t)
    assert made.json()["proctoring_mode"] == "advisory"  # opt-in: required is never the default
    subject_id = made.json()["id"]
    bad = await client.put(f"/api/v1/subjects/{subject_id}", json={"proctoring_mode": "strict"}, headers=t)
    assert bad.status_code == 422
    ok = await client.put(f"/api/v1/subjects/{subject_id}", json={"proctoring_mode": "required"}, headers=t)
    assert ok.json()["proctoring_mode"] == "required"

    viva = await client.post("/api/v1/sessions", json={"subject_id": subject_id}, headers=_auth(student_user))
    assert viva.status_code == 201
    # Teacher sees the mode; the student's own view hides it with the rest of the proctoring summary
    as_teacher = (await client.get(f"/api/v1/sessions/{viva.json()['id']}", headers=t)).json()
    assert as_teacher["proctoring_mode"] == "required" and as_teacher["proctoring_coverage_level"] == "none"
    as_student = (await client.get(f"/api/v1/sessions/{viva.json()['id']}", headers=_auth(student_user))).json()
    assert as_student["proctoring_mode"] is None and as_student["proctoring_coverage_level"] is None
    assert as_student["proctoring_coverage"] is None

    # Changing the subject later doesn't rewrite vivas already taken
    await client.put(f"/api/v1/subjects/{subject_id}", json={"proctoring_mode": "off"}, headers=t)
    assert (await client.get(f"/api/v1/sessions/{viva.json()['id']}", headers=t)).json()[
        "proctoring_mode"
    ] == "required"


async def test_no_events_are_taken_when_proctoring_is_off(
    client: AsyncClient, db_session, teacher_user: User, student_user: User
) -> None:
    session = await _viva(db_session, teacher_user, student_user, mode="off")
    resp = await client.post(
        _events_url(session), json={"events": [{"kind": "started", "offset_ms": 0}]}, headers=_auth(student_user)
    )
    assert resp.status_code == 409


async def test_clients_cannot_report_server_events(
    client: AsyncClient, db_session, teacher_user: User, student_user: User
) -> None:
    session = await _viva(db_session, teacher_user, student_user)
    body = {"events": [{"kind": "unmonitored", "offset_ms": 0, "duration_ms": 1}]}
    assert (await client.post(_events_url(session), json=body, headers=_auth(student_user))).status_code == 422


async def test_flooding_the_limit_is_flagged_and_cannot_hide_later_events(
    client: AsyncClient, db_session, teacher_user: User, student_user: User
) -> None:
    session = await _viva(db_session, teacher_user, student_user)
    s = _auth(student_user)
    flood = {"events": [{"kind": "started", "offset_ms": 0}] * 25}
    assert (await client.post(_events_url(session), json=flood, headers=s)).json() == {"accepted": 5}
    report = (await client.get(_events_url(session, ""), headers=_auth(teacher_user))).json()
    assert report["concern"] == "medium"
    assert "20 proctoring events were over the limit and not stored" in report["reasons"]

    real = {"events": [{"kind": "multiple_faces", "offset_ms": 9_000, "duration_ms": 3_000}]}
    assert (await client.post(_events_url(session), json=real, headers=s)).json() == {"accepted": 1}
    report = (await client.get(_events_url(session, ""), headers=_auth(teacher_user))).json()
    assert report["concern"] == "high" and report["events"][-1]["kind"] == "multiple_faces"


async def test_events_are_placed_on_the_server_clock_and_against_the_open_question(
    client: AsyncClient, db_session, teacher_user: User, student_user: User
) -> None:
    session = await _viva(db_session, teacher_user, student_user)
    now = datetime.now(timezone.utc)
    for n, ago in ((1, 100), (2, 30)):
        db_session.add(
            Turn(
                session_id=session.id,
                turn_number=n,
                question_text=f"Q{n}",
                question_type="conceptual",
                topic="TCP",
                created_at=now - timedelta(seconds=ago),
            )
        )
    # A heartbeat 120 s ago set the clock: proctoring offset 0 was then
    session.proctoring_stats = {"run": "r1", "anchor": (now - timedelta(seconds=120)).isoformat(), "last_offset": 0}
    await db_session.commit()

    events = [
        {"kind": "window_blur", "offset_ms": 50_000, "duration_ms": 3_000},  # 70 s ago: question 1
        {"kind": "copy_paste", "offset_ms": 100_000},  # 20 s ago: question 2
        {"kind": "fullscreen_exit", "offset_ms": 5_000},  # before the first question
    ]
    resp = await client.post(_events_url(session), json={"events": events}, headers=_auth(student_user))
    assert resp.json() == {"accepted": 3}
    url, auth = _events_url(session, ""), _auth(teacher_user)
    report = (await client.get(url, headers=auth)).json()
    placed = {e["kind"]: e["turn_number"] for e in report["events"]}
    assert placed == {"fullscreen_exit": None, "window_blur": 1, "copy_paste": 2}
    assert [e["kind"] for e in report["events"]] == ["fullscreen_exit", "window_blur", "copy_paste"]
    assert report["window_started_at"] is not None and report["mode"] == "advisory"

    # Read back from the database, every time still says it is UTC (a browser reads a bare one as local time)
    db_session.expire_all()
    report = (await client.get(url, headers=auth)).json()
    times = [report["window_started_at"], *(e["occurred_at"] for e in report["events"])]
    assert all(datetime.fromisoformat(t).tzinfo for t in times)


async def test_csv_export_carries_the_coverage(
    client: AsyncClient, db_session, teacher_user: User, student_user: User
) -> None:
    session = await _viva(db_session, teacher_user, student_user)
    session.proctoring_started_at = datetime.now(timezone.utc)
    session.proctoring_coverage = 0.42
    await db_session.commit()
    csv_text = (await client.get(f"/api/v1/reports/sessions/{session.id}/export/csv", headers=_auth(teacher_user))).text
    assert "Proctoring coverage (Advisory),42% (partial)" in csv_text

    off = await _viva(db_session, teacher_user, student_user, mode="off")
    csv_text = (await client.get(f"/api/v1/reports/sessions/{off.id}/export/csv", headers=_auth(teacher_user))).text
    assert "Proctoring concern (Advisory),Proctoring off" in csv_text


# --------------------------------------------------------------------------- WebSocket: required mode


def test_required_mode_holds_questions_until_proctoring_reports(
    student_user: User, teacher_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ws_handler, "async_session_factory", test_async_session)
    route_background_grading(monkeypatch, test_async_session)

    async def override_get_db() -> AsyncGenerator:
        async with test_async_session() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_db] = override_get_db
    teacher = {"Authorization": f"Bearer {create_access_token(subject=teacher_user.id, role='teacher')}"}
    student_token = create_access_token(subject=student_user.id, role=student_user.role.value)
    student = {"Authorization": f"Bearer {student_token}"}
    try:
        with TestClient(app) as client:
            subject_id = client.post(
                "/api/v1/subjects",
                headers=teacher,
                json={"name": "Security", "code": "CS499", "proctoring_mode": "required"},
            ).json()["id"]
            session_id = client.post("/api/v1/sessions", headers=student, json={"subject_id": subject_id}).json()["id"]
            client.post(f"/api/v1/sessions/{session_id}/consent", headers=student, json={"recording_consent": True})

            url = f"/api/v1/ws/sessions/{session_id}?ticket={_ticket(client, session_id, student_token)}"
            with client.websocket_connect(url) as ws:
                assert ws.receive_json()["type"] == "session_state"

                # No heartbeat yet: the first question waits
                ws.send_json({"type": "ready", "payload": {}})
                held = ws.receive_json()
                assert held["type"] == "error" and held["payload"]["code"] == "PROCTORING_REQUIRED"

                # A heartbeat with the camera off doesn't release it either; a malformed one is ignored
                ws.send_json({"type": "proctor_heartbeat", "payload": {"run": "r1"}})
                ws.send_json({"type": "proctor_heartbeat", "payload": _hb(1_000, camera=False).model_dump()})
                ws.send_json({"type": "ready", "payload": {}})
                assert ws.receive_json()["payload"]["code"] == "PROCTORING_REQUIRED"

                # Working proctoring: the question comes. (The viva was created moments ago, so the
                # browser's clock can't claim more than a few seconds.)
                ws.send_json({"type": "proctor_heartbeat", "payload": _hb(5_000).model_dump()})
                ws.send_json({"type": "ready", "payload": {}})
                assert ws.receive_json()["payload"]["state"] == "examiner_speaking"
                assert ws.receive_json()["type"] == "question"
                assert ws.receive_json()["payload"]["state"] == "listening"

                ws.send_json({"type": "end_session", "payload": {}})
                assert ws.receive_json()["type"] == "session_complete"

            # Coverage is worked out in the final report, written once background grading finishes.
            wait_for_background_grading()
            report = client.get(f"/api/v1/sessions/{session_id}/proctoring", headers=teacher).json()
            assert report["mode"] == "required" and report["started_at"] and report["window_started_at"]
            # One heartbeat after the first question isn't an interval of coverage yet
            assert report["coverage"] == 0.0 and report["coverage_level"] == "none"
            assert report["reasons"][0] == "Proctoring was confirmed running for 0% of the viva"
    finally:
        app.dependency_overrides.pop(get_db, None)
