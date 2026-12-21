"""Separate examiner / grader models, and unpredictable, non-repeating viva questions."""

import json
import random
from typing import Any, Dict, List, Optional

import httpx
import pytest
from pydantic import ValidationError

from app.core.config import Settings, settings
from app.models.session import SessionStatus, VivaSession
from app.models.subject import Subject
from app.models.turn import Turn
from app.models.user import User
from app.schemas.turn import GraderResult, RubricBreakdown
from app.services.bloom import ANGLES_BY_LEVEL, BLOOM_LEVELS
from app.services.examiner import (
    FALLBACK_QUESTIONS,
    ExaminerService,
    is_repeat,
)
from app.services.grader import GraderService
from app.services.llm import get_role_llm_provider
from app.services.llm.gemini import GeminiProvider
from app.services.llm.grok import GrokProvider
from app.services.llm.mock import MockLLMProvider
from app.services.llm.ollama import OllamaProvider
from app.services.rag import DocumentChunk, get_rag_store
from app.services.session_state import VivaSessionOrchestrator
from tests.conftest import test_async_session

# --------------------------------------------------------------------------- Two models


def test_roles_fall_back_to_the_shared_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "LLM_PROVIDER", "ollama")
    monkeypatch.setattr(settings, "OLLAMA_MODEL", "gemma2:2b")
    for role in ("examiner", "grader"):
        provider = get_role_llm_provider(role)  # type: ignore[arg-type]
        assert isinstance(provider, OllamaProvider)
        assert provider.model == "gemma2:2b"
    assert get_role_llm_provider("examiner").temperature == settings.EXAMINER_TEMPERATURE
    assert get_role_llm_provider("grader").temperature == settings.GRADER_TEMPERATURE


def test_examiner_and_grader_use_their_own_models(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "LLM_PROVIDER", "ollama")
    monkeypatch.setattr(settings, "EXAMINER_LLM_PROVIDER", "ollama")
    monkeypatch.setattr(settings, "EXAMINER_MODEL", "llama3.1:8b")
    monkeypatch.setattr(settings, "EXAMINER_TEMPERATURE", 1.0)
    monkeypatch.setattr(settings, "GRADER_LLM_PROVIDER", "gemini")
    monkeypatch.setattr(settings, "GRADER_MODEL", "")
    monkeypatch.setattr(settings, "GEMINI_MODEL", "gemini-2.0-flash")
    monkeypatch.setattr(settings, "GRADER_TEMPERATURE", 0.0)

    examiner_llm = get_role_llm_provider("examiner")
    grader_llm = get_role_llm_provider("grader")
    assert isinstance(examiner_llm, OllamaProvider)
    assert (examiner_llm.model, examiner_llm.temperature) == ("llama3.1:8b", 1.0)
    assert isinstance(grader_llm, GeminiProvider)
    assert (grader_llm.model, grader_llm.temperature) == ("gemini-2.0-flash", 0.0)

    # The services pick their own role when no provider is injected.
    assert isinstance(ExaminerService().llm, OllamaProvider)
    assert isinstance(GraderService().llm, GeminiProvider)


def _capture(seen: List[Dict[str, Any]], reply: Dict[str, Any]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json=reply)

    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_temperature_reaches_every_provider() -> None:
    seen: List[Dict[str, Any]] = []
    await OllamaProvider(transport=_capture(seen, {"response": "{}"}), temperature=0.9).generate_json("q")
    assert seen[-1]["options"] == {"temperature": 0.9}
    assert seen[-1]["format"] == "json" and seen[-1]["think"] is False

    schema = {"type": "object"}
    await OllamaProvider(transport=_capture(seen, {"response": "{}"})).generate_json("q", schema=schema)
    assert seen[-1]["format"] == schema

    gemini_reply = {"candidates": [{"content": {"parts": [{"text": "{}"}]}}]}
    await GeminiProvider(api_key="k", transport=_capture(seen, gemini_reply), temperature=0.2).generate_json("q")
    assert seen[-1]["generationConfig"] == {"responseMimeType": "application/json", "temperature": 0.2}
    await GeminiProvider(api_key="k", transport=_capture(seen, gemini_reply)).generate_json(
        "q", schema={"type": "object"}
    )
    assert seen[-1]["generationConfig"]["responseJsonSchema"] == {"type": "object"}

    grok_reply = {"choices": [{"message": {"content": "{}"}}]}
    await GrokProvider(api_key="k", transport=_capture(seen, grok_reply), temperature=0.0).generate_json("q")
    assert seen[-1]["temperature"] == 0.0

    # No temperature: the provider's own default, nothing sent.
    await OllamaProvider(transport=_capture(seen, {"response": "{}"})).generate_json("q")
    assert "options" not in seen[-1]


