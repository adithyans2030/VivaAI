"""AI Examiner service for question formulation and adaptive topic progression.

Each question is asked at one level of Bloom's taxonomy (see app.services.bloom): the level climbs
after a strong answer and drops after a weak one, and the subject's school decides how a question
at that level is put (an IRAC fact pattern in Law, a vignette in Psychology, and so on).

Questions are kept unpredictable on purpose, so students cannot memorise a fixed list:
- each question starts from a randomly chosen, not yet used part of the subject's material;
- the question type is drawn at random from those that suit the Bloom's level;
- each prompt carries a randomly chosen framing that suits the level (scenario, trade-off, ...);
- the examiner model runs at a high temperature (EXAMINER_TEMPERATURE);
- the questions already asked go into the prompt, and a near-repeat is regenerated.

Students who sit the same subject are kept apart too (the class history, see ClassHistory):
- a question close to one another student in the subject was recently asked is regenerated on
  different material, and is used only when no fresh question can be had;
- the material each question starts from is, among the candidates, the one the class has been
  asked about least.
Randomness comes from the operating system (SystemRandom) unless a seeded rng is injected.
"""

import random
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from pydantic import BaseModel

from app.core.logging import logger
from app.services.bloom import (
    ANGLES_BY_LEVEL,
    BLOOM_LEVELS,
    DROP_BELOW,
    MAX_LEVEL,
    MIN_LEVEL,
    clamp_level,
    get_discipline,
    level_label,
    next_level,
)
from app.services.llm import get_role_llm_provider
from app.services.rag import RetrievedContext, SourceReference, get_rag_store
from app.services.syllabus import CourseOutcome, SyllabusUnit, choose_outcome, choose_unit

PROMPTS_DIR = Path(__file__).parent.parent / "prompts"
DEFAULT_PROMPT_VERSION = "v3"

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
# Attempts at a fresh question (each on different material) before settling for something else.
QUESTION_ATTEMPTS = 3
# Random material drawn as candidate starting points; the one the class has used least is taken.
SEED_CANDIDATES = 20
# Best matches for a syllabus unit that a question may start from: at most this many, and only
# those scoring at least this share of the best match, so off-unit material is never picked.
UNIT_SEED_POOL = 5
UNIT_SEED_MIN_SHARE = 0.7
_STOPWORDS = {
    "what", "which", "when", "where", "why", "how", "does", "the", "and", "that", "this", "with",
    "your", "you", "from", "into", "about", "would", "could", "explain", "describe", "please", "tell",
}  # fmt: skip


class GeneratedQuestion(BaseModel):
    turn_number: int
    topic: str
    question_type: str
    question_text: str
    # Bloom's level 1-6; None for the warm-up and for a fallback question asked when the model failed.
    bloom_level: Optional[int] = None
    # Syllabus unit drawn from and course outcome assessed; None without a syllabus or on fallback.
    unit_number: Optional[int] = None
    course_outcome: Optional[str] = None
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


SourceKey = Tuple[str, int]


@dataclass
class ClassHistory:
    """What other students in the same subject were recently asked.

    questions: their question texts, to keep a new question from (nearly) repeating one of them.
    seed_counts: how many of their questions started from each piece of material, keyed by
    (document_id, chunk_index); material the class has seen least is preferred.
    """

    questions: List[str] = field(default_factory=list)
    seed_counts: Counter = field(default_factory=Counter)

    @classmethod
    def from_turns(cls, turns: Sequence[Tuple[str, str, Optional[List[Dict[str, Any]]]]]) -> "ClassHistory":
        """Build from (question_text, question_type, source_references) of other students' turns."""
        history = cls()
        for text, q_type, refs in turns:
            if q_type in ("warmup", "probe"):
                # A warm-up is not about the material, and a probe reuses its parent's material.
                continue
            if text:
                history.questions.append(text)
            # The first reference is the material the question started from.
            key = _source_key(refs[0]) if refs else None
            if key:
                history.seed_counts[key] += 1
        return history


def _least_used(candidates: Sequence[SourceReference], counts: Counter, rng: random.Random) -> SourceReference:
    """The candidate the class has started fewest questions from; ties broken at random."""
    fewest = min(counts[(c.document_id, c.chunk_index)] for c in candidates)
    return rng.choice([c for c in candidates if counts[(c.document_id, c.chunk_index)] == fewest])


