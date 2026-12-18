"""AI Examiner service for question formulation and adaptive topic progression.

Questions are kept unpredictable on purpose, so students cannot memorise a fixed list:
- each question starts from a randomly chosen, not yet used part of the subject's material;
- the question type is drawn at random from those that suit the student's running score;
- each prompt carries a randomly chosen framing (scenario, trade-off, prediction, ...);
- the examiner model runs at a high temperature (EXAMINER_TEMPERATURE);
- the questions already asked go into the prompt, and a near-repeat is regenerated.
Randomness comes from the operating system (SystemRandom) unless a seeded rng is injected.
"""

import random
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from pydantic import BaseModel

from app.core.logging import logger
from app.services.llm import get_role_llm_provider
from app.services.rag import RetrievedContext, SourceReference, get_rag_store

PROMPTS_DIR = Path(__file__).parent.parent / "prompts"
DEFAULT_PROMPT_VERSION = "v2"

# Question types that suit each performance band, with relative weights.
TYPES_STRONG = {"application": 3, "why": 3, "what_if": 3, "compare_contrast": 2}
TYPES_MIDDLE = {"conceptual": 3, "application": 3, "compare_contrast": 2, "why": 2, "what_if": 1}
TYPES_STRUGGLING = {"conceptual": 4, "why": 2, "application": 1}

# How the question is framed. Chosen at random per question; the type says what is tested,
# the framing says how it is asked.
QUESTION_ANGLES = [
    "Frame it around a short, concrete real-world scenario the candidate has to reason about.",
    "Ask the candidate to walk through a small worked example step by step.",
    "Ask what would go wrong, or change, if one key assumption or condition did not hold.",
    "Ask the candidate to explain the idea to a first-year student, without jargon.",
    "Ask about a trade-off: what is gained, what is lost, and when each choice is right.",
    "Ask the candidate to predict an outcome and justify the prediction.",
    "Start from a common misconception and ask the candidate to correct it.",
    "Ask how this idea connects to another concept from the same course material.",
    "Ask the candidate to justify why this approach exists at all: what problem does it solve?",
    "Ask the candidate to compare two closely related ideas from the material.",
    "Pose a brief troubleshooting situation and ask how the candidate would diagnose it.",
    "Ask for the reasoning behind one specific detail in the material, not a definition.",
]

PROBE_ANGLES = [
    "Ask the candidate to restate the idea in plain everyday words, with no textbook terms.",
    "Ask for a real-world example that is not from the course slides.",
    "Reverse one key assumption from their answer and ask what would happen.",
    "Ask them to justify the weakest step of their answer.",
    "Ask what would break first if their explanation were applied at a much larger scale.",
    "Give a small twist on the original situation and ask how their answer changes.",
]

WARMUP_QUESTIONS = [
    "Welcome to your oral viva in {subject}. Please introduce yourself briefly, and tell me which topic in this course you found most interesting.",
    "Hello, and welcome to your {subject} viva. To start, please introduce yourself and tell me which part of the course you found most challenging.",
    "Welcome. Before we begin on {subject}, please introduce yourself and tell me how you prepared for this viva.",
    "Good to meet you. Please introduce yourself, and tell me one idea from {subject} that you think is useful outside the classroom.",
    "Welcome to the {subject} viva. Please introduce yourself and mention a topic from the course you would happily explain to a friend.",
    "Hello. To warm up, please introduce yourself and tell me what you expected {subject} to be about before the course started.",
    "Welcome. Please introduce yourself, and tell me which topic in {subject} took you the longest to understand.",
    "Let's begin your {subject} viva. Please introduce yourself and describe one thing from the course that surprised you.",
]

# Used only when the examiner model fails; subject-neutral so they suit any course.
FALLBACK_QUESTIONS = [
    "Pick a concept from {subject} that you found hard at first, and explain it as if teaching a classmate.",
    "Describe a real-world situation where an idea from {subject} is used, and explain how it works there.",
    "What is one common misconception about a topic in {subject}, and why is it wrong?",
    "Choose two related ideas from {subject}. How do they differ, and when would you use each?",
    "Explain one important trade-off you studied in {subject}, with an example.",
    "If you had to explain the single most important idea in {subject} to someone outside the field, what would you say?",
    "Walk me through how you would solve a typical problem from {subject}, step by step.",
    "Which assumption in {subject} matters most in practice, and what happens when it does not hold?",
]
FALLBACK_KEY_POINTS = ["Accurate explanation of the chosen concept", "A relevant example", "Clear reasoning"]