def test_role_settings_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EXAMINER_LLM_PROVIDER", "")  # blank in .env: use LLM_PROVIDER
    monkeypatch.setenv("GRADER_LLM_PROVIDER", "grok")
    monkeypatch.setenv("GRADER_TEMPERATURE", "0")
    loaded = Settings()
    assert loaded.EXAMINER_LLM_PROVIDER is None
    assert loaded.llm_provider_for("examiner") == loaded.LLM_PROVIDER
    assert loaded.llm_provider_for("grader") == "grok"
    assert loaded.GRADER_TEMPERATURE == 0.0

    monkeypatch.setenv("GRADER_TEMPERATURE", "3")
    with pytest.raises(ValidationError, match="between 0.0 and 2.0"):
        Settings()


def test_each_role_uses_its_own_gemini_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "EXAMINER_LLM_PROVIDER", "gemini")
    monkeypatch.setattr(settings, "GRADER_LLM_PROVIDER", "gemini")
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "shared-key")
    monkeypatch.setattr(settings, "EXAMINER_GEMINI_API_KEY", "")
    monkeypatch.setattr(settings, "GRADER_GEMINI_API_KEY", "grader-key")
    examiner_llm = get_role_llm_provider("examiner")
    grader_llm = get_role_llm_provider("grader")
    assert isinstance(examiner_llm, GeminiProvider) and isinstance(grader_llm, GeminiProvider)
    assert examiner_llm.api_key == "shared-key"  # no key of its own: the shared one
    assert grader_llm.api_key == "grader-key"


def test_mock_role_provider_rejected_outside_testing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("DEMO_MODE", "false")
    monkeypatch.setenv("STT_PROVIDER", "whisper")
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("GRADER_LLM_PROVIDER", "mock")
    with pytest.raises(ValidationError, match="GRADER_LLM_PROVIDER='mock' is only permitted"):
        Settings()


# --------------------------------------------------------------------------- Variety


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


def _question(text: str, topic: str = "Topic") -> Dict[str, Any]:
    return {"topic": topic, "question_type": "conceptual", "question_text": text, "expected_key_points": ["a", "b"]}


def test_question_type_suits_the_bloom_level_and_never_repeats_back_to_back() -> None:
    examiner = ExaminerService(llm_provider=MockLLMProvider(), rng=random.Random(7))
    analyze = {examiner.determine_next_question_type(3, 4, ["warmup", "why"]) for _ in range(200)}
    assert analyze == set(BLOOM_LEVELS[4].question_types) - {"why"}

    understand = {examiner.determine_next_question_type(3, 2, ["warmup", "conceptual"]) for _ in range(200)}
    assert understand == {"why"}

    # A type already used twice in the last three questions is rested; probes do not count.
    rested = {
        examiner.determine_next_question_type(5, 4, ["warmup", "why", "probe", "why", "what_if"]) for _ in range(200)
    }
    assert rested == {"compare_contrast"}

    # A level with a single type uses it even straight after itself.
    assert examiner.determine_next_question_type(4, 5, ["warmup", "evaluate"]) == "evaluate"
    assert examiner.determine_next_question_type(4, 6, ["warmup", "create"]) == "create"
    assert examiner.determine_next_question_type(1, 3, []) == "warmup"


def test_warmups_vary_but_always_ask_for_an_introduction() -> None:
    examiner = ExaminerService(llm_provider=MockLLMProvider(), rng=random.Random(1))
    warmups = {examiner.warmup_question("Computer Networks") for _ in range(60)}
    assert len(warmups) >= 5
    assert all("introduce yourself" in w and "Computer Networks" in w for w in warmups)


def test_repeat_detection() -> None:
    asked = ["What are the four Coffman conditions required for a deadlock to occur?"]
    assert is_repeat("What are the four Coffman conditions for deadlock to occur?", asked)
    assert not is_repeat("How does the Banker's algorithm decide whether a request is safe?", asked)
    assert not is_repeat("anything", [])


@pytest.fixture
def material() -> Any:
    store = get_rag_store()
    subject_id = "subj-variety"
    store._in_memory_chunks[subject_id] = [  # type: ignore[attr-defined]
        DocumentChunk(
            chunk_id=f"doc1_{i}",
            document_id="doc1",
            subject_id=subject_id,
            filename="notes.pdf",
            page=i + 1,
            chunk_index=i,
            text=f"Section {i} topic{i} " + " ".join(f"detail{i}word{j}" for j in range(40)),
        )
        for i in range(6)
    ]
    yield subject_id
    store._in_memory_chunks.pop(subject_id, None)  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_sampling_skips_material_already_used(material: str) -> None:
    store = get_rag_store()
    used = {("doc1", i) for i in range(5)}
    for seed in range(10):
        picked = await store.sample_chunks(material, 1, exclude=used, rng=random.Random(seed))
        assert [(p.document_id, p.chunk_index) for p in picked] == [("doc1", 5)]
    # Once everything has been used, any chunk may come back rather than none.
    all_used = used | {("doc1", 5)}
    assert len(await store.sample_chunks(material, 1, exclude=all_used)) == 1


