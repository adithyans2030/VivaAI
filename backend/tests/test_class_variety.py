"""Students who sit the same subject do not get the same questions or start from the same material."""

import random
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set, Tuple
from unittest.mock import patch

import pytest

import app.services.examiner as examiner_module
from app.core.config import settings
from app.models.session import SessionStatus, VivaSession
from app.models.subject import Subject
from app.models.turn import Turn
from app.models.user import User
from app.services.examiner import ClassHistory, ExaminerService
from app.services.rag import RetrievedContext, SourceReference
from app.services.session_state import VivaSessionOrchestrator, load_class_history
from app.services.syllabus import SyllabusUnit
from tests.conftest import test_async_session
from tests.test_question_variety import ScriptedLLM, _question


def _ref(i: int) -> Dict[str, Any]:
    return {"document_id": "doc1", "chunk_index": i}


def _chunk(i: int) -> SourceReference:
    return SourceReference(
        document_id="doc1", filename="notes.pdf", page=i + 1, chunk_index=i, score=1.0,
        excerpt=f"Section {i} " + " ".join(f"word{i}x{j}" for j in range(40)),
    )  # fmt: skip


class FixedStore:
    """A store whose retrieval always ranks the chunks in the same order, and samples at random."""

    def __init__(self, n: int = 6):
        self.chunks = [_chunk(i) for i in range(n)]

    async def retrieve(self, subject_id: str, query: str, top_k: Optional[int] = None) -> RetrievedContext:
        found = self.chunks[: top_k or 4]
        return RetrievedContext(subject_id=subject_id, query=query, sources=found, combined_context="ctx")

    async def sample_chunks(
        self,
        subject_id: str,
        count: int,
        exclude: Optional[Set[Tuple[str, int]]] = None,
        rng: Optional[random.Random] = None,
    ) -> List[SourceReference]:
        pool = [c for c in self.chunks if (c.document_id, c.chunk_index) not in (exclude or set())] or self.chunks
        return (rng or random.Random()).sample(pool, min(count, len(pool)))


UNIT = SyllabusUnit(number=1, title="Process synchronisation", topics="semaphores, monitors")
ASKED_BY_CLASSMATE = "What are the four Coffman conditions for a deadlock?"


# --------------------------------------------------------------------------- ClassHistory


def test_class_history_counts_the_starting_material_of_real_questions_only() -> None:
    history = ClassHistory.from_turns(
        [
            ("Introduce yourself.", "warmup", None),
            ("What is a semaphore?", "conceptual", [_ref(2), _ref(3)]),
            ("Can you give an example?", "probe", [_ref(2)]),  # reuses its parent's material
            ("Compare monitors with semaphores.", "analytical", [_ref(2)]),
            ("Explain priority inversion.", "applied", None),
        ]
    )
    assert history.questions == [
        "What is a semaphore?",
        "Compare monitors with semaphores.",
        "Explain priority inversion.",
    ]
    # Only the first reference (where the question started) counts; related chunks do not.
    assert history.seed_counts == Counter({("doc1", 2): 2})


# --------------------------------------------------------------------------- The examiner


@pytest.mark.asyncio
async def test_a_question_close_to_a_classmates_is_regenerated() -> None:
    llm = ScriptedLLM(
        [
            _question("What are the four Coffman conditions needed for a deadlock?"),
            _question("How does the Banker's algorithm decide that a state is safe?", "Banker's algorithm"),
        ]
    )
    examiner = ExaminerService(llm_provider=llm, rng=random.Random(1))
    with patch.object(examiner_module, "get_rag_store", return_value=FixedStore()):
        q = await examiner.generate_question(
            "s", "OS", 3, [], class_history=ClassHistory(questions=[ASKED_BY_CLASSMATE])
        )
    assert len(llm.prompts) == 2
    assert q.question_text.startswith("How does the Banker's algorithm")
    assert q.topic == "Banker's algorithm"
    # Classmates' questions stay out of the prompt: only this student's own are listed there.
    assert ASKED_BY_CLASSMATE not in llm.prompts[0]


@pytest.mark.asyncio
async def test_a_classmates_question_beats_a_generic_fallback_when_nothing_fresh_comes() -> None:
    repeat = "What are the four Coffman conditions needed for a deadlock?"
    llm = ScriptedLLM([_question(repeat, "Deadlock")] * examiner_module.QUESTION_ATTEMPTS)
    examiner = ExaminerService(llm_provider=llm, rng=random.Random(2))
    with patch.object(examiner_module, "get_rag_store", return_value=FixedStore()):
        q = await examiner.generate_question(
            "s", "OS", 3, [], class_history=ClassHistory(questions=[ASKED_BY_CLASSMATE])
        )
    assert len(llm.prompts) == examiner_module.QUESTION_ATTEMPTS
    assert q.question_text == repeat
    assert q.topic == "Deadlock"
    assert q.bloom_level == 2  # a real question at the planned level, not a fallback
    assert q.source_references  # with the material it was written from


