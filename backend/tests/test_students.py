"""Register numbers, class-list import, first-login password change, roster, and the student's view of results."""

from datetime import datetime, timezone

import pytest
from httpx import AsyncClient

from app.core.config import settings
from app.core.security import create_access_token, get_password_hash
from app.models.session import AuthenticityLikelihood, SessionStatus, VivaSession
from app.models.subject import Subject
from app.models.turn import Turn
from app.models.user import User, UserRole
from app.services.student_view import completion_summary_for_student


def _auth(user: User) -> dict:
    return {"Authorization": f"Bearer {create_access_token(subject=user.id, role=user.role.value)}"}


def _csv(text: str) -> dict:
    return {"file": ("class.csv", text.encode("utf-8"), "text/csv")}


async def _login(client: AsyncClient, username: str, password: str):
    return await client.post("/api/v1/auth/login", data={"username": username, "password": password})


# --------------------------------------------------------------------------- login


async def test_login_with_register_number_or_email(client: AsyncClient, db_session) -> None:
    db_session.add(
        User(
            email="Meera.Nair@Christ.edu",
            register_number="2347123",
            hashed_password=get_password_hash("MeeraPass1!"),
            full_name="Meera Nair",
            role=UserRole.STUDENT,
        )
    )
    await db_session.commit()

    assert (await _login(client, "2347123", "MeeraPass1!")).status_code == 200
    assert (await _login(client, "  2347123 ", "MeeraPass1!")).status_code == 200
    assert (
        await _login(client, "meera.nair@christ.edu", "MeeraPass1!")
    ).status_code == 200  # email is case-insensitive
    assert (await _login(client, "2347123", "wrong-password")).status_code == 401
    assert (await _login(client, "9999999", "MeeraPass1!")).status_code == 401


async def test_self_registration_is_off_unless_enabled(client: AsyncClient, monkeypatch) -> None:
    monkeypatch.setattr(settings, "ALLOW_SELF_REGISTRATION", False)
    resp = await client.post(
        "/api/v1/auth/register", json={"email": "fake@x.edu", "full_name": "Fake", "password": "password123"}
    )
    assert resp.status_code == 403


# --------------------------------------------------------------------------- import


async def test_teacher_imports_class_list_and_student_must_change_password(
    client: AsyncClient, teacher_user: User, student_user: User
) -> None:
    csv_text = (
        "Register No,Name,Email\n"
        "2347201,Arjun Menon,arjun@christ.edu\n"
        "2347202 ,Diya Shah,DIYA@christ.edu\n"
        "2347201,Arjun Again,arjun2@christ.edu\n"  # duplicate register number in the file
        "bad number!,Someone,someone@christ.edu\n"  # malformed register number
        "2347203,No Email,not-an-email\n"
        "2347204,Existing Email,student@vivaiq.edu\n"  # email already has an account
        ",,\n"  # blank line is ignored
    )
    resp = await client.post("/api/v1/users/students/import", files=_csv(csv_text), headers=_auth(teacher_user))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert [c["register_number"] for c in body["created"]] == ["2347201", "2347202"]
    assert body["created"][1]["email"] == "diya@christ.edu"
    assert [s["row"] for s in body["skipped"]] == [4, 5, 6, 7]
    assert "Duplicate" in body["skipped"][0]["reason"]
    assert "already has an account" in body["skipped"][3]["reason"]

    temp = body["created"][0]["temporary_password"]
    login = await _login(client, "2347201", temp)
    assert login.status_code == 200
    token = {"Authorization": f"Bearer {login.json()['access_token']}"}
    me = (await client.get("/api/v1/auth/me", headers=token)).json()
    assert me["register_number"] == "2347201" and me["must_change_password"] is True

    wrong = await client.post(
        "/api/v1/auth/me/password", json={"current_password": "nope", "new_password": "ArjunOwn123"}, headers=token
    )
    assert wrong.status_code == 400
    changed = await client.post(
        "/api/v1/auth/me/password", json={"current_password": temp, "new_password": "ArjunOwn123"}, headers=token
    )
    assert changed.status_code == 200 and changed.json()["must_change_password"] is False
    assert (await _login(client, "2347201", "ArjunOwn123")).status_code == 200
    assert (await _login(client, "2347201", temp)).status_code == 401

    # Importing the same list again creates nothing.
    again = (
        await client.post("/api/v1/users/students/import", files=_csv(csv_text), headers=_auth(teacher_user))
    ).json()
    assert again["created"] == []


async def test_import_rejects_missing_columns_and_students(
    client: AsyncClient, teacher_user: User, student_user: User
) -> None:
    resp = await client.post(
        "/api/v1/users/students/import", files=_csv("name,email\nA,a@x.edu\n"), headers=_auth(teacher_user)
    )
    assert resp.status_code == 400 and "register_number" in resp.json()["detail"]

    resp = await client.post(
        "/api/v1/users/students/import",
        files=_csv("register_number,full_name,email\n2347301,A B,a@x.edu\n"),
        headers=_auth(student_user),
    )
    assert resp.status_code == 403


# --------------------------------------------------------------------------- roster


