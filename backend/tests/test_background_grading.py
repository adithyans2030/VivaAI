import pytest
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.models.session import SessionStatus, VivaSession
from app.models.subject import Subject
from app.models.turn import Turn
from app.services import background_grading, session_state
from app.services.examiner import ExaminerService
from app.services.grader import GraderService
from app.services.llm.mock import MockLLMProvider
from tests.conftest import test_async_session as session_factory


@pytest.mark.asyncio
async def test_recorded_answer_does_not_wait_for_grading(student_user, teacher_user, monkeypatch):
    orchestrator = session_state.VivaSessionOrchestrator(
        examiner=ExaminerService(prompt_version="v1", llm_provider=MockLLMProvider()),
        grader=GraderService(prompt_version="v1", llm_provider=MockLLMProvider()),
    )
    monkeypatch.setattr(session_state, "get_viva_orchestrator", lambda: orchestrator)
    monkeypatch.setattr(background_grading, "schedule", lambda session_id: None)

    async with session_factory() as db:
        subject = Subject(id="background-subject", name="Networks", code="BG101", teacher_id=teacher_user.id)
        session = VivaSession(student_id=student_user.id, subject_id=subject.id, recording_consent=True)
        db.add(subject)
        db.add(session)
        await db.commit()
        first, _ = await orchestrator.get_or_create_next_question(db, session.id)
        assert first is not None
        await orchestrator.record_turn_submission(db, session.id, first.id, "My introduction", [])
        assert first.score_0_10 is None
        second, done = await orchestrator.get_or_create_next_question(db, session.id)
        assert second is not None and second.id != first.id and not done
        await orchestrator.record_turn_submission(db, session.id, second.id, "An example answer", [])
        loaded = (await db.execute(
            select(VivaSession).where(VivaSession.id == session.id).options(selectinload(VivaSession.turns))
        )).scalar_one()
        await background_grading.queue_completion(db, loaded)
        session_id = session.id
        assert loaded.final_report is None

    await background_grading._process(session_id, session_factory)
    async with session_factory() as db:
        completed = await db.get(VivaSession, session_id)
        turns = (await db.execute(select(Turn).where(Turn.session_id == session_id))).scalars().all()
        assert completed is not None and completed.status == SessionStatus.COMPLETED
        assert completed.final_report is not None
        assert all(t.score_0_10 is not None for t in turns)
