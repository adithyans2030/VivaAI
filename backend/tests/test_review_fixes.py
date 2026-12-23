"""Regression tests for bugs found in the code review."""

import base64
from typing import AsyncGenerator

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.testclient import TestClient

import app.ws.session_handler as ws_handler
from app.core.config import settings
from app.core.database import get_db
from app.core.security import create_access_token
from app.main import app
from app.models.session import SessionStatus, VivaSession
from app.models.subject import Subject
from app.models.turn import Turn
from app.models.user import User
from tests.conftest import test_async_session
from tests.test_websocket import _ticket

API = "/api/v1"


def _auth(user: User) -> dict:
    return {"Authorization": f"Bearer {create_access_token(subject=user.id, role=user.role.value)}"}


async def test_subject_code_is_unique_regardless_of_case(client: AsyncClient, teacher_user: User) -> None:
    first = await client.post(
        f"{API}/subjects", json={"name": "Networks", "code": "CS302"}, headers=_auth(teacher_user)
    )
    assert first.status_code == 201
    # Used to pass the check (compared as typed) and then fail on the unique index with a 500.
    dup = await client.post(f"{API}/subjects", json={"name": "Again", "code": "cs302"}, headers=_auth(teacher_user))
    assert dup.status_code == 400


async def test_renaming_a_subject_code_to_a_taken_one_is_refused(client: AsyncClient, teacher_user: User) -> None:
    await client.post(f"{API}/subjects", json={"name": "Networks", "code": "CS302"}, headers=_auth(teacher_user))
    other = await client.post(f"{API}/subjects", json={"name": "Systems", "code": "CS303"}, headers=_auth(teacher_user))
    res = await client.put(f"{API}/subjects/{other.json()['id']}", json={"code": "cs302"}, headers=_auth(teacher_user))
    assert res.status_code == 400
    # Keeping its own code is fine.
    same = await client.put(f"{API}/subjects/{other.json()['id']}", json={"code": "cs303"}, headers=_auth(teacher_user))
    assert same.status_code == 200


async def _session_with_turn(db: AsyncSession, teacher: User, student: User, score: float) -> tuple:
    subject = Subject(name="Networks", code="CS302", description="", teacher_id=teacher.id)
    db.add(subject)
    await db.flush()
    session = VivaSession(student_id=student.id, subject_id=subject.id, status=SessionStatus.COMPLETED)
    db.add(session)
    await db.flush()
    turn = Turn(
        session_id=session.id,
        turn_number=2,
        question_text="What is TCP?",
        question_type="conceptual",
        topic="Transport",
        transcript="...",
        score_0_10=score,
    )
    db.add(turn)
    await db.commit()
    return subject, session, turn


async def test_csv_export_keeps_a_zero_score(
    client: AsyncClient, db_session: AsyncSession, teacher_user: User, student_user: User
) -> None:
    _, session, _ = await _session_with_turn(db_session, teacher_user, student_user, 0.0)
    res = await client.get(f"{API}/reports/sessions/{session.id}/export/csv", headers=_auth(teacher_user))
    row = res.text.splitlines()[1].split(",")
    assert row[9] == "0.0"  # was written as an empty cell (column 9: after the Bloom's level, unit and outcome)


async def test_teacher_cannot_self_delete_and_wipe_student_vivas(
    client: AsyncClient, db_session: AsyncSession, teacher_user: User, student_user: User
) -> None:
    _, session, _ = await _session_with_turn(db_session, teacher_user, student_user, 5.0)
    res = await client.delete(f"{API}/auth/me/delete-account-data", headers=_auth(teacher_user))
    assert res.status_code == 403
    assert (await db_session.execute(select(VivaSession).where(VivaSession.id == session.id))).scalar_one()


