"""Teacher approval of viva results: students see scores and feedback only after release."""

from typing import Any, List

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import app.api.reports as reports_module
from app.core.security import create_access_token
from app.models.audit import AuditLog
from app.models.session import SessionStatus, VivaSession
from app.models.subject import Subject
from app.models.turn import Turn
from app.models.user import User, UserRole

API = "/api/v1"


def _auth(user: User) -> dict:
    return {"Authorization": f"Bearer {create_access_token(subject=user.id, role=user.role.value)}"}


def _viva(sid: str, student: User, subject: str = "subj-os", graded: bool = True, **fields: Any) -> VivaSession:
    return VivaSession(
        id=sid,
        student_id=student.id,
        subject_id=subject,
        status=SessionStatus.COMPLETED,
        recording_consent=True,
        total_score=6.5 if graded else None,
        final_report={"total_score": 6.5} if graded else None,
        **fields,
    )


@pytest.fixture
async def graded(db_session: AsyncSession, teacher_user: User, student_user: User) -> VivaSession:
    db_session.add(Subject(id="subj-os", name="Operating Systems", code="CS301", teacher_id=teacher_user.id))
    session = _viva("sess-1", student_user)
    db_session.add(session)
    db_session.add(
        Turn(
            session_id="sess-1",
            turn_number=2,
            question_text="What is a deadlock?",
            question_type="conceptual",
            transcript="Processes waiting on each other forever.",
            score_0_10=6.5,
            feedback="Name the four conditions next time.",
            rubric_breakdown={"correctness": 7, "completeness": 5, "clarity": 7, "depth": 6},
        )
    )
    await db_session.commit()
    return session


@pytest.fixture
def synced(monkeypatch: pytest.MonkeyPatch) -> List[str]:
    """Session ids whose grade would be sent to Moodle."""
    calls: List[str] = []
    monkeypatch.setattr(reports_module, "schedule_grade_sync", calls.append)
    return calls


def _hidden(turn: dict) -> bool:
    return turn["score_0_10"] is None and turn["feedback"] is None and turn["rubric_breakdown"] is None


# --------------------------------------------------------------------------- before release


async def test_student_sees_answers_but_no_results_before_release(
    client: AsyncClient, graded: VivaSession, student_user: User
) -> None:
    detail = (await client.get(f"{API}/sessions/sess-1", headers=_auth(student_user))).json()
    assert detail["results_status"] == "awaiting_approval"
    assert detail["total_score"] is None and detail["grades_released_at"] is None
    assert _hidden(detail["turns"][0])
    assert detail["turns"][0]["transcript"] == "Processes waiting on each other forever."  # their own answer

    listed = (await client.get(f"{API}/sessions", headers=_auth(student_user))).json()
    assert [(s["total_score"], s["results_status"]) for s in listed] == [(None, "awaiting_approval")]

    report = (await client.get(f"{API}/reports/sessions/sess-1", headers=_auth(student_user))).json()
    assert report["total_score"] is None and _hidden(report["turns"][0])

    export = (await client.get(f"{API}/auth/me/export-data", headers=_auth(student_user))).json()
    exported = export["viva_examinations"][0]
    assert exported["total_score"] is None and exported["results_status"] == "awaiting_approval"
    assert exported["turns"][0]["score_0_10"] is None and exported["turns"][0]["feedback"] is None


async def test_teacher_sees_results_before_release(
    client: AsyncClient, graded: VivaSession, teacher_user: User
) -> None:
    detail = (await client.get(f"{API}/sessions/sess-1", headers=_auth(teacher_user))).json()
    assert detail["results_status"] == "awaiting_approval"
    assert detail["total_score"] == 6.5 and detail["turns"][0]["score_0_10"] == 6.5


# --------------------------------------------------------------------------- releasing one viva


async def test_releasing_shows_the_student_their_results_and_is_audited(
    client: AsyncClient, db_session: AsyncSession, graded: VivaSession, teacher_user: User, student_user: User
) -> None:
    res = await client.post(f"{API}/reports/sessions/sess-1/release", headers=_auth(teacher_user))
    assert res.status_code == 200, res.text
    assert res.json()["results_status"] == "released" and res.json()["grades_released_at"]

    detail = (await client.get(f"{API}/sessions/sess-1", headers=_auth(student_user))).json()
    assert detail["results_status"] == "released"
    assert detail["total_score"] == 6.5
    assert detail["turns"][0]["feedback"] == "Name the four conditions next time."
    assert detail["turns"][0]["rubric_breakdown"]["depth"] == 6

    # Releasing again changes nothing and is not audited twice.
    again = await client.post(f"{API}/reports/sessions/sess-1/release", headers=_auth(teacher_user))
    assert again.status_code == 200 and again.json()["grades_released_at"] == res.json()["grades_released_at"]
    audits = (await db_session.execute(select(AuditLog).where(AuditLog.entity_id == "sess-1"))).scalars().all()
    assert [a.action for a in audits] == ["GRADES_RELEASED"]
    assert audits[0].user_id == teacher_user.id

    stored = await db_session.get(VivaSession, "sess-1")
    assert stored is not None
    await db_session.refresh(stored)
    assert stored.grades_released_by == teacher_user.id


