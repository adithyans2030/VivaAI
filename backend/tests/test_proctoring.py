"""Proctoring: event upload by the student, advisory summary, teacher-only review, snapshots and retention."""

import base64
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.core.config import settings
from app.core.security import create_access_token, get_password_hash
from app.models.proctoring import ProctorEvent
from app.models.session import SessionStatus, VivaSession
from app.models.subject import Subject
from app.models.user import User, UserRole
from app.services import retention
from app.services.proctoring import severity_for, summarize
from tests.conftest import test_async_session

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
JPEG_B64 = base64.b64encode(JPEG).decode()


def _auth(user: User) -> dict:
    return {"Authorization": f"Bearer {create_access_token(subject=user.id, role=user.role.value)}"}


async def _viva(db, teacher: User, student: User, status: SessionStatus = SessionStatus.IN_PROGRESS) -> VivaSession:
    subject = Subject(name="Operating Systems", code=f"OS{datetime.now().microsecond}", teacher_id=teacher.id)
    db.add(subject)
    await db.flush()
    session = VivaSession(student_id=student.id, subject_id=subject.id, status=status, recording_consent=True)
    db.add(session)
    await db.commit()
    await db.refresh(session)
    return session


def _url(session: VivaSession, suffix: str = "/events") -> str:
    return f"/api/v1/sessions/{session.id}/proctoring{suffix}"


# --------------------------------------------------------------------------- rules


class _E:
    def __init__(self, kind: str, duration_ms: int | None = None):
        self.kind = kind
        self.duration_ms = duration_ms
        self.severity = severity_for(kind, duration_ms)


@pytest.mark.parametrize(
    ("kind", "duration", "expected"),
    [
        ("started", None, "none"),
        ("multiple_faces", 2_000, "high"),
        ("camera_unavailable", None, "high"),
        ("no_face", 6_000, "medium"),
        ("no_face", 31_000, "high"),
        ("tab_hidden", 1_000, "medium"),
        ("tab_hidden", 45_000, "high"),
        ("looking_away", 7_000, "low"),
        ("looking_away", 20_000, "medium"),
        ("window_blur", 3_000, "low"),
        ("fullscreen_exit", None, "low"),
        ("copy_paste", None, "low"),
        ("extended_display", None, "medium"),
    ],
)
def test_severity_rules(kind: str, duration, expected: str) -> None:
    assert severity_for(kind, duration) == expected


def test_summary_levels_and_reasons() -> None:
    assert summarize([_E("started")]) == ("none", [])
    assert summarize([_E("started"), _E("fullscreen_exit")]) == ("low", ["Left full screen once"])
    # Several small things add up to something worth a look
    assert summarize([_E("looking_away", 7_000)] * 4)[0] == "medium"
    assert summarize([_E("tab_hidden", 3_000)])[0] == "medium"
    concern, reasons = summarize(
        [_E("looking_away", 8_000), _E("multiple_faces", 4_000), _E("looking_away", 64_000), _E("extended_display")]
    )
    assert concern == "high"
    # Most serious first; durations are summed and readable
    assert reasons == [
        "Another person appeared in view once (4 s in total)",
        "A second screen was connected",
        "Looked away from the screen 2 times (1 min 12 s in total)",
    ]


# --------------------------------------------------------------------------- upload


async def test_student_reports_events_and_teacher_sees_summary(
    client: AsyncClient, db_session, teacher_user: User, student_user: User
) -> None:
    session = await _viva(db_session, teacher_user, student_user)
    batch = {
        "events": [
            {"kind": "started", "offset_ms": 0, "detail": {"camera": True, "fullscreen": True}},
            {
                "kind": "multiple_faces",
                "offset_ms": 61_000,
                "duration_ms": 4_000,
                "detail": {"faces": 2},
                "snapshot_b64": JPEG_B64,
            },
            {"kind": "tab_hidden", "offset_ms": 90_000, "duration_ms": 12_000},
            # a snapshot on a non-camera event is ignored, not stored
            {"kind": "fullscreen_exit", "offset_ms": 95_000, "snapshot_b64": JPEG_B64},
        ]
    }
    resp = await client.post(_url(session), json=batch, headers=_auth(student_user))
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"accepted": 4}  # nothing about the verdict goes back to the student

    report = await client.get(_url(session, ""), headers=_auth(teacher_user))
    assert report.status_code == 200, report.text
    body = report.json()
    assert body["concern"] == "high" and body["started_at"] and body["is_advisory"]
    assert body["reasons"][0] == "Another person appeared in view once (4 s in total)"
    assert [e["kind"] for e in body["events"]] == ["started", "multiple_faces", "tab_hidden", "fullscreen_exit"]
    flagged = body["events"][1]
    assert flagged["severity"] == "high" and flagged["has_snapshot"] and flagged["detail"] == {"faces": 2}
    assert body["events"][3]["has_snapshot"] is False

    image = await client.get(_url(session, f"/events/{flagged['id']}/snapshot"), headers=_auth(teacher_user))
    assert image.status_code == 200 and image.content == JPEG
    assert image.headers["content-type"] == "image/jpeg" and "no-store" in image.headers["cache-control"]
    missing = await client.get(
        _url(session, f"/events/{body['events'][2]['id']}/snapshot"), headers=_auth(teacher_user)
    )
    assert missing.status_code == 404

    # The session lists carry the summary for teachers
    listed = (await client.get("/api/v1/sessions", headers=_auth(teacher_user))).json()
    assert listed[0]["proctoring_concern"] == "high" and listed[0]["proctoring_reasons"]