PROBE_FALLBACKS = [
    "Can you explain that again in your own everyday words, without any textbook terms?",
    "Could you give a concrete real-world example of that, one that is not from the course slides?",
    "What would change in your answer if the main assumption behind it did not hold?",
    "Which part of your answer are you least sure about, and why?",
]

# Questions sharing this much of their vocabulary with an earlier one count as a repeat.
REPEAT_SIMILARITY = 0.6
_STOPWORDS = {
    "what", "which", "when", "where", "why", "how", "does", "the", "and", "that", "this", "with",
    "your", "you", "from", "into", "about", "would", "could", "explain", "describe", "please", "tell",
}  # fmt: skip


class GeneratedQuestion(BaseModel):
    turn_number: int
    topic: str
    question_type: str
    question_text: str
    expected_key_points: List[str] = []
    source_references: List[Dict[str, Any]] = []
    prompt_version: str = f"{DEFAULT_PROMPT_VERSION}.0"


def _content_words(text: str) -> Set[str]:
    return {w for w in re.findall(r"[a-z0-9']+", text.lower()) if len(w) > 2 and w not in _STOPWORDS}


def is_repeat(question: str, previous: Sequence[str], threshold: float = REPEAT_SIMILARITY) -> bool:
    """True when the question is (nearly) one already asked: same wording or mostly the same words."""
    words = _content_words(question)
    if not words:
        return False
    for earlier in previous:
        other = _content_words(earlier)
        if not other:
            continue
        if len(words & other) / len(words | other) >= threshold:
            return True
    return False


def _source_key(ref: Dict[str, Any]) -> Optional[Tuple[str, int]]:
    try:
        return str(ref["document_id"]), int(ref["chunk_index"])
    except (KeyError, TypeError, ValueError):
        return None


