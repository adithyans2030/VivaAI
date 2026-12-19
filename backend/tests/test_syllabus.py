"""Syllabus units and course outcomes: validation, how a viva covers them, and the reports."""

import random
from typing import Any, Dict, List, Optional

import pytest
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.core.security import create_access_token
from app.models.session import SessionStatus, VivaSession
from app.models.subject import Subject
from app.models.turn import Turn
from app.models.user import User
from app.schemas.subject import SubjectCreate, SubjectResponse
from app.schemas.turn import GraderResult, RubricBreakdown
from app.services.examiner import ExaminerService
from app.services.grader import GraderService
from app.services.llm.mock import MockLLMProvider
from app.services.rag import DocumentChunk, get_rag_store
from app.services.session_state import VivaSessionOrchestrator
from app.services.syllabus import (
    CourseOutcome,
    SyllabusUnit,
    check_syllabus,
    choose_outcome,
    choose_unit,
    outcome_breakdown,
    parse_units,
    unit_breakdown,
    unit_cell,
)
from tests.conftest import test_async_session

OUTCOMES = [
    {"code": "CO1", "description": "Explain the scope of fundamental rights", "bloom_level": 2},
    {"code": "CO2", "description": "Apply Article 19 restrictions to facts", "bloom_level": 3},
    {"code": "CO3", "description": "Critique landmark free speech judgments", "bloom_level": 5},
]
UNITS = [
    {
        "number": 1,
        "title": "Introduction to Rights",
        "topics": "Part III, State under Article 12",
        "course_outcomes": ["CO1"],
    },
    {
        "number": 2,
        "title": "Freedom of Speech",
        "topics": "Article 19(1)(a), reasonable restrictions, sedition",
        "course_outcomes": ["CO2", "CO3"],
    },
]


class ScriptedLLM(MockLLMProvider):
    def __init__(self, replies: List[Dict[str, Any]]):
        super().__init__()
        self.replies = list(replies)
        self.prompts: List[str] = []

    async def generate_json(self, prompt: str, system: Optional[str] = None) -> Dict[str, Any]:
        self.prompts.append(prompt)
        if not self.replies:
            raise RuntimeError("model offline")
        return self.replies.pop(0)


def _question(text: str) -> Dict[str, Any]:
    return {"topic": "T", "question_type": "x", "question_text": text, "expected_key_points": ["a"]}


def _units() -> List[SyllabusUnit]:
    return [SyllabusUnit.model_validate(u) for u in UNITS]


def _outcomes() -> List[CourseOutcome]:
    return [CourseOutcome.model_validate(o) for o in OUTCOMES]


# --------------------------------------------------------------------------- Validation


def test_codes_are_normalised() -> None:
    assert CourseOutcome(code=" co 1 ", description=" Explain ").code == "CO1"
    unit = SyllabusUnit(number=1, title=" Rights ", course_outcomes=["co1", "CO1", " co2"])
    assert unit.course_outcomes == ["CO1", "CO2"] and unit.title == "Rights"
    with pytest.raises(ValidationError):
        CourseOutcome(code="CO-1", description="x")
    with pytest.raises(ValidationError):
        CourseOutcome(code="CO1", description="x", bloom_level=7)