@pytest.mark.asyncio
async def test_the_reserve_is_used_when_the_model_then_fails() -> None:
    # A classmate's question, then the model goes offline: the reserve is still better than nothing.
    llm = ScriptedLLM([_question("What are the four Coffman conditions needed for a deadlock?")])
    examiner = ExaminerService(llm_provider=llm, rng=random.Random(3))
    with patch.object(examiner_module, "get_rag_store", return_value=FixedStore()):
        q = await examiner.generate_question(
            "s", "OS", 3, [], class_history=ClassHistory(questions=[ASKED_BY_CLASSMATE])
        )
    assert q.question_text.startswith("What are the four Coffman conditions")
    assert q.bloom_level == 2


@pytest.mark.asyncio
async def test_own_repeats_are_never_used_even_as_a_reserve() -> None:
    own = "What are the four Coffman conditions for a deadlock?"
    llm = ScriptedLLM([_question("What are the four Coffman conditions needed for a deadlock?")] * 3)
    examiner = ExaminerService(llm_provider=llm, rng=random.Random(4))
    with patch.object(examiner_module, "get_rag_store", return_value=FixedStore()):
        q = await examiner.generate_question(
            "s", "OS", 3, [], previous_questions=[own], class_history=ClassHistory(questions=[own])
        )
    assert q.bloom_level is None  # a fallback question
    assert "Coffman" not in q.question_text


@pytest.mark.asyncio
async def test_unsampled_material_starts_the_question_before_what_the_class_has_seen() -> None:
    seen = Counter({("doc1", i): 1 for i in range(5)})
    for seed in range(15):
        llm = ScriptedLLM([_question(f"Fresh question number {seed} about scheduling?")])
        examiner = ExaminerService(llm_provider=llm, rng=random.Random(seed))
        with patch.object(examiner_module, "get_rag_store", return_value=FixedStore()):
            q = await examiner.generate_question("s", "OS", 3, [], class_history=ClassHistory(seed_counts=seen))
        assert q.source_references[0]["chunk_index"] == 5


@pytest.mark.asyncio
async def test_own_unused_material_still_comes_before_the_classes_least_used() -> None:
    # Chunk 5 is new to the class but this student was already asked about it.
    seen = Counter({("doc1", i): 1 for i in range(5)})
    llm = ScriptedLLM([_question("Fresh question about scheduling?")])
    examiner = ExaminerService(llm_provider=llm, rng=random.Random(0))
    with patch.object(examiner_module, "get_rag_store", return_value=FixedStore()):
        q = await examiner.generate_question(
            "s", "OS", 3, [], used_sources=[_ref(5)], class_history=ClassHistory(seed_counts=seen)
        )
    assert q.source_references[0]["chunk_index"] != 5


@pytest.mark.asyncio
async def test_a_unit_question_starts_from_the_match_the_class_has_seen_least() -> None:
    # The unit's best matches are chunks 0-4 in that order; the class has worn out the top ones.
    seen = Counter({("doc1", 0): 4, ("doc1", 1): 3, ("doc1", 2): 2, ("doc1", 3): 0, ("doc1", 4): 1})
    for seed in range(10):
        llm = ScriptedLLM([_question(f"How do semaphores differ from monitors, case {seed}?")])
        examiner = ExaminerService(llm_provider=llm, rng=random.Random(seed))
        with patch.object(examiner_module, "get_rag_store", return_value=FixedStore()):
            q = await examiner.generate_question(
                "s", "OS", 3, [], units=[UNIT], class_history=ClassHistory(seed_counts=seen)
            )
        assert q.source_references[0]["chunk_index"] == 3
        assert q.unit_number == 1


@pytest.mark.asyncio
async def test_unit_questions_do_not_all_start_from_the_top_match() -> None:
    # Before: every student's question on a unit started from its single best match.
    starts = set()
    for seed in range(30):
        llm = ScriptedLLM([_question(f"How do semaphores differ from monitors, case {seed}?")])
        examiner = ExaminerService(llm_provider=llm, rng=random.Random(seed))
        with patch.object(examiner_module, "get_rag_store", return_value=FixedStore()):
            q = await examiner.generate_question("s", "OS", 3, [], units=[UNIT])
        starts.add(q.source_references[0]["chunk_index"])
    assert len(starts) >= 3
    assert starts <= set(range(examiner_module.UNIT_SEED_POOL))  # always one of the unit's best matches


# --------------------------------------------------------------------------- From the database