@pytest.mark.asyncio
async def test_question_is_seeded_from_unused_material_with_history_in_prompt(material: str) -> None:
    llm = ScriptedLLM([_question("How would topic5 behave under heavy load?", "topic5")])
    examiner = ExaminerService(llm_provider=llm, rng=random.Random(3))
    used = [{"document_id": "doc1", "chunk_index": i} for i in range(5)]
    asked = ["Introduce yourself.", "What is topic0 used for?"]

    q = await examiner.generate_question(
        subject_id=material,
        subject_name="Networks",
        turn_number=3,
        covered_topics=["Introduction", "topic0"],
        current_running_score=6.0,
        previous_question_types=["warmup", "conceptual"],
        previous_questions=asked,
        used_sources=used,
    )

    assert q.question_text == "How would topic5 behave under heavy load?"
    assert q.expected_key_points == ["a", "b"]
    assert q.source_references[0]["chunk_index"] == 5  # the only unused chunk leads
    prompt = llm.prompts[0]
    assert "- What is topic0 used for?" in prompt  # earlier questions are shown to the model
    assert "Section 5" in prompt
    assert any(angle in prompt for angle in ANGLES_BY_LEVEL[2])  # no graded history: start at L2
    assert q.bloom_level == 2
    assert q.question_type != "conceptual"  # not the previous type again


@pytest.mark.asyncio
async def test_a_repeated_question_is_regenerated(material: str) -> None:
    asked = ["What are the four Coffman conditions for a deadlock?"]
    llm = ScriptedLLM(
        [
            _question("What are the four Coffman conditions needed for a deadlock?"),
            _question("Why does breaking circular wait prevent deadlock in practice?", "Deadlock prevention"),
        ]
    )
    examiner = ExaminerService(llm_provider=llm, rng=random.Random(5))
    q = await examiner.generate_question(material, "OS", 3, ["Deadlocks"], previous_questions=asked)
    assert len(llm.prompts) == 2
    assert q.question_text.startswith("Why does breaking circular wait")
    assert q.topic == "Deadlock prevention"


@pytest.mark.asyncio
async def test_model_failure_falls_back_to_a_subject_neutral_unasked_question() -> None:
    examiner = ExaminerService(llm_provider=ScriptedLLM([]), rng=random.Random(2))
    asked = [FALLBACK_QUESTIONS[0].format(subject="Economics")]
    seen = set()
    for _ in range(30):
        q = await examiner.generate_question("no-material", "Economics", 4, [], previous_questions=asked)
        assert "Economics" in q.question_text
        assert "deadlock" not in q.question_text.lower()  # no Operating Systems leftovers
        assert q.question_text not in asked
        seen.add(q.question_text)
    assert len(seen) >= 3


@pytest.mark.asyncio
async def test_without_material_the_prompt_says_so() -> None:
    llm = ScriptedLLM([_question("Explain elasticity of demand with an example.")])
    examiner = ExaminerService(llm_provider=llm, rng=random.Random(4))
    await examiner.generate_question("no-material", "Economics", 2, [])
    assert "No study material has been uploaded for Economics" in llm.prompts[0]
    assert "Coffman" not in llm.prompts[0]


# --------------------------------------------------------------------------- Grader gets the material


class RecordingGrader(GraderService):
    def __init__(self) -> None:
        super().__init__(llm_provider=MockLLMProvider())
        self.calls: List[Dict[str, Any]] = []

    async def grade_answer(self, **kwargs: Any) -> GraderResult:  # type: ignore[override]
        self.calls.append(kwargs)
        return GraderResult(
            score_0_10=7.0,
            rubric=RubricBreakdown(correctness=7, completeness=7, clarity=7, depth=7),
            feedback="ok",
        )


@pytest.mark.asyncio
async def test_grader_receives_key_points_and_source_excerpts(student_user: User, material: str) -> None:
    llm = ScriptedLLM([_question("How does topic3 interact with topic4?")])
    grader = RecordingGrader()
    orchestrator = VivaSessionOrchestrator(
        examiner=ExaminerService(llm_provider=llm, rng=random.Random(9)), grader=grader
    )
    async with test_async_session() as db:
        db.add(Subject(id=material, name="Networks", code="NET9", description="", teacher_id="t"))
        db.add(
            VivaSession(
                id="sess-variety",
                student_id=student_user.id,
                subject_id=material,
                status=SessionStatus.IN_PROGRESS,
                recording_consent=True,
            )
        )
        db.add(
            Turn(
                session_id="sess-variety",
                turn_number=1,
                question_text="Hi",
                question_type="warmup",
                transcript="Hello",
                score_0_10=5,
            )
        )
        await db.commit()

        turn, done = await orchestrator.get_or_create_next_question(db, "sess-variety")
        assert turn is not None and not done
        assert turn.expected_key_points == ["a", "b"]

        await orchestrator.evaluate_turn_submission(
            db=db,
            session_id="sess-variety",
            turn_id=turn.id,
            student_transcript="They share a buffer.",
            word_timestamps=[],
            audio_duration_seconds=2.0,
            onset_latency_seconds=1.0,
        )

    call = grader.calls[0]
    assert call["expected_key_points"] == ["a", "b"]
    assert "Section" in call["retrieved_context"]  # the excerpts, not empty strings
