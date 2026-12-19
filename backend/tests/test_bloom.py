"""Bloom's taxonomy levels and school conventions in questioning, grading and reports."""

import random
import typing
from typing import Any, Dict, List, Optional

import pytest
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.models.session import SessionStatus, VivaSession
from app.models.subject import Subject
from app.models.turn import Turn
from app.models.user import User
from app.schemas.subject import School, SubjectCreate
from app.schemas.turn import GraderResult, RubricBreakdown
from app.services.bloom import (
    ANGLES_BY_LEVEL,
    BLOOM_LEVELS,
    DISCIPLINES,
    GRADING_WEIGHTS,
    START_LEVEL,
    bloom_breakdown,
    get_discipline,
    level_label,
    next_level,
)
from app.services.examiner import ExaminerService
from app.services.grader import GraderService
from app.services.llm.mock import MockLLMProvider
from app.services.session_state import VivaSessionOrchestrator
from tests.conftest import test_async_session


class ScriptedLLM(MockLLMProvider):
    """Returns the queued replies in order and records every prompt."""

    def __init__(self, replies: List[Dict[str, Any]]):
        super().__init__()
        self.replies = list(replies)
        self.prompts: List[str] = []

    async def generate_json(
        self, prompt: str, system: Optional[str] = None, schema: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        self.prompts.append(prompt)
        if not self.replies:
            raise RuntimeError("model offline")
        return self.replies.pop(0)


def _question(text: str) -> Dict[str, Any]:
    return {"topic": "T", "question_type": "x", "question_text": text, "expected_key_points": ["a", "b"]}


# --------------------------------------------------------------------------- Definitions


def test_every_level_and_school_is_fully_defined() -> None:
    assert sorted(BLOOM_LEVELS) == [1, 2, 3, 4, 5, 6]
    for level in BLOOM_LEVELS.values():
        assert level.question_types and ANGLES_BY_LEVEL[level.level]
        assert level.max_words <= 70  # still speakable
    # The API's school choices are exactly the disciplines the examiner knows.
    assert set(typing.get_args(School)) == set(DISCIPLINES)
    for school in DISCIPLINES.values():
        assert set(school.patterns) <= set(BLOOM_LEVELS)
    assert get_discipline(None).key == "general"
    assert get_discipline("no-such-school").key == "general"


def test_grading_weights_sum_to_one_and_shift_towards_depth() -> None:
    for weights in GRADING_WEIGHTS.values():
        assert sum(weights) == pytest.approx(1.0)
    depth = [GRADING_WEIGHTS[level][3] for level in range(1, 7)]
    correctness = [GRADING_WEIGHTS[level][0] for level in range(1, 7)]
    assert depth == sorted(depth) and correctness == sorted(correctness, reverse=True)


def test_labels() -> None:
    assert level_label(4) == "L4 Analyze"
    assert level_label(None) == "" and level_label(9) == ""


# --------------------------------------------------------------------------- The ladder


@pytest.mark.parametrize(
    "history, expected",
    [
        ([], START_LEVEL),
        ([(None, 9.0)], START_LEVEL),  # the warm-up has no level and does not move the ladder
        ([(None, 5.0), (2, 8.0)], 3),  # strong: up
        ([(None, 5.0), (3, 5.5)], 3),  # middling: stay
        ([(None, 5.0), (3, 3.0)], 2),  # weak: down
        ([(None, 5.0), (3, None)], 3),  # grading failed: stay
        ([(2, 2.0), (1, 1.0)], 1),  # never below L1
        ([(6, 10.0)], 6),  # never above L6
        ([(3, 9.0), (None, 2.0)], 4),  # a fallback question (no level) is skipped
    ],
)
def test_next_level(history: List[Any], expected: int) -> None:
    assert next_level(history) == expected


@pytest.mark.parametrize(
    "context, expected",
    [
        ({"bloom_level": 3, "score": 6.0}, 4),  # one deeper than the question it follows
        ({"bloom_level": 3, "score": 2.0}, 3),  # a weak answer is probed at the same level
        ({"bloom_level": 6, "score": 9.0}, 6),
        ({"bloom_level": None, "score": 9.0}, 2),  # no level on the parent: use the ladder's
    ],
)
def test_probe_level(context: Dict[str, Any], expected: int) -> None:
    assert ExaminerService.probe_level(context, fallback_level=2) == expected


def test_breakdown_groups_graded_questions_by_level() -> None:
    rows = bloom_breakdown([(None, 9.0), (2, 8.0), (2, 6.0), (4, 3.0), (5, None)])
    assert rows == [
        {"level": 2, "label": "L2 Understand", "questions": 2, "average_score": 7.0},
        {"level": 4, "label": "L4 Analyze", "questions": 1, "average_score": 3.0},
    ]


# --------------------------------------------------------------------------- Examiner prompts


@pytest.mark.asyncio
async def test_question_prompt_carries_level_and_school() -> None:
    llm = ScriptedLLM([_question("Does Article 19(2) cover this speech, and why?")])
    examiner = ExaminerService(llm_provider=llm, rng=random.Random(4))
    q = await examiner.generate_question(
        "no-material",
        "Constitutional Law I",
        3,
        [],
        previous_question_types=["warmup", "conceptual"],
        bloom_history=[(None, 6.0), (2, 8.5)],
        discipline="law",
        program="BA LLB",
    )
    assert q.bloom_level == 3 and q.question_type in BLOOM_LEVELS[3].question_types
    prompt = llm.prompts[0]
    assert "L3 Apply" in prompt and BLOOM_LEVELS[3].demand in prompt
    assert DISCIPLINES["law"].style in prompt and DISCIPLINES["law"].patterns[3] in prompt
    assert DISCIPLINES["law"].avoid in prompt and "programme: BA LLB" in prompt
    assert f"at most {BLOOM_LEVELS[3].max_sentences} sentences and {BLOOM_LEVELS[3].max_words} words" in prompt
    assert any(angle in prompt for angle in ANGLES_BY_LEVEL[3])
    assert "{{" not in prompt  # every placeholder filled


@pytest.mark.asyncio
async def test_general_subject_uses_the_generic_level_demand() -> None:
    llm = ScriptedLLM([_question("Which would you pick here, and on what grounds?")])
    examiner = ExaminerService(llm_provider=llm, rng=random.Random(4))
    q = await examiner.generate_question("no-material", "Ethics", 5, [], bloom_history=[(4, 9.0)])
    assert q.bloom_level == 5 and q.question_type == "evaluate"
    assert f"HOW THIS LEVEL LOOKS IN THIS DISCIPLINE: {BLOOM_LEVELS[5].demand}" in llm.prompts[0]
    assert "programme:" not in llm.prompts[0]


@pytest.mark.asyncio
async def test_fallback_question_records_no_level() -> None:
    examiner = ExaminerService(llm_provider=ScriptedLLM([]), rng=random.Random(4))
    q = await examiner.generate_question("no-material", "Economics", 3, [], bloom_history=[(2, 9.0)])
    assert q.bloom_level is None and q.question_text


@pytest.mark.asyncio
async def test_probe_is_one_level_up_and_prompted_with_it() -> None:
    llm = ScriptedLLM([{"question_text": "So which criterion would make you change your verdict?"}])
    examiner = ExaminerService(llm_provider=llm, rng=random.Random(4))
    q = await examiner.generate_question(
        "no-material",
        "Abnormal Psychology",
        4,
        [],
        followup_context={"question": "Q", "answer": "A", "type": "probe", "bloom_level": 4, "score": 6.0},
        bloom_history=[(4, 6.0)],
        discipline="social_sciences_humanities",
    )
    assert q.question_type == "probe" and q.bloom_level == 5
    assert "L5 Evaluate" in llm.prompts[0] and DISCIPLINES["social_sciences_humanities"].style in llm.prompts[0]
    assert "{{" not in llm.prompts[0]


# --------------------------------------------------------------------------- Grading


def _grading_reply(correctness: float, completeness: float, clarity: float, depth: float) -> Dict[str, Any]:
    return {
        "rubric": {
            "correctness": correctness,
            "completeness": completeness,
            "clarity": clarity,
            "depth": depth,
            "missing_points": [],
            "incorrect_claims": [],
        },
        "feedback": "ok",
        "followup_needed": False,
        "followup_type": "none",
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("level", [None, 1, 3, 5, 6])
async def test_score_uses_the_level_weights(level: Optional[int]) -> None:
    llm = ScriptedLLM([_grading_reply(10, 8, 6, 2)])
    grader = GraderService(llm_provider=llm)
    result = await grader.grade_answer(
        subject_name="Law",
        question_text="Q",
        student_answer="An answer that recites the rule.",
        expected_key_points=["a"],
        bloom_level=level,
        discipline="law",
    )
    w = GRADING_WEIGHTS[level]
    assert result.score_0_10 == round(10 * w[0] + 8 * w[1] + 6 * w[2] + 2 * w[3], 1)
    prompt = llm.prompts[0]
    assert "(Law)" in prompt and "{{" not in prompt
    if level is not None:
        assert level_label(level) in prompt and BLOOM_LEVELS[level].good_answer in prompt


@pytest.mark.asyncio
async def test_recital_scores_lower_at_evaluate_than_at_remember() -> None:
    """Accurate but shallow: fine for recall, weak for a judging question."""
    scores = {}
    for level in (1, 5):
        grader = GraderService(llm_provider=ScriptedLLM([_grading_reply(10, 9, 8, 2)]))
        result = await grader.grade_answer(
            subject_name="S", question_text="Q", student_answer="Recited.", expected_key_points=[], bloom_level=level
        )
        scores[level] = result.score_0_10
    assert scores[1] > scores[5]


# --------------------------------------------------------------------------- A whole viva


class FixedGrader(GraderService):
    """Gives each answer the next queued score and records the call."""

    def __init__(self, scores: List[float]) -> None:
        super().__init__(llm_provider=MockLLMProvider())
        self.scores = list(scores)
        self.calls: List[Dict[str, Any]] = []

    async def grade_answer(self, **kwargs: Any) -> GraderResult:  # type: ignore[override]
        self.calls.append(kwargs)
        s = self.scores.pop(0)
        return GraderResult(
            score_0_10=s,
            rubric=RubricBreakdown(correctness=s, completeness=s, clarity=s, depth=s),
            feedback="ok",
            followup_needed=False,
            followup_type="none",
        )


@pytest.mark.asyncio
async def test_viva_climbs_and_drops_the_ladder_and_reports_by_level(student_user: User) -> None:
    questions = [
        "Why does a firm's cost of capital rise with leverage?",
        "Compute the payback period for a project returning forty lakh yearly on one crore.",
        "Compare debt and equity financing for a growing Bengaluru startup.",
        "How would dividend policy change if retained earnings were taxed?",
    ]
    llm = ScriptedLLM([_question(q) for q in questions])
    grader = FixedGrader([9.0, 8.0, 3.0, 6.0])
    orchestrator = VivaSessionOrchestrator(
        examiner=ExaminerService(llm_provider=llm, rng=random.Random(2)), grader=grader
    )
    async with test_async_session() as db:
        db.add(
            Subject(
                id="subj-bloom",
                name="Corporate Finance",
                code="BLOOM1",
                description="",
                school="commerce_management",
                program="BCom",
                teacher_id="t",
            )
        )
        db.add(
            VivaSession(
                id="sess-bloom",
                student_id=student_user.id,
                subject_id="subj-bloom",
                status=SessionStatus.IN_PROGRESS,
                recording_consent=True,
            )
        )
        db.add(
            Turn(
                session_id="sess-bloom",
                turn_number=1,
                question_text="Hi",
                question_type="warmup",
                transcript="Hello",
                score_0_10=5,
            )
        )
        await db.commit()

        levels = []
        for _ in range(4):
            turn, done = await orchestrator.get_or_create_next_question(db, "sess-bloom")
            assert turn is not None and not done
            levels.append(turn.bloom_level)
            await orchestrator.evaluate_turn_submission(
                db=db,
                session_id="sess-bloom",
                turn_id=turn.id,
                student_transcript="An answer.",
                word_timestamps=[],
                audio_duration_seconds=2.0,
                onset_latency_seconds=1.0,
            )

        # 9.0 at L2 -> L3; 8.0 at L3 -> L4; 3.0 at L4 -> L3.
        assert levels == [2, 3, 4, 3]
        assert [c["bloom_level"] for c in grader.calls] == levels
        assert all(c["discipline"] == "commerce_management" for c in grader.calls)
        assert DISCIPLINES["commerce_management"].patterns[3] in llm.prompts[1]

        session = (
            await db.execute(
                select(VivaSession)
                .where(VivaSession.id == "sess-bloom")
                .options(selectinload(VivaSession.turns), selectinload(VivaSession.subject))
            )
        ).scalar_one()
        report = await orchestrator.finalize_session(db, session)

    assert report["bloom_breakdown"] == [
        {"level": 2, "label": "L2 Understand", "questions": 1, "average_score": 9.0},
        {"level": 3, "label": "L3 Apply", "questions": 2, "average_score": 7.0},
        {"level": 4, "label": "L4 Analyze", "questions": 1, "average_score": 3.0},
    ]
    assert [t["bloom_label"] for t in report["turn_summaries"]] == [
        "",
        "L2 Understand",
        "L3 Apply",
        "L4 Analyze",
        "L3 Apply",
    ]


def test_subject_school_defaults_to_general_and_rejects_unknown() -> None:
    assert SubjectCreate(name="Ethics", code="ETH1").school == "general"
    assert SubjectCreate(name="Torts", code="LAW1", school="law", program="BA LLB").school == "law"
    with pytest.raises(ValueError):
        SubjectCreate(name="X1", code="X1", school="astrology")  # type: ignore[arg-type]


# --------------------------------------------------------------------------- Teacher-set level range


@pytest.mark.parametrize(
    "history, lowest, highest, expected",
    [
        ([], 3, 6, 3),  # the start level is lifted into the range
        ([], 1, 1, 1),  # ...or lowered into it
        ([(4, 9.0)], 1, 4, 4),  # strong at the ceiling: stays at the ceiling
        ([(3, 2.0)], 3, 6, 3),  # weak at the floor: stays at the floor
        ([(5, 6.0)], 1, 3, 3),  # range narrowed mid-viva: pulled back inside
        ([(2, 9.0)], 2, 2, 2),  # a one-level range never moves
        ([(2, 9.0)], 1, 6, 3),  # full range: as before
    ],
)
def test_next_level_stays_in_the_teachers_range(history: List[Any], lowest: int, highest: int, expected: int) -> None:
    assert next_level(history, lowest, highest) == expected


def test_probe_level_stays_in_the_range() -> None:
    assert ExaminerService.probe_level({"bloom_level": 4, "score": 8.0}, 2, (1, 4)) == 4
    assert ExaminerService.probe_level({"bloom_level": None}, 2, (3, 6)) == 3


@pytest.mark.asyncio
async def test_viva_respects_the_subjects_range(student_user: User) -> None:
    questions = [
        "How would you judge a merger between two rival Indian telecom firms?",
        "Propose a capital structure for a family-run textile exporter in Tiruppur.",
        "Defend or reject a buyback when the share price is below book value.",
    ]
    llm = ScriptedLLM([_question(q) for q in questions])
    grader = FixedGrader([9.0, 2.0, 9.0])
    orchestrator = VivaSessionOrchestrator(
        examiner=ExaminerService(llm_provider=llm, rng=random.Random(2)), grader=grader
    )
    async with test_async_session() as db:
        db.add(
            Subject(
                id="subj-range",
                name="Strategic Finance",
                code="RANGE1",
                description="",
                school="commerce_management",
                bloom_min=5,
                bloom_max=6,
                teacher_id="t",
            )
        )
        db.add(
            VivaSession(
                id="sess-range",
                student_id=student_user.id,
                subject_id="subj-range",
                status=SessionStatus.IN_PROGRESS,
                recording_consent=True,
            )
        )
        db.add(
            Turn(
                session_id="sess-range",
                turn_number=1,
                question_text="Hi",
                question_type="warmup",
                transcript="Hello",
                score_0_10=5,
            )
        )
        await db.commit()

        levels = []
        for _ in range(3):
            turn, _done = await orchestrator.get_or_create_next_question(db, "sess-range")
            assert turn is not None
            levels.append(turn.bloom_level)
            await orchestrator.evaluate_turn_submission(
                db=db,
                session_id="sess-range",
                turn_id=turn.id,
                student_transcript="An answer.",
                word_timestamps=[],
                audio_duration_seconds=2.0,
                onset_latency_seconds=1.0,
            )

    # Starts at the floor (L5, not L2), climbs to L6, a weak answer drops it back to the floor only.
    assert levels == [5, 6, 5]


@pytest.mark.asyncio
async def test_api_sets_and_checks_the_range(client: Any, teacher_user: User) -> None:
    from app.core.security import create_access_token

    headers = {"Authorization": f"Bearer {create_access_token(subject=teacher_user.id, role=teacher_user.role.value)}"}
    resp = await client.post(
        "/api/v1/subjects", headers=headers, json={"name": "Intro Law", "code": "LAW101", "bloom_max": 4}
    )
    assert resp.status_code == 201
    subject = resp.json()
    assert (subject["bloom_min"], subject["bloom_max"]) == (1, 4)

    bad = await client.post(
        "/api/v1/subjects", headers=headers, json={"name": "Odd", "code": "ODD1", "bloom_min": 5, "bloom_max": 3}
    )
    assert bad.status_code == 422
    out_of_scale = await client.post(
        "/api/v1/subjects", headers=headers, json={"name": "Odd", "code": "ODD2", "bloom_max": 7}
    )
    assert out_of_scale.status_code == 422

    # Updating one end is checked against the stored other end, and a rejected update changes nothing.
    clash = await client.put(
        f"/api/v1/subjects/{subject['id']}", headers=headers, json={"bloom_min": 5, "school": "law"}
    )
    assert clash.status_code == 422 and "L5" in clash.text
    unchanged = (await client.get(f"/api/v1/subjects/{subject['id']}", headers=headers)).json()
    assert (unchanged["school"], unchanged["bloom_min"]) == ("general", 1)
    ok = await client.put(f"/api/v1/subjects/{subject['id']}", headers=headers, json={"bloom_min": 2, "bloom_max": 5})
    assert ok.status_code == 200 and (ok.json()["bloom_min"], ok.json()["bloom_max"]) == (2, 5)