async def test_audio_requires_the_turn_to_belong_to_the_session(
    client: AsyncClient, db_session: AsyncSession, teacher_user: User, student_user: User
) -> None:
    _, session, turn = await _session_with_turn(db_session, teacher_user, student_user, 5.0)
    audio = settings.AUDIO_STORAGE_PATH / session.id / f"{turn.id}.wav"
    audio.parent.mkdir(parents=True, exist_ok=True)
    audio.write_bytes(b"RIFF")
    ok = await client.get(f"{API}/audio/{session.id}/{turn.id}", headers=_auth(student_user))
    assert ok.status_code == 200
    crafted = await client.get(f"{API}/audio/{session.id}/..%5C{session.id}%5C{turn.id}", headers=_auth(student_user))
    assert crafted.status_code == 404


async def test_deleting_a_subject_removes_its_recordings(
    client: AsyncClient, db_session: AsyncSession, teacher_user: User, student_user: User
) -> None:
    subject, session, turn = await _session_with_turn(db_session, teacher_user, student_user, 5.0)
    audio_dir = settings.AUDIO_STORAGE_PATH / session.id
    snapshot_dir = settings.PROCTORING_STORAGE_PATH / session.id
    for d in (audio_dir, snapshot_dir):
        d.mkdir(parents=True, exist_ok=True)
        (d / "x.bin").write_bytes(b"x")
    res = await client.delete(f"{API}/subjects/{subject.id}", headers=_auth(teacher_user))
    assert res.status_code == 204
    assert not audio_dir.exists() and not snapshot_dir.exists()


def test_graded_turn_cannot_be_answered_again_and_early_end_hides_authenticity(
    student_user: User, teacher_user: User, monkeypatch
) -> None:
    monkeypatch.setattr(ws_handler, "async_session_factory", test_async_session)

    async def override_get_db() -> AsyncGenerator:
        async with test_async_session() as session:
            yield session
            await session.commit()

    app.dependency_overrides[get_db] = override_get_db
    teacher, student = _auth(teacher_user), _auth(student_user)
    student_token = student["Authorization"].split()[1]
    audio = {
        "type": "audio_chunk",
        "payload": {"chunk_index": 0, "audio_b64": base64.b64encode(b"\x01" * 800).decode()},
    }

    try:
        with TestClient(app) as client:
            subject_id = client.post(
                f"{API}/subjects", headers=teacher, json={"name": "Networks", "code": "CS302"}
            ).json()["id"]
            session_id = client.post(f"{API}/sessions", headers=student, json={"subject_id": subject_id}).json()["id"]
            client.post(f"{API}/sessions/{session_id}/consent", headers=student, json={"recording_consent": True})

            with client.websocket_connect(
                f"{API}/ws/sessions/{session_id}?ticket={_ticket(client, session_id, student_token)}"
            ) as ws:
                assert ws.receive_json()["type"] == "session_state"
                ws.send_json({"type": "request_question", "payload": {}})
                ws.receive_json()
                turn_id = ws.receive_json()["payload"]["turn_id"]
                ws.receive_json()

                ws.send_json(audio)
                ws.send_json({"type": "speech_end", "payload": {"turn_id": turn_id}})
                kinds = [ws.receive_json()["type"] for _ in range(3)]
                assert kinds == ["state_change", "transcript", "answer_recorded"]

                # A second answer to an answered question used to overwrite its score.
                ws.send_json(audio)
                ws.send_json({"type": "speech_end", "payload": {"turn_id": turn_id}})
                err = ws.receive_json()
                assert err["type"] == "error" and err["payload"]["code"] == "TURN_ALREADY_ANSWERED"

                # Ending early used to send the teacher's full report, authenticity analysis included.
                ws.send_json({"type": "end_session", "payload": {}})
                done = ws.receive_json()
                assert done["type"] == "session_complete"
                assert "authenticity" not in done["payload"]
                assert all("authenticity_likelihood" not in t for t in done["payload"]["turn_summaries"])
    finally:
        app.dependency_overrides.clear()