async def test_students_never_see_the_proctoring_summary(
    client: AsyncClient, db_session, teacher_user: User, student_user: User
) -> None:
    session = await _viva(db_session, teacher_user, student_user)
    await client.post(
        _url(session),
        json={
            "events": [
                {"kind": "started", "offset_ms": 0},
                {"kind": "no_face", "offset_ms": 5_000, "duration_ms": 40_000},
            ]
        },
        headers=_auth(student_user),
    )
    assert (await client.get(_url(session, ""), headers=_auth(student_user))).status_code == 403
    detail = (await client.get(f"/api/v1/sessions/{session.id}", headers=_auth(student_user))).json()
    assert detail["proctoring_concern"] is None and detail["proctoring_reasons"] is None
    listed = (await client.get("/api/v1/sessions", headers=_auth(student_user))).json()
    assert listed[0]["proctoring_concern"] is None


async def test_only_the_student_taking_the_viva_can_report(
    client: AsyncClient, db_session, teacher_user: User, student_user: User
) -> None:
    session = await _viva(db_session, teacher_user, student_user)
    other = User(
        email="other@christ.edu",
        register_number="2347999",
        hashed_password=get_password_hash("x" * 10),
        full_name="Other Student",
        role=UserRole.STUDENT,
    )
    db_session.add(other)
    await db_session.commit()
    batch = {"events": [{"kind": "started", "offset_ms": 0}]}
    assert (await client.post(_url(session), json=batch, headers=_auth(other))).status_code == 403
    assert (await client.post(_url(session), json=batch, headers=_auth(teacher_user))).status_code == 403
    # Another student can't read it either, nor a teacher who doesn't own the subject
    assert (await client.get(_url(session, ""), headers=_auth(other))).status_code == 403
    stranger = User(email="t2@christ.edu", hashed_password="x", full_name="Other Teacher", role=UserRole.TEACHER)
    db_session.add(stranger)
    await db_session.commit()
    assert (await client.get(_url(session, ""), headers=_auth(stranger))).status_code == 403
    assert (
        await client.post("/api/v1/sessions/nope/proctoring/events", json=batch, headers=_auth(student_user))
    ).status_code == 404


async def test_rejects_bad_input(client: AsyncClient, db_session, teacher_user: User, student_user: User) -> None:
    session = await _viva(db_session, teacher_user, student_user)
    h = _auth(student_user)
    cases = [
        {"events": []},
        {"events": [{"kind": "dancing", "offset_ms": 0}]},
        {"events": [{"kind": "no_face", "offset_ms": -1}]},
        {"events": [{"kind": "no_face", "offset_ms": 0, "detail": {"x": "y" * 65}}]},
        {"events": [{"kind": "started", "offset_ms": 0}] * 26},
        {"events": [{"kind": "no_face", "offset_ms": 0, "snapshot_b64": "not base64!!"}]},
        {"events": [{"kind": "no_face", "offset_ms": 0, "snapshot_b64": base64.b64encode(b"GIF89a....").decode()}]},
    ]
    for body in cases:
        assert (await client.post(_url(session), json=body, headers=h)).status_code == 422, body
    # A malformed snapshot rejects the whole batch: nothing was stored
    assert (await client.get(_url(session, ""), headers=_auth(teacher_user))).json()["events"] == []


async def test_finished_vivas_accept_late_events_only_briefly(
    client: AsyncClient, db_session, teacher_user: User, student_user: User
) -> None:
    batch = {"events": [{"kind": "window_blur", "offset_ms": 1_000, "duration_ms": 3_000}]}
    just_done = await _viva(db_session, teacher_user, student_user, SessionStatus.COMPLETED)
    assert (await client.post(_url(just_done), json=batch, headers=_auth(student_user))).status_code == 200

    long_done = await _viva(db_session, teacher_user, student_user, SessionStatus.COMPLETED)
    long_done.updated_at = datetime.now(timezone.utc) - timedelta(hours=1)
    await db_session.commit()
    assert (await client.post(_url(long_done), json=batch, headers=_auth(student_user))).status_code == 409

    cancelled = await _viva(db_session, teacher_user, student_user, SessionStatus.CANCELLED)
    assert (await client.post(_url(cancelled), json=batch, headers=_auth(student_user))).status_code == 409