@pytest.mark.parametrize(
    "units, outcomes, message",
    [
        ([], [{"code": "CO1", "description": "a"}, {"code": "co1", "description": "b"}], "unique: CO1"),
        ([{"number": 1, "title": "A"}, {"number": 1, "title": "B"}], [], "Unit numbers must be unique: 1"),
        (
            [{"number": 2, "title": "A", "course_outcomes": ["CO9"]}],
            OUTCOMES,
            "Unit 2 refers to course outcomes that do not exist: CO9",
        ),
    ],
)
def test_inconsistent_syllabus_is_rejected(units: List[Any], outcomes: List[Any], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        check_syllabus(
            [SyllabusUnit.model_validate(u) for u in units], [CourseOutcome.model_validate(o) for o in outcomes]
        )
    with pytest.raises(ValidationError, match=message):
        SubjectCreate(name="Con Law", code="LAW2", units=units, course_outcomes=outcomes)


def test_stored_syllabus_is_read_tolerantly() -> None:
    # Subjects from before syllabi existed store NULL; a broken entry is dropped, the rest kept.
    assert parse_units(None) == []
    units = parse_units([{"number": 3, "title": "C"}, {"number": "x"}, {"number": 1, "title": "A"}])
    assert [u.number for u in units] == [1, 3]


# --------------------------------------------------------------------------- Choosing unit and outcome


def test_units_are_spread_across_the_viva() -> None:
    rng = random.Random(1)
    units = _units()
    assert choose_unit(units, [1], rng).number == 2  # type: ignore[union-attr]
    assert choose_unit(units, [2, None, 1, 2], rng).number == 1  # type: ignore[union-attr]
    assert {choose_unit(units, [], rng).number for _ in range(50)} == {1, 2}  # type: ignore[union-attr]
    assert choose_unit([], [], rng) is None


def test_outcome_comes_from_the_unit_least_assessed_then_closest_level() -> None:
    rng = random.Random(1)
    units, outcomes = _units(), _outcomes()
    unit2 = units[1]
    assert choose_outcome(unit2, outcomes, [], 5, rng).code == "CO3"  # type: ignore[union-attr]
    assert choose_outcome(unit2, outcomes, [], 3, rng).code == "CO2"  # type: ignore[union-attr]
    # CO2 already assessed: CO3 next, whatever the level.
    assert choose_outcome(unit2, outcomes, ["CO2"], 3, rng).code == "CO3"  # type: ignore[union-attr]
    # A unit with no outcomes listed, or no unit at all: any of the subject's outcomes.
    bare = SyllabusUnit(number=9, title="Misc")
    assert choose_outcome(bare, outcomes, [], 2, rng).code == "CO1"  # type: ignore[union-attr]
    assert choose_outcome(None, outcomes, ["CO1", "CO2"], 2, rng).code == "CO3"  # type: ignore[union-attr]
    assert choose_outcome(unit2, [], [], 3, rng) is None


def test_breakdowns_list_every_outcome_and_unit() -> None:
    rows = outcome_breakdown(_outcomes(), [("CO2", 8.0), ("CO2", 6.0), (None, 9.0), ("CO7", 4.0), ("CO1", None)])
    assert [(r["code"], r["questions"], r["average_score"]) for r in rows] == [
        ("CO1", 0, None),
        ("CO2", 2, 7.0),
        ("CO3", 0, None),
        ("CO7", 1, 4.0),  # tagged on a question, since removed from the subject
    ]
    units = unit_breakdown(_units(), [(2, 5.0), (2, 7.0)])
    assert [(u["number"], u["questions"], u["average_score"]) for u in units] == [(1, 0, None), (2, 2, 6.0)]
    assert unit_cell(_units(), 2) == "Unit 2: Freedom of Speech"
    assert unit_cell(_units(), 5) == "Unit 5" and unit_cell(_units(), None) == ""


# --------------------------------------------------------------------------- Examiner


@pytest.fixture
def law_material() -> Any:
    store = get_rag_store()
    subject_id = "subj-syllabus"
    texts = [
        "State under Article 12 includes government and parliament",
        "Article 19(1)(a) guarantees freedom of speech and expression",
        "Reasonable restrictions on speech under Article 19(2) include sedition and public order",
        "Right to life under Article 21 covers privacy",
    ]
    store._in_memory_chunks[subject_id] = [  # type: ignore[attr-defined]
        DocumentChunk(
            chunk_id=f"law_{i}",
            document_id="law",
            subject_id=subject_id,
            filename="conlaw.pdf",
            page=i + 1,
            chunk_index=i,
            text=t,
        )
        for i, t in enumerate(texts)
    ]
    yield subject_id
    store._in_memory_chunks.pop(subject_id, None)  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_question_is_drawn_from_the_unit_and_tagged(law_material: str) -> None:
    llm = ScriptedLLM([_question("Does a ban on a satirical poster survive Article 19(2)?")])
    examiner = ExaminerService(llm_provider=llm, rng=random.Random(3))
    q = await examiner.generate_question(
        law_material,
        "Constitutional Law",
        3,
        [],
        bloom_history=[(2, 8.0)],  # next level: L3
        discipline="law",
        units=_units(),
        outcomes=_outcomes(),
        syllabus_history=[(None, None), (1, "CO1")],  # unit 1 already asked: unit 2 next
    )
    assert (q.unit_number, q.course_outcome, q.bloom_level) == (2, "CO2", 3)
    # The best unused match for the unit leads the material, not a random chunk.
    assert q.source_references[0]["chunk_index"] in (1, 2)
    prompt = llm.prompts[0]
    assert "SYLLABUS UNIT FOR THIS QUESTION: Unit 2: Freedom of Speech" in prompt
    assert "UNIT TOPICS: Article 19(1)(a), reasonable restrictions, sedition" in prompt
    assert "COURSE OUTCOME THIS QUESTION ASSESSES: CO2: Apply Article 19 restrictions to facts" in prompt
    assert "{{" not in prompt


@pytest.mark.asyncio
async def test_unit_retrieval_skips_material_already_used(law_material: str) -> None:
    llm = ScriptedLLM([_question("Why is sedition treated as a restriction on speech at all?")])
    examiner = ExaminerService(llm_provider=llm, rng=random.Random(3))
    used = [{"document_id": "law", "chunk_index": 1}, {"document_id": "law", "chunk_index": 2}]
    q = await examiner.generate_question(
        law_material, "Constitutional Law", 3, [], units=[_units()[1]], used_sources=used
    )
    assert q.source_references[0]["chunk_index"] not in (1, 2)


@pytest.mark.asyncio
async def test_without_a_syllabus_nothing_changes(law_material: str) -> None:
    llm = ScriptedLLM([_question("How does Article 21 protect privacy?")])
    q = await ExaminerService(llm_provider=llm, rng=random.Random(3)).generate_question(
        law_material, "Constitutional Law", 2, []
    )
    assert (q.unit_number, q.course_outcome) == (None, None)
    assert "SYLLABUS UNIT" not in llm.prompts[0] and "COURSE OUTCOME" not in llm.prompts[0]
    assert "{{" not in llm.prompts[0]


@pytest.mark.asyncio
async def test_outcomes_without_units_still_tag_questions() -> None:
    llm = ScriptedLLM([_question("What does the State mean for fundamental rights?")])
    q = await ExaminerService(llm_provider=llm, rng=random.Random(3)).generate_question(
        "no-material", "Constitutional Law", 2, [], outcomes=_outcomes()
    )
    assert q.unit_number is None and q.course_outcome == "CO1"  # closest to L2
    assert "SYLLABUS UNIT" not in llm.prompts[0]
    assert "Make the question assess this course outcome" in llm.prompts[0]


@pytest.mark.asyncio
async def test_fallback_and_probe_tags() -> None:
    examiner = ExaminerService(llm_provider=ScriptedLLM([]), rng=random.Random(3))
    fallback = await examiner.generate_question("no-material", "Law", 2, [], units=_units(), outcomes=_outcomes())
    assert (fallback.unit_number, fallback.course_outcome) == (None, None)  # generic stand-in

    probe = await ExaminerService(
        llm_provider=ScriptedLLM([{"question_text": "Which word in your answer carries the restriction?"}]),
        rng=random.Random(3),
    ).generate_question(
        "no-material",
        "Law",
        4,
        [],
        followup_context={"question": "Q", "answer": "A", "bloom_level": 3, "unit_number": 2, "course_outcome": "CO2"},
        units=_units(),
        outcomes=_outcomes(),
    )
    assert probe.question_type == "probe" and (probe.unit_number, probe.course_outcome) == (2, "CO2")


# --------------------------------------------------------------------------- A whole viva


class FixedGrader(GraderService):
    def __init__(self, scores: List[float]) -> None:
        super().__init__(llm_provider=MockLLMProvider())
        self.scores = list(scores)

    async def grade_answer(self, **kwargs: Any) -> GraderResult:  # type: ignore[override]
        s = self.scores.pop(0)
        return GraderResult(
            score_0_10=s,
            rubric=RubricBreakdown(correctness=s, completeness=s, clarity=s, depth=s),
            feedback="ok",
            followup_needed=False,
            followup_type="none",
        )


@pytest.mark.asyncio
async def test_viva_covers_units_and_reports_by_outcome(student_user: User) -> None:
    questions = [
        "Is a municipal corporation the State under Article 12, and why?",
        "Would banning a protest song pass the reasonable restrictions test?",
        "Which test decides whether a private university counts as the State?",
    ]
    llm = ScriptedLLM([_question(q) for q in questions])
    orchestrator = VivaSessionOrchestrator(
        examiner=ExaminerService(llm_provider=llm, rng=random.Random(5)), grader=FixedGrader([8.0, 6.0, 4.0])
    )
    async with test_async_session() as db:
        db.add(
            Subject(
                id="subj-syl",
                name="Constitutional Law",
                code="SYL1",
                description="",
                school="law",
                course_outcomes=OUTCOMES,
                units=UNITS,
                teacher_id="t",
            )
        )
        db.add(
            VivaSession(
                id="sess-syl",
                student_id=student_user.id,
                subject_id="subj-syl",
                status=SessionStatus.IN_PROGRESS,
                recording_consent=True,
            )
        )
        db.add(
            Turn(
                session_id="sess-syl",
                turn_number=1,
                question_text="Hi",
                question_type="warmup",
                transcript="Hello",
                score_0_10=5,
            )
        )
        await db.commit()

        units_asked = []
        for _ in range(3):
            turn, _done = await orchestrator.get_or_create_next_question(db, "sess-syl")
            assert turn is not None and turn.course_outcome
            units_asked.append(turn.unit_number)
            await orchestrator.evaluate_turn_submission(
                db=db,
                session_id="sess-syl",
                turn_id=turn.id,
                student_transcript="An answer.",
                word_timestamps=[],
                audio_duration_seconds=2.0,
                onset_latency_seconds=1.0,
            )

        # Both units come up before either repeats.
        assert sorted(units_asked[:2]) == [1, 2]

        # finalize_session must work with only the turns loaded (the WebSocket handler's case).
        session = (
            await db.execute(
                select(VivaSession).where(VivaSession.id == "sess-syl").options(selectinload(VivaSession.turns))
            )
        ).scalar_one()
        report = await orchestrator.finalize_session(db, session)

    by_code = {r["code"]: r for r in report["outcome_breakdown"]}
    assert set(by_code) == {"CO1", "CO2", "CO3"}
    assert sum(r["questions"] for r in by_code.values()) == 3
    assert [u["number"] for u in report["unit_breakdown"]] == [1, 2]
    assert all(t["course_outcome"] for t in report["turn_summaries"][1:])


# --------------------------------------------------------------------------- API


@pytest.mark.asyncio
async def test_api_saves_and_checks_the_syllabus(client: Any, teacher_user: User) -> None:
    headers = {"Authorization": f"Bearer {create_access_token(subject=teacher_user.id, role=teacher_user.role.value)}"}
    created = await client.post(
        "/api/v1/subjects",
        headers=headers,
        json={"name": "Con Law", "code": "LAWSYL", "course_outcomes": OUTCOMES, "units": UNITS},
    )
    assert created.status_code == 201
    body = created.json()
    assert [o["code"] for o in body["course_outcomes"]] == ["CO1", "CO2", "CO3"]
    assert body["units"][1]["course_outcomes"] == ["CO2", "CO3"]
    sid = body["id"]

    # Units naming an outcome the subject does not have.
    bad_units = await client.put(
        f"/api/v1/subjects/{sid}",
        headers=headers,
        json={"units": [{"number": 1, "title": "A", "course_outcomes": ["CO8"]}]},
    )
    assert bad_units.status_code == 422 and "CO8" in bad_units.text
    # Removing an outcome that a stored unit still uses.
    drop_used = await client.put(f"/api/v1/subjects/{sid}", headers=headers, json={"course_outcomes": OUTCOMES[:1]})
    assert drop_used.status_code == 422 and "CO2" in drop_used.text
    unchanged = (await client.get(f"/api/v1/subjects/{sid}", headers=headers)).json()
    assert len(unchanged["course_outcomes"]) == 3

    # Replacing both together is fine; an empty list clears the syllabus.
    ok = await client.put(
        f"/api/v1/subjects/{sid}",
        headers=headers,
        json={"course_outcomes": OUTCOMES[:1], "units": [{"number": 1, "title": "Only", "course_outcomes": ["co1"]}]},
    )
    assert ok.status_code == 200 and ok.json()["units"] == [
        {"number": 1, "title": "Only", "topics": "", "course_outcomes": ["CO1"]}
    ]
    cleared = await client.put(f"/api/v1/subjects/{sid}", headers=headers, json={"units": [], "course_outcomes": []})
    assert cleared.status_code == 200 and cleared.json()["units"] == [] and cleared.json()["course_outcomes"] == []


def test_subject_without_syllabus_reads_as_empty_lists() -> None:
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc)
    subject = Subject(id="s", name="Old", code="OLD1", description="", teacher_id="t", course_outcomes=None, units=None)
    subject.created_at = subject.updated_at = now
    subject.school, subject.program, subject.bloom_min, subject.bloom_max = "general", "", 1, 6
    subject.proctoring_mode, subject.identity_checks = "advisory", False
    response = SubjectResponse.model_validate(subject)
    assert response.units == [] and response.course_outcomes == []