async def _seed_classmates(db: Any, student_id: str) -> None:
    now = datetime.now(timezone.utc)
    db.add(Subject(id="subj-os", name="OS", code="OS1", description="", teacher_id="t"))
    db.add(Subject(id="subj-other", name="Law", code="LAW1", description="", teacher_id="t"))
    for sid, subject in (("me", "subj-os"), ("mate", "subj-os"), ("old", "subj-os"), ("law", "subj-other")):
        db.add(
            VivaSession(
                id=sid, student_id=student_id, subject_id=subject,
                status=SessionStatus.IN_PROGRESS, recording_consent=True,
            )
        )  # fmt: skip

    def turn(session: str, n: int, text: str, q_type: str, refs: Any, age_days: float = 0) -> Turn:
        return Turn(
            session_id=session, turn_number=n, question_text=text, question_type=q_type,
            source_references=refs, created_at=now - timedelta(days=age_days),
        )  # fmt: skip

    db.add_all(
        [
            turn("me", 1, "My own warm-up", "warmup", None),
            turn("me", 2, "My own question", "conceptual", [_ref(9)]),
            turn("mate", 1, "Mate warm-up", "warmup", None),
            turn("mate", 2, "What is a semaphore and how does it prevent race conditions?", "conceptual", [_ref(2)]),
            turn("mate", 3, "Give an example of that.", "probe", [_ref(2)]),
            turn("old", 2, "A question from last term", "conceptual", [_ref(4)], age_days=90),
            turn("law", 2, "What is consideration in contract law?", "conceptual", [_ref(1)]),
        ]
    )
    await db.commit()


@pytest.mark.asyncio
async def test_class_history_holds_recent_classmates_in_the_same_subject_only(student_user: User) -> None:
    async with test_async_session() as db:
        await _seed_classmates(db, student_user.id)
        history = await load_class_history(db, "subj-os", "me")
    assert history.questions == ["What is a semaphore and how does it prevent race conditions?"]
    assert history.seed_counts == Counter({("doc1", 2): 1})


@pytest.mark.asyncio
async def test_class_history_can_be_switched_off(student_user: User, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "CLASS_HISTORY_DAYS", 0)
    async with test_async_session() as db:
        await _seed_classmates(db, student_user.id)
        history = await load_class_history(db, "subj-os", "me")
    assert history.questions == [] and not history.seed_counts


@pytest.mark.asyncio
async def test_the_orchestrator_keeps_a_classmates_question_out(student_user: User) -> None:
    llm = ScriptedLLM(
        [
            _question("What is a semaphore, and how does it prevent race conditions?"),  # the classmate's again
            _question("When would you choose a monitor over a semaphore?", "Monitors"),
        ]
    )
    orchestrator = VivaSessionOrchestrator(examiner=ExaminerService(llm_provider=llm, rng=random.Random(7)))
    async with test_async_session() as db:
        await _seed_classmates(db, student_user.id)
        # Answer the student's open question so the next one is generated.
        own = await db.get(Turn, (await _turn_id(db, "me", 2)))
        assert own is not None
        own.transcript, own.score_0_10 = "An answer", 6.0
        warm = await db.get(Turn, await _turn_id(db, "me", 1))
        assert warm is not None
        warm.transcript = "Hello"
        await db.commit()

        with patch.object(examiner_module, "get_rag_store", return_value=FixedStore()):
            turn, done = await orchestrator.get_or_create_next_question(db, "me")
    assert turn is not None and not done
    assert turn.question_text == "When would you choose a monitor over a semaphore?"
    assert len(llm.prompts) == 2


async def _turn_id(db: Any, session_id: str, number: int) -> str:
    from sqlalchemy import select

    stmt = select(Turn.id).where(Turn.session_id == session_id, Turn.turn_number == number)
    return str((await db.execute(stmt)).scalar_one())


class ScoredStore(FixedStore):
    """Unit matches with falling relevance: chunks 0-2 are on the unit, 3-4 barely touch it."""

    async def retrieve(self, subject_id: str, query: str, top_k: Optional[int] = None) -> RetrievedContext:
        found = [c.model_copy(update={"score": s}) for c, s in zip(self.chunks, (0.9, 0.8, 0.7, 0.2, 0.1, 0.05))]
        return RetrievedContext(subject_id=subject_id, query=query, sources=found[: top_k or 4], combined_context="x")


@pytest.mark.asyncio
async def test_weak_matches_for_a_unit_are_never_picked_while_strong_ones_remain() -> None:
    starts = set()
    for seed in range(30):
        llm = ScriptedLLM([_question(f"How do semaphores differ from monitors, case {seed}?")])
        examiner = ExaminerService(llm_provider=llm, rng=random.Random(seed))
        with patch.object(examiner_module, "get_rag_store", return_value=ScoredStore()):
            q = await examiner.generate_question("s", "OS", 3, [], units=[UNIT])
        starts.add(q.source_references[0]["chunk_index"])
    assert starts == {0, 1, 2}