async def test_per_session_limits(
    client: AsyncClient, db_session, teacher_user: User, student_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.api import proctoring as api

    monkeypatch.setattr(api, "MAX_EVENTS_PER_SESSION", 5)
    monkeypatch.setattr(api, "MAX_SNAPSHOTS_PER_SESSION", 2)
    session = await _viva(db_session, teacher_user, student_user)
    event = {"kind": "looking_away", "offset_ms": 0, "duration_ms": 7_000, "snapshot_b64": JPEG_B64}
    first = await client.post(_url(session), json={"events": [event] * 4}, headers=_auth(student_user))
    assert first.json() == {"accepted": 4}
    second = await client.post(_url(session), json={"events": [event] * 4}, headers=_auth(student_user))
    assert second.json() == {"accepted": 1}
    events = (await client.get(_url(session, ""), headers=_auth(teacher_user))).json()["events"]
    assert len(events) == 5 and sum(e["has_snapshot"] for e in events) == 2


async def test_exports_include_the_proctoring_summary(
    client: AsyncClient, db_session, teacher_user: User, student_user: User
) -> None:
    session = await _viva(db_session, teacher_user, student_user)
    csv_text = (await client.get(f"/api/v1/reports/sessions/{session.id}/export/csv", headers=_auth(teacher_user))).text
    assert "Proctoring concern (Advisory),Not proctored" in csv_text

    await client.post(
        _url(session),
        json={
            "events": [
                {"kind": "started", "offset_ms": 0},
                {"kind": "tab_hidden", "offset_ms": 9, "duration_ms": 2_000},
            ]
        },
        headers=_auth(student_user),
    )
    csv_text = (await client.get(f"/api/v1/reports/sessions/{session.id}/export/csv", headers=_auth(teacher_user))).text
    assert "Proctoring concern (Advisory),medium" in csv_text
    assert "Proctoring reason (Advisory),Left the viva tab once (2 s in total)" in csv_text
    pdf = await client.get(f"/api/v1/reports/sessions/{session.id}/export/pdf", headers=_auth(teacher_user))
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")


async def test_retention_deletes_snapshots(
    teacher_user: User, student_user: User, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "AUDIO_STORAGE_PATH", tmp_path / "audio")
    monkeypatch.setattr(settings, "PROCTORING_STORAGE_PATH", tmp_path / "proctoring")
    async with test_async_session() as db:
        db.add(Subject(id="subj-pr", name="OS", code="PRR1", description="", teacher_id=teacher_user.id))
        for sid, age in (("old", 45), ("new", 1)):
            db.add(
                VivaSession(
                    id=sid,
                    student_id=student_user.id,
                    subject_id="subj-pr",
                    status=SessionStatus.COMPLETED,
                    created_at=datetime.now(timezone.utc) - timedelta(days=age),
                )
            )
            db.add(
                ProctorEvent(
                    session_id=sid, kind="no_face", severity="medium", offset_ms=0, snapshot_path=f"{sid}/e.jpg"
                )
            )
            (tmp_path / "proctoring" / sid).mkdir(parents=True)
            (tmp_path / "proctoring" / sid / "e.jpg").write_bytes(JPEG)
        await db.commit()

        await retention.cleanup_expired_audio(db, retention_days=30)
        paths = {e.session_id: e.snapshot_path for e in (await db.execute(select(ProctorEvent))).scalars()}

    assert not (tmp_path / "proctoring" / "old").exists() and paths["old"] is None
    assert (tmp_path / "proctoring" / "new" / "e.jpg").exists() and paths["new"] == "new/e.jpg"


async def test_account_deletion_removes_snapshots_and_export_lists_events(
    client: AsyncClient, db_session, teacher_user: User, student_user: User
) -> None:
    session = await _viva(db_session, teacher_user, student_user)
    events = [
        {"kind": "started", "offset_ms": 0},
        {"kind": "no_face", "offset_ms": 1_000, "duration_ms": 6_000, "snapshot_b64": JPEG_B64},
    ]
    await client.post(_url(session), json={"events": events}, headers=_auth(student_user))
    snapshot_dir = settings.PROCTORING_STORAGE_PATH / session.id
    assert any(snapshot_dir.iterdir())

    exported = (await client.get("/api/v1/auth/me/export-data", headers=_auth(student_user))).json()
    assert exported["viva_examinations"][0]["proctoring_events"] == [
        {"kind": "no_face", "offset_ms": 1_000, "duration_ms": 6_000}
    ]

    resp = await client.delete("/api/v1/auth/me/delete-account-data", headers=_auth(student_user))
    assert resp.status_code == 200
    assert not snapshot_dir.exists()