def _syllabus_block(unit: Optional[SyllabusUnit], outcome: Optional[CourseOutcome]) -> str:
    """The prompt lines naming the syllabus unit and course outcome, or nothing without a syllabus."""
    lines = []
    if unit:
        lines.append(f"SYLLABUS UNIT FOR THIS QUESTION: {unit.label}")
        if unit.topics:
            lines.append(f"UNIT TOPICS: {unit.topics}")
    if outcome:
        lines.append(f"COURSE OUTCOME THIS QUESTION ASSESSES: {outcome.code}: {outcome.description}")
    if not lines:
        return ""
    instructions = []
    if unit:
        instructions.append("Ask about this unit.")
    if outcome:
        instructions.append("Make the question assess this course outcome, at the Bloom's level given below.")
    lines.append(" ".join(instructions))
    return "\n".join(lines) + "\n\n"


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
        bloom_level: int,
        previous_types: List[str],
    ) -> str:
        """Pick a question type at random from those that suit the Bloom's level.

        Where the level allows more than one type, the previous type is not repeated, and a type
        already used twice in the last three questions is avoided.
        """
        if turn_number == 1:
            return "warmup"

        weights = dict(BLOOM_LEVELS[clamp_level(bloom_level)].question_types)
        recent = [t for t in previous_types if t not in ("warmup", "probe")][-3:]
        allowed = {
            t: w for t, w in weights.items() if (not recent or t != recent[-1]) and recent.count(t) < 2
        } or weights
        types = list(allowed)
        return self.rng.choices(types, weights=[allowed[t] for t in types], k=1)[0]

    @staticmethod
    def probe_level(
        followup_context: Dict[str, Any],
        fallback_level: int,
        bloom_range: Tuple[int, int] = (MIN_LEVEL, MAX_LEVEL),
    ) -> int:
        """The Bloom's level of a follow-up probe.

        One level above the question it follows, to test whether the answer was understood or
        recited; the same level when that answer was weak, so a struggling student is not pushed up.
        Always within the subject's level range.
        """
        parent = followup_context.get("bloom_level")
        if parent is None:
            return clamp_level(fallback_level, *bloom_range)
        score = followup_context.get("score")
        if score is not None and score < DROP_BELOW:
            return clamp_level(parent, *bloom_range)
        return clamp_level(parent + 1, *bloom_range)

    def warmup_question(self, subject_name: str) -> str:
        return self.rng.choice(WARMUP_QUESTIONS).format(subject=subject_name)

    async def _gather_context(
        self,
        subject_id: str,
        preferred_topic: Optional[str],
        used_sources: Set[Tuple[str, int]],
        unit_query: Optional[str] = None,
        class_seed_counts: Optional[Counter] = None,
    ) -> RetrievedContext:
        """Material for the next question: a seed chunk plus chunks closely related to it.

        With a syllabus unit, the seed is one of the unit's best matches (its title and topics) not
        used yet this session; without one, an unused chunk from anywhere in the material. Among
        those candidates, the seed is the one other students in the subject were asked about least,
        with ties broken at random, so students do not all start from the same passage.
        """
        rag_store = get_rag_store()
        if preferred_topic:
            return await rag_store.retrieve(subject_id, query=preferred_topic, top_k=3)

        counts = class_seed_counts if class_seed_counts is not None else Counter()
        if unit_query:
            matches = (await rag_store.retrieve(subject_id, query=unit_query, top_k=UNIT_SEED_POOL)).sources
            best = max((m.score for m in matches), default=0.0)
            strong = [m for m in matches if m.score >= best * UNIT_SEED_MIN_SHARE] if best > 0 else matches

            def fresh(found: List[SourceReference]) -> List[SourceReference]:
                return [m for m in found if (m.document_id, m.chunk_index) not in used_sources]

            # Strong unused matches; once this student has had those, weaker unused ones; then repeats.
            candidates = fresh(strong) or fresh(matches) or strong
        else:
            candidates = await rag_store.sample_chunks(
                subject_id, count=SEED_CANDIDATES, exclude=used_sources, rng=self.rng
            )
            # The store falls back to used material once everything is used; prefer unused if any.
            candidates = [c for c in candidates if (c.document_id, c.chunk_index) not in used_sources] or candidates
        if not candidates:
            return RetrievedContext(subject_id=subject_id, query="")
        seed = _least_used(candidates, counts, self.rng)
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
        bloom_level: int,
        discipline: Optional[str] = None,
        program: str = "",
        unit: Optional[SyllabusUnit] = None,
        outcome: Optional[CourseOutcome] = None,
    ) -> str:
        asked = "\n".join(f"- {q}" for q in previous_questions[-12:]) or "None"
        level = BLOOM_LEVELS[clamp_level(bloom_level)]
        school = get_discipline(discipline)
        replacements = {
            "{{subject_name}}": subject_name,
            "{{retrieved_context}}": context_text,
            "{{previous_topics}}": ", ".join(dict.fromkeys(covered_topics)) or "None",
            "{{previous_questions}}": asked,
            "{{current_score}}": f"{running_score:.1f}",
            "{{question_type}}": q_type,
            "{{question_angle}}": self.rng.choice(ANGLES_BY_LEVEL[level.level]),
            "{{topic}}": topic,
            "{{discipline_label}}": school.label,
            "{{program_line}}": f" (programme: {program.strip()})" if program.strip() else "",
            "{{discipline_style}}": school.style,
            "{{discipline_avoid}}": school.avoid,
            "{{discipline_pattern}}": school.patterns.get(level.level, level.demand),
            "{{bloom_label}}": level_label(level.level),
            "{{bloom_verbs}}": level.verbs,
            "{{bloom_demand}}": level.demand,
            "{{max_words}}": str(level.max_words),
            "{{max_sentences}}": str(level.max_sentences),
            # Last: teacher-written text, so nothing in it can be taken for a placeholder.
            "{{syllabus_block}}": _syllabus_block(unit, outcome),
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
        bloom_history: Optional[Sequence[Tuple[Optional[int], Optional[float]]]] = None,
        discipline: Optional[str] = None,
        program: str = "",
        bloom_range: Tuple[int, int] = (MIN_LEVEL, MAX_LEVEL),
        units: Optional[Sequence[SyllabusUnit]] = None,
        outcomes: Optional[Sequence[CourseOutcome]] = None,
        syllabus_history: Optional[Sequence[Tuple[Optional[int], Optional[str]]]] = None,
        class_history: Optional[ClassHistory] = None,
    ) -> GeneratedQuestion:
        """Formulate the next exam question grounded in RAG material.

        previous_questions: texts already asked this session (kept out of the new question).
        used_sources: source references of earlier turns; their material is not reused while
        unused material remains.
        bloom_history: (Bloom's level, score) of each earlier turn, in order; sets the next level.
        discipline / program: the subject's school and programme, which set how questions are put.
        bloom_range: the lowest and highest Bloom's level the teacher allows for the subject.
        units / outcomes: the subject's syllabus, if the teacher has entered one.
        syllabus_history: (unit number, outcome code) of each earlier turn; spreads questions across
        the units and outcomes.
        class_history: what other students in the subject were recently asked; the new question
        avoids their questions and the material they started from.
        """
        previous_questions = previous_questions or []
        bloom_level = next_level(bloom_history or [], *bloom_range)

        # Handle targeted follow-up probe if flagged
        if followup_context and turn_number > 1:
            probe_level = self.probe_level(followup_context, bloom_level, bloom_range)
            probe_text = await self.generate_probe(
                subject_name=subject_name,
                original_question=followup_context.get("question", ""),
                student_answer=followup_context.get("answer", ""),
                gap_description=followup_context.get("type", "Deepen conceptual understanding"),
                previous_questions=previous_questions,
                bloom_level=probe_level,
                discipline=discipline,
            )
            return GeneratedQuestion(
                turn_number=turn_number,
                topic=preferred_topic or followup_context.get("topic") or "Follow-up Probe",
                question_type="probe",
                question_text=probe_text,
                bloom_level=probe_level,
                # A probe digs into the same material, so it stays on the same unit and outcome.
                unit_number=followup_context.get("unit_number"),
                course_outcome=followup_context.get("course_outcome"),
                expected_key_points=["Authentic spontaneous reasoning", "Clear conceptual analogy"],
                source_references=followup_context.get("source_references") or [],
                prompt_version=f"{self.prompt_version}.0",
            )

        q_type = self.determine_next_question_type(turn_number, bloom_level, previous_question_types or [])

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
        history = list(syllabus_history or [])
        unit = choose_unit(units or [], [u for u, _ in history], self.rng)
        outcome = choose_outcome(unit, outcomes or [], [c for _, c in history], bloom_level, self.rng)
        unit_query = f"{unit.title}. {unit.topics}".strip(". ") if unit else None
        topic_hint = preferred_topic or (
            f"Choose a specific topic from {unit.label}" if unit else "Choose a specific topic from the course context"
        )

        class_history = class_history or ClassHistory()
        q_text = ""
        topic = preferred_topic or "Core Subject Concept"
        key_points: List[str] = []
        retrieved = RetrievedContext(subject_id=subject_id, query="")
        # A question close to one another student was asked: kept in reserve, used only when no
        # fresh question comes. It still beats a generic fallback, which every student can get.
        reserve: Optional[Tuple[str, str, List[str], RetrievedContext]] = None
        # Further attempts, on different material, when the model repeats an earlier question.
        for attempt in range(QUESTION_ATTEMPTS):
            retrieved = await self._gather_context(
                subject_id, preferred_topic, used, unit_query, class_history.seed_counts
            )
            if unit:
                no_material = (
                    f"No study material matching this unit has been uploaded for {subject_name}. Ask about "
                    "the syllabus unit and topics named above, as a standard course at this level covers them."
                )
            else:
                no_material = (
                    f"No study material has been uploaded for {subject_name}. Ask about a core idea that a "
                    f"standard undergraduate {subject_name} course covers."
                )
            context_text = retrieved.combined_context or no_material
            prompt = self._fill_question_prompt(
                subject_name,
                context_text,
                covered_topics,
                previous_questions,
                current_running_score,
                q_type,
                topic_hint,
                bloom_level,
                discipline,
                program,
                unit,
                outcome,
            )
            try:
                result_json = await self.llm.generate_json(prompt)
            except Exception as e:
                logger.error(f"LLM question generation failed: {e}. Using a fallback question.")
                q_text = ""
                break
            candidate = str(result_json.get("question_text") or "").strip()
            if candidate and not is_repeat(candidate, previous_questions):
                cand_topic = str(result_json.get("topic") or "").strip() or topic
                raw_points = result_json.get("expected_key_points") or []
                cand_points = [str(p) for p in raw_points if str(p).strip()] if isinstance(raw_points, list) else []
                if not is_repeat(candidate, class_history.questions):
                    q_text, topic, key_points = candidate, cand_topic, cand_points
                    break
                logger.info(f"Examiner question is close to one another student was asked (attempt {attempt + 1}).")
                if reserve is None:
                    reserve = (candidate, cand_topic, cand_points, retrieved)
            else:
                logger.info(f"Examiner produced a repeat or empty question (attempt {attempt + 1}); retrying.")
            used |= {(s.document_id, s.chunk_index) for s in retrieved.sources}

        if not q_text and reserve is not None:
            q_text, topic, key_points, retrieved = reserve

        level_asked: Optional[int] = bloom_level
        if not q_text:
            q_text = self._fallback_question(subject_name, previous_questions)
            topic = preferred_topic or "General Understanding"
            key_points = list(FALLBACK_KEY_POINTS)
            retrieved = RetrievedContext(subject_id=subject_id, query="")
            # A generic stand-in question is not at the planned level: record none, and the ladder
            # carries on from the last question that had one. Nor does it assess the planned unit.
            level_asked = None
            unit, outcome = None, None

        return GeneratedQuestion(
            turn_number=turn_number,
            topic=topic[:255],
            question_type=q_type,
            question_text=q_text,
            bloom_level=level_asked,
            unit_number=unit.number if unit else None,
            course_outcome=outcome.code if outcome else None,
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
        bloom_level: int = 2,
        discipline: Optional[str] = None,
    ) -> str:
        """Formulate a probing follow-up question testing real understanding vs rote memorization."""
        previous_questions = previous_questions or []
        level = BLOOM_LEVELS[clamp_level(bloom_level)]
        school = get_discipline(discipline)
        replacements = {
            "{{subject_name}}": subject_name,
            "{{original_question}}": original_question,
            "{{student_answer}}": student_answer,
            "{{gap_description}}": gap_description,
            "{{probe_angle}}": self.rng.choice(PROBE_ANGLES),
            "{{discipline_label}}": school.label,
            "{{discipline_style}}": school.style,
            "{{bloom_label}}": level_label(level.level),
            "{{bloom_verbs}}": level.verbs,
            "{{bloom_demand}}": level.demand,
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