async def test_results_cannot_be_released_while_grading_or_for_an_unfinished_viva(
    client: AsyncClient, db_session: AsyncSession, graded: VivaSession, teacher_user: User, student_user: User
) -> None:
    db_session.add(_viva("sess-grading", student_user, graded=False))
    unfinished = _viva("sess-open", student_user, graded=False)
    unfinished.status = SessionStatus.IN_PROGRESS
    db_session.add(unfinished)
    await db_session.commit()

    grading = await client.post(f"{API}/reports/sessions/sess-grading/release", headers=_auth(teacher_user))
    assert grading.status_code == 409 and "still being graded" in grading.json()["detail"]
    open_ = await client.post(f"{API}/reports/sessions/sess-open/release", headers=_auth(teacher_user))
    assert open_.status_code == 409 and "not finished" in open_.json()["detail"]


async def test_only_the_subjects_teacher_can_release(
    client: AsyncClient, db_session: AsyncSession, graded: VivaSession, student_user: User
) -> None:
    stranger = User(email="other@vivaiq.edu", hashed_password="x", full_name="Other", role=UserRole.TEACHER)
    db_session.add(stranger)
    await db_session.commit()
    for user in (stranger, student_user):
        assert (await client.post(f"{API}/reports/sessions/sess-1/release", headers=_auth(user))).status_code == 403
        res = await client.post(f"{API}/reports/subjects/subj-os/release", headers=_auth(user))
        assert res.status_code == 403
    detail = (await client.get(f"{API}/sessions/sess-1", headers=_auth(student_user))).json()
    assert detail["total_score"] is None


# --------------------------------------------------------------------------- releasing a subject


async def test_releasing_a_subject_releases_every_graded_viva_and_counts_the_rest(
    client: AsyncClient, db_session: AsyncSession, graded: VivaSession, teacher_user: User, student_user: User
) -> None:
    db_session.add(_viva("sess-2", student_user))
    db_session.add(_viva("sess-grading", student_user, graded=False))
    db_session.add(Subject(id="subj-law", name="Law", code="LAW1", teacher_id=teacher_user.id))
    db_session.add(_viva("sess-law", student_user, subject="subj-law"))
    await db_session.commit()

    res = await client.post(f"{API}/reports/subjects/subj-os/release", headers=_auth(teacher_user))
    assert res.status_code == 200, res.text
    assert res.json() == {"subject_id": "subj-os", "released": 2, "still_grading": 1}

    statuses = {
        s["id"]: s["results_status"] for s in (await client.get(f"{API}/sessions", headers=_auth(student_user))).json()
    }
    assert statuses == {
        "sess-1": "released",
        "sess-2": "released",
        "sess-grading": "grading",
        "sess-law": "awaiting_approval",  # another subject
    }
    # Nothing left to release: a second call releases none.
    again = await client.post(f"{API}/reports/subjects/subj-os/release", headers=_auth(teacher_user))
    assert again.json()["released"] == 0


# --------------------------------------------------------------------------- Moodle


async def test_moodle_gets_the_grade_on_release_not_before(
    client: AsyncClient, db_session: AsyncSession, teacher_user: User, student_user: User, synced: List[str]
) -> None:
    # A viva started from Moodle (the link itself is not needed to decide whether to sync).
    db_session.add(Subject(id="subj-os", name="Operating Systems", code="CS301", teacher_id=teacher_user.id))
    db_session.add(Turn(session_id="sess-m", turn_number=2, question_text="Q", transcript="A", score_0_10=6.5))
    db_session.add(_viva("sess-m", student_user))
    await db_session.commit()
    await _set_link(db_session, "sess-m", "link-1")

    override = {"new_score": 8.0, "reason": "Re-marked after discussion"}
    res = await client.post(f"{API}/reports/sessions/sess-m/override", json=override, headers=_auth(teacher_user))
    assert res.status_code == 200, res.text
    assert synced == []  # not released yet: Moodle must not show it

    await client.post(f"{API}/reports/sessions/sess-m/release", headers=_auth(teacher_user))
    assert synced == ["sess-m"]

    await client.post(f"{API}/reports/sessions/sess-m/override", json=override, headers=_auth(teacher_user))
    assert synced == ["sess-m", "sess-m"]  # after release, changes follow the grade to Moodle