class ExaminerService:
    """Orchestrates adaptive viva voce questioning grounded in RAG subject context."""

    def __init__(
        self,
        prompt_version: str = DEFAULT_PROMPT_VERSION,
        llm_provider: Optional[Any] = None,
        rng: Optional[random.Random] = None,
    ):
        self.prompt_version = prompt_version
        self.llm = llm_provider or get_role_llm_provider("examiner")
        # Operating-system randomness: question order cannot be reproduced from a seed.
        self.rng = rng or random.SystemRandom()
        self.question_prompt_template = self._load_prompt("question_generation.txt")
        self.probe_prompt_template = self._load_prompt("followup_probe.txt")

    def _load_prompt(self, filename: str) -> str:
        prompt_path = PROMPTS_DIR / self.prompt_version / filename
        if not prompt_path.exists():
            raise FileNotFoundError(f"Versioned prompt template not found at '{prompt_path}'")
        return prompt_path.read_text(encoding="utf-8")

    def determine_next_question_type(
        self,
        turn_number: int,
        running_score: float,
        previous_types: List[str],
    ) -> str:
        """Pick a question type at random from those that suit the running score.

        Strong candidates (>= 7.5) get deeper application / why / what-if questions, struggling
        ones (< 5.0) mostly foundational conceptual ones. The previous type is not repeated, and a
        type already used twice in the last three questions is avoided.
        """
        if turn_number == 1:
            return "warmup"

        if running_score >= 7.5:
            weights = dict(TYPES_STRONG)
        elif running_score < 5.0:
            weights = dict(TYPES_STRUGGLING)
        else:
            weights = dict(TYPES_MIDDLE)

        recent = [t for t in previous_types if t != "warmup"][-3:]
        allowed = {
            t: w for t, w in weights.items() if (not recent or t != recent[-1]) and recent.count(t) < 2
        } or weights
        types = list(allowed)
        return self.rng.choices(types, weights=[allowed[t] for t in types], k=1)[0]

    def warmup_question(self, subject_name: str) -> str:
        return self.rng.choice(WARMUP_QUESTIONS).format(subject=subject_name)

    async def _gather_context(
        self,
        subject_id: str,
        preferred_topic: Optional[str],
        used_sources: Set[Tuple[str, int]],
    ) -> RetrievedContext:
        """Material for the next question: a random unused chunk plus chunks closely related to it."""
        rag_store = get_rag_store()
        if preferred_topic:
            return await rag_store.retrieve(subject_id, query=preferred_topic, top_k=3)

        seeds = await rag_store.sample_chunks(subject_id, count=1, exclude=used_sources, rng=self.rng)
        if not seeds:
            return RetrievedContext(subject_id=subject_id, query="")
        seed = seeds[0]
        related = await rag_store.retrieve(subject_id, query=seed.excerpt[:600], top_k=3)

        sources: List[SourceReference] = [seed]
        seen = {(seed.document_id, seed.chunk_index)}
        for s in related.sources:
            key = (s.document_id, s.chunk_index)
            if key not in seen and len(sources) < 3:
                seen.add(key)
                sources.append(s)
        combined = "\n\n---\n\n".join(f"[{s.filename} P.{s.page or 1}]: {s.excerpt}" for s in sources)
        return RetrievedContext(subject_id=subject_id, query=related.query, sources=sources, combined_context=combined)

    def _fill_question_prompt(
        self,
        subject_name: str,
        context_text: str,
        covered_topics: List[str],
        previous_questions: List[str],
        running_score: float,
        q_type: str,
        topic: str,
    ) -> str:
        asked = "\n".join(f"- {q}" for q in previous_questions[-12:]) or "None"
        replacements = {
            "{{subject_name}}": subject_name,
            "{{retrieved_context}}": context_text,
            "{{previous_topics}}": ", ".join(dict.fromkeys(covered_topics)) or "None",
            "{{previous_questions}}": asked,
            "{{current_score}}": f"{running_score:.1f}",
            "{{question_type}}": q_type,
            "{{question_angle}}": self.rng.choice(QUESTION_ANGLES),
            "{{topic}}": topic,
        }
        prompt = self.question_prompt_template
        for placeholder, value in replacements.items():
            prompt = prompt.replace(placeholder, value)
        return prompt

    def _fallback_question(self, subject_name: str, previous_questions: List[str]) -> str:
        options = [q.format(subject=subject_name) for q in FALLBACK_QUESTIONS]
        fresh = [q for q in options if not is_repeat(q, previous_questions)]
        return self.rng.choice(fresh or options)

    async def generate_question(
        self,
        subject_id: str,
        subject_name: str,
        turn_number: int,
        covered_topics: List[str],
        current_running_score: float = 7.0,
        previous_question_types: Optional[List[str]] = None,
        preferred_topic: Optional[str] = None,
        followup_context: Optional[Dict[str, Any]] = None,
        previous_questions: Optional[List[str]] = None,
        used_sources: Optional[List[Dict[str, Any]]] = None,
    ) -> GeneratedQuestion:
        """Formulate the next exam question grounded in RAG material.

        previous_questions: texts already asked this session (kept out of the new question).
        used_sources: source references of earlier turns; their material is not reused while
        unused material remains.
        """
        previous_questions = previous_questions or []

        # Handle targeted follow-up probe if flagged
        if followup_context and turn_number > 1:
            probe_text = await self.generate_probe(
                subject_name=subject_name,
                original_question=followup_context.get("question", ""),
                student_answer=followup_context.get("answer", ""),
                gap_description=followup_context.get("type", "Deepen conceptual understanding"),
                previous_questions=previous_questions,
            )
            return GeneratedQuestion(
                turn_number=turn_number,
                topic=preferred_topic or followup_context.get("topic") or "Follow-up Probe",
                question_type="probe",
                question_text=probe_text,
                expected_key_points=["Authentic spontaneous reasoning", "Clear conceptual analogy"],
                source_references=followup_context.get("source_references") or [],
                prompt_version=f"{self.prompt_version}.0",
            )

        q_type = self.determine_next_question_type(turn_number, current_running_score, previous_question_types or [])

        if q_type == "warmup":
            return GeneratedQuestion(
                turn_number=1,
                topic="Introduction & Baseline",
                question_type="warmup",
                question_text=self.warmup_question(subject_name),
                expected_key_points=["Candidate self-introduction", "Comfortable conversational response"],
                source_references=[],
                prompt_version=f"{self.prompt_version}.0",
            )

        used: Set[Tuple[str, int]] = {k for k in (_source_key(r) for r in used_sources or []) if k}
        topic_hint = preferred_topic or "Choose a specific topic from the course context"

        q_text = ""
        topic = preferred_topic or "Core Subject Concept"
        key_points: List[str] = []
        retrieved = RetrievedContext(subject_id=subject_id, query="")
        # A second attempt, on different material, when the model repeats an earlier question.
        for attempt in range(2):
            retrieved = await self._gather_context(subject_id, preferred_topic, used)
            context_text = retrieved.combined_context or (
                f"No study material has been uploaded for {subject_name}. Ask about a core idea that a "
                f"standard undergraduate {subject_name} course covers."
            )
            prompt = self._fill_question_prompt(
                subject_name,
                context_text,
                covered_topics,
                previous_questions,
                current_running_score,
                q_type,
                topic_hint,
            )
            try:
                result_json = await self.llm.generate_json(prompt)
            except Exception as e:
                logger.error(f"LLM question generation failed: {e}. Using a fallback question.")
                q_text = ""
                break
            candidate = str(result_json.get("question_text") or "").strip()
            if candidate and not is_repeat(candidate, previous_questions):
                q_text = candidate
                topic = str(result_json.get("topic") or "").strip() or topic
                raw_points = result_json.get("expected_key_points") or []
                key_points = [str(p) for p in raw_points if str(p).strip()] if isinstance(raw_points, list) else []
                break
            logger.info(f"Examiner produced a repeat or empty question (attempt {attempt + 1}); retrying.")
            used |= {(s.document_id, s.chunk_index) for s in retrieved.sources}

        if not q_text:
            q_text = self._fallback_question(subject_name, previous_questions)
            topic = preferred_topic or "General Understanding"
            key_points = list(FALLBACK_KEY_POINTS)
            retrieved = RetrievedContext(subject_id=subject_id, query="")

        return GeneratedQuestion(
            turn_number=turn_number,
            topic=topic[:255],
            question_type=q_type,
            question_text=q_text,
            expected_key_points=key_points,
            source_references=[s.model_dump() for s in retrieved.sources],
            prompt_version=f"{self.prompt_version}.0",
        )

    async def generate_probe(
        self,
        subject_name: str,
        original_question: str,
        student_answer: str,
        gap_description: str,
        previous_questions: Optional[List[str]] = None,
    ) -> str:
        """Formulate a probing follow-up question testing real understanding vs rote memorization."""
        previous_questions = previous_questions or []
        replacements = {
            "{{subject_name}}": subject_name,
            "{{original_question}}": original_question,
            "{{student_answer}}": student_answer,
            "{{gap_description}}": gap_description,
            "{{probe_angle}}": self.rng.choice(PROBE_ANGLES),
        }
        prompt = self.probe_prompt_template
        for placeholder, value in replacements.items():
            prompt = prompt.replace(placeholder, value)

        fresh_fallbacks = [q for q in PROBE_FALLBACKS if not is_repeat(q, previous_questions)] or PROBE_FALLBACKS
        try:
            res = await self.llm.generate_json(prompt)
            text = str(res.get("question_text") or "").strip()
            if text and not is_repeat(text, previous_questions):
                return text
        except Exception as e:
            logger.warning(f"Probe generation fallback: {e}")
        return self.rng.choice(fresh_fallbacks)


_examiner_instance: Optional[ExaminerService] = None


def get_examiner_service() -> ExaminerService:
    global _examiner_instance
    if _examiner_instance is None:
        _examiner_instance = ExaminerService()
    return _examiner_instance