@pytest.fixture
async def graded_session(db_session, teacher_user: User, student_user: User) -> VivaSession:
    student_user.register_number = "2347001"
    other_teacher = User(
        email="other@christ.edu", hashed_password="x", full_name="Other Teacher", role=UserRole.TEACHER
    )
    db_session.add(other_teacher)
    await db_session.flush()
    db_session.add(
        Subject(id="subj-a", name="Operating Systems", code="CS301", description="", teacher_id=teacher_user.id)
    )
    db_session.add(Subject(id="subj-b", name="Networks", code="CS302", description="", teacher_id=other_teacher.id))
    session = VivaSession(
        id="sess-a",
        student_id=student_user.id,
        subject_id="subj-a",
        status=SessionStatus.COMPLETED,
        recording_consent=True,
        total_score=7.5,
        overall_authenticity_likelihood=AuthenticityLikelihood.HIGH,
        overall_authenticity_confidence=0.8,
        overall_authenticity_reasons=["Answer closely matches the notes"],
        teacher_notes="Discuss in class",
        final_report={"authenticity": {"likelihood": "high"}},
        grades_released_at=datetime.now(timezone.utc),  # the teacher has approved the results
    )
    db_session.add(session)
    db_session.add(
        VivaSession(
            id="sess-b",
            student_id=student_user.id,
            subject_id="subj-b",
            status=SessionStatus.COMPLETED,
            total_score=2.0,
        )
    )
    db_session.add(
        Turn(
            session_id="sess-a",
            turn_number=1,
            question_text="What is a deadlock?",
            transcript="When processes wait on each other forever.",
            score_0_10=7.5,
            feedback="Good definition; mention the four conditions.",
            rubric_breakdown={
                "correctness": 8,
                "completeness": 6,
                "clarity": 8,
                "depth": 7,
                "missing_points": ["Coffman conditions"],
            },
            authenticity_likelihood=AuthenticityLikelihood.HIGH,
            authenticity_confidence=0.8,
            authenticity_reasons=["Read-like cadence"],
            word_timestamps=[{"word": "When", "start": 0.0, "end": 0.2}],
        )
    )
    await db_session.commit()
    return session


async def test_roster_counts_only_the_teachers_own_subjects(
    client: AsyncClient, teacher_user: User, graded_session: VivaSession
) -> None:
    roster = (await client.get("/api/v1/users/students", headers=_auth(teacher_user))).json()
    ada = next(s for s in roster if s["register_number"] == "2347001")
    assert ada["viva_count"] == 1 and ada["completed_count"] == 1 and ada["average_score"] == 7.5

    found = (await client.get("/api/v1/users/students?q=2347", headers=_auth(teacher_user))).json()
    assert [s["register_number"] for s in found] == ["2347001"]
    assert (await client.get("/api/v1/users/students?q=nobody", headers=_auth(teacher_user))).json() == []


async def test_teacher_resets_a_forgotten_password(client: AsyncClient, teacher_user: User, student_user: User) -> None:
    resp = await client.post(f"/api/v1/users/students/{student_user.id}/reset-password", headers=_auth(teacher_user))
    assert resp.status_code == 200
    temp = resp.json()["temporary_password"]
    login = await _login(client, "student@vivaiq.edu", temp)
    assert login.status_code == 200
    me = (
        await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {login.json()['access_token']}"})
    ).json()
    assert me["must_change_password"] is True

    teacher_target = await client.post(
        f"/api/v1/users/students/{teacher_user.id}/reset-password", headers=_auth(teacher_user)
    )
    assert teacher_target.status_code == 404  # only student accounts can be reset this way


# --------------------------------------------------------------------------- what students see


async def test_student_sees_scores_and_feedback_but_not_authenticity_or_notes(
    client: AsyncClient, teacher_user: User, student_user: User, graded_session: VivaSession
) -> None:
    mine = (await client.get("/api/v1/sessions/sess-a", headers=_auth(student_user))).json()
    assert mine["total_score"] == 7.5
    assert mine["turns"][0]["feedback"].startswith("Good definition")
    assert mine["turns"][0]["rubric_breakdown"]["missing_points"] == ["Coffman conditions"]
    assert mine["overall_authenticity_likelihood"] == "unknown"
    assert mine["overall_authenticity_reasons"] is None and mine["teacher_notes"] is None
    assert mine["final_report"] is None
    assert mine["turns"][0]["authenticity_likelihood"] == "unknown"
    assert mine["turns"][0]["authenticity_reasons"] is None

    listed = (await client.get("/api/v1/sessions", headers=_auth(student_user))).json()
    assert {s["overall_authenticity_likelihood"] for s in listed} == {"unknown"}
    assert all(s["teacher_notes"] is None for s in listed)

    report = (await client.get("/api/v1/reports/sessions/sess-a", headers=_auth(student_user))).json()
    assert report["authenticity_likelihood"] == "unknown" and report["authenticity_reasons"] == []
    assert report["teacher_notes"] is None and report["analytics"] == {}

    # Teachers still see everything, plus the register number.
    teacher_view = (await client.get("/api/v1/sessions/sess-a", headers=_auth(teacher_user))).json()
    assert teacher_view["overall_authenticity_likelihood"] == "high"
    assert teacher_view["teacher_notes"] == "Discuss in class"
    assert teacher_view["student_register_number"] == "2347001"


async def test_csv_export_carries_the_register_number(
    client: AsyncClient, teacher_user: User, graded_session: VivaSession
) -> None:
    resp = await client.get("/api/v1/reports/sessions/sess-a/export/csv", headers=_auth(teacher_user))
    header, first = resp.text.splitlines()[:2]
    assert header.startswith("Register Number,Student,Turn #")
    assert first.startswith("2347001,Ada Lovelace,1")


def test_end_of_viva_summary_for_students_has_no_authenticity() -> None:
    report = {
        "total_score": 7.0,
        "authenticity": {"likelihood": "high"},
        "turn_summaries": [{"turn_number": 1, "score_0_10": 7.0, "authenticity_likelihood": "high"}],
    }
    summary = completion_summary_for_student(report)
    assert "authenticity" not in summary
    assert summary["turn_summaries"] == [{"turn_number": 1, "score_0_10": 7.0}]
    assert summary["total_score"] == 7.0