async def _set_link(db: AsyncSession, session_id: str, link_id: str) -> None:
    """Point a viva at a Moodle activity without creating one (SQLite does not enforce the key here)."""
    from sqlalchemy import update

    await db.execute(update(VivaSession).where(VivaSession.id == session_id).values(lti_resource_link_id=link_id))
    await db.commit()


# --------------------------------------------------------------------------- withdrawing


async def test_withdrawing_hides_the_results_again_and_is_audited(
    client: AsyncClient, db_session: AsyncSession, graded: VivaSession, teacher_user: User, student_user: User
) -> None:
    await client.post(f"{API}/reports/sessions/sess-1/release", headers=_auth(teacher_user))
    reason = {"reason": "Score needs a second look after the student's appeal"}
    res = await client.post(f"{API}/reports/sessions/sess-1/withdraw", json=reason, headers=_auth(teacher_user))
    assert res.status_code == 200, res.text
    assert res.json()["results_status"] == "awaiting_approval"
    assert res.json()["grades_released_at"] is None
    assert res.json()["moodle_grade_sent_at"] is None  # not a Moodle viva

    detail = (await client.get(f"{API}/sessions/sess-1", headers=_auth(student_user))).json()
    assert detail["results_status"] == "awaiting_approval"
    assert detail["total_score"] is None and _hidden(detail["turns"][0])

    audits = (await db_session.execute(select(AuditLog).where(AuditLog.entity_id == "sess-1"))).scalars().all()
    assert sorted(a.action for a in audits) == ["GRADES_RELEASED", "GRADES_WITHDRAWN"]
    withdrawn = next(a for a in audits if a.action == "GRADES_WITHDRAWN")
    assert withdrawn.reason == reason["reason"] and withdrawn.user_id == teacher_user.id

    # Withdrawing again changes nothing; releasing again works.
    again = await client.post(f"{API}/reports/sessions/sess-1/withdraw", json=reason, headers=_auth(teacher_user))
    assert again.status_code == 200 and again.json()["results_status"] == "awaiting_approval"
    released = await client.post(f"{API}/reports/sessions/sess-1/release", headers=_auth(teacher_user))
    assert released.json()["results_status"] == "released"
    audits = (await db_session.execute(select(AuditLog).where(AuditLog.entity_id == "sess-1"))).scalars().all()
    assert sorted(a.action for a in audits) == ["GRADES_RELEASED", "GRADES_RELEASED", "GRADES_WITHDRAWN"]


async def test_withdrawing_needs_a_reason_and_the_subjects_teacher(
    client: AsyncClient, db_session: AsyncSession, graded: VivaSession, teacher_user: User, student_user: User
) -> None:
    await client.post(f"{API}/reports/sessions/sess-1/release", headers=_auth(teacher_user))
    url = f"{API}/reports/sessions/sess-1/withdraw"
    assert (await client.post(url, json={"reason": ""}, headers=_auth(teacher_user))).status_code == 422
    stranger = User(email="other@vivaiq.edu", hashed_password="x", full_name="Other", role=UserRole.TEACHER)
    db_session.add(stranger)
    await db_session.commit()
    for user in (stranger, student_user):
        res = await client.post(url, json={"reason": "Not my viva to withdraw"}, headers=_auth(user))
        assert res.status_code == 403
    detail = (await client.get(f"{API}/sessions/sess-1", headers=_auth(student_user))).json()
    assert detail["results_status"] == "released"


async def test_withdrawing_a_moodle_viva_reports_the_grade_left_in_moodle(
    client: AsyncClient, db_session: AsyncSession, teacher_user: User, student_user: User, synced: List[str]
) -> None:
    from datetime import datetime, timezone

    from sqlalchemy import update

    db_session.add(Subject(id="subj-os", name="Operating Systems", code="CS301", teacher_id=teacher_user.id))
    db_session.add(_viva("sess-m", student_user))
    await db_session.commit()
    sent = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
    await db_session.execute(
        update(VivaSession)
        .where(VivaSession.id == "sess-m")
        .values(lti_resource_link_id="link-1", lti_grade_synced_at=sent, grades_released_at=sent)
    )
    await db_session.commit()

    res = await client.post(
        f"{API}/reports/sessions/sess-m/withdraw", json={"reason": "Released by mistake"}, headers=_auth(teacher_user)
    )
    assert res.json()["moodle_grade_sent_at"].startswith("2026-12-20T10:00")
    assert synced == []  # nothing is sent to Moodle on withdrawal

    # An override while withdrawn stays out of Moodle too.
    override = {"new_score": 5.0, "reason": "Re-marked after discussion"}
    await client.post(f"{API}/reports/sessions/sess-m/override", json=override, headers=_auth(teacher_user))
    assert synced == []
