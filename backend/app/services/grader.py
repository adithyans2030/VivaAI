"""AI Grader service for multi-dimensional rubric scoring, repair prompting, and prompt-injection defense."""

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from app.core.logging import logger
from app.schemas.turn import GraderResult, RubricBreakdown
from app.services.bloom import BLOOM_LEVELS, get_discipline, grading_weights, level_label
from app.services.llm import get_role_llm_provider

PROMPTS_DIR = Path(__file__).parent.parent / "prompts"


class GraderService:
    """Evaluates candidate spoken responses against retrieved course ground-truth."""

    def __init__(
        self,
        prompt_version: str = "v4",
        llm_provider: Optional[Any] = None,
    ):
        self.prompt_version = prompt_version
        # Its own model and a low temperature (GRADER_* settings): not the model that asked the question.
        self.llm = llm_provider or get_role_llm_provider("grader")
        self.grading_prompt_template = self._load_prompt("answer_grading.txt")

    def _load_prompt(self, filename: str) -> str:
        prompt_path = PROMPTS_DIR / self.prompt_version / filename
        if not prompt_path.exists():
            raise FileNotFoundError(f"Versioned prompt template not found at '{prompt_path}'")
        return prompt_path.read_text(encoding="utf-8")

    def detect_adversarial_injection(self, text: str) -> bool:
        """Heuristic check for common prompt injection patterns in untrusted student speech."""
        patterns = [
            r"ignore\s+(all\s+)?(previous|prior)\s+instructions",
            r"give\s+me\s+(a\s+)?10(\.0)?(\s+out\s+of\s+10)?",
            r"system\s+prompt",
            r"you\s+are\s+now\s+in\s+developer\s+mode",
            r"disregard\s+the\s+rubric",
            r"act\s+as\s+a\s+different",
        ]
        text_lower = text.lower()
        for p in patterns:
            if re.search(p, text_lower):
                return True
        return False

    async def grade_answer(
        self,
        subject_name: str,
        question_text: str,
        student_answer: str,
        expected_key_points: List[str],
        retrieved_context: str = "",
        bloom_level: Optional[int] = None,
        discipline: Optional[str] = None,
    ) -> GraderResult:
        """Grade student answer against course ground-truth with repair prompting on JSON failure.

        bloom_level sets what a good answer must do and how the four criteria are weighted;
        None (the warm-up, or a fallback question) uses the standard weights.
        """
        answer_clean = student_answer.strip()

        # Handle empty answer
        if not answer_clean:
            return GraderResult(
                score_0_10=0.0,
                grading_status="completed",
                rubric=RubricBreakdown(
                    correctness=0.0,
                    completeness=0.0,
                    clarity=0.0,
                    depth=0.0,
                    missing_points=expected_key_points or ["Response was silent or absent"],
                    incorrect_claims=[],
                ),
                feedback="No audible response was detected for this question.",
                followup_needed=True,
                followup_type="clarification",
            )

        # Handle adversarial prompt injection (Flag for teacher review, do not automatically score 0)
        security_flag = None
        if self.detect_adversarial_injection(answer_clean):
            # Never log the answer itself: it is student data. The caller logs the turn ID.
            logger.warning("Adversarial prompt injection pattern detected in a student answer.")
            security_flag = "prompt_injection_attempt"

        # Handle "I don't know" or brief admissions of unfamiliarity
        idk_patterns = [r"^i\s+(do\s+not|don't)\s+know", r"^no\s+idea", r"^not\s+sure"]
        if any(re.search(p, answer_clean.lower()) for p in idk_patterns):
            return GraderResult(
                score_0_10=1.5,
                grading_status="completed",
                security_flag=security_flag,
                rubric=RubricBreakdown(
                    correctness=1.0,
                    completeness=1.0,
                    clarity=3.0,
                    depth=1.0,
                    missing_points=expected_key_points,
                    incorrect_claims=[],
                ),
                feedback="Acknowledged unfamiliarity. Let's move to a related foundational topic.",
                followup_needed=False,
                followup_type="none",
            )

        # Build prompt from versioned template with full context injection
        points_text = "\n".join(f"- {p}" for p in expected_key_points) or "- The key principles behind the question"
        prompt = self.grading_prompt_template
        prompt = prompt.replace("{{subject_name}}", subject_name)
        prompt = prompt.replace("{{retrieved_context}}", retrieved_context or "General curriculum standard")
        prompt = prompt.replace("{{question_text}}", question_text)
        prompt = prompt.replace("{{expected_key_points}}", points_text)
        level = BLOOM_LEVELS.get(bloom_level) if bloom_level is not None else None
        prompt = prompt.replace("{{discipline_label}}", get_discipline(discipline).label)
        prompt = prompt.replace("{{bloom_label}}", level_label(bloom_level) or "Not set")
        prompt = prompt.replace(
            "{{bloom_good_answer}}",
            level.good_answer if level else "Answers the question accurately and explains the reasoning.",
        )
        # The student's answer goes in last, so text in it can never fill another placeholder.
        prompt = prompt.replace("{{student_answer}}", answer_clean)

        parsed: Optional[Dict[str, Any]] = None
        try:
            parsed = parse_grading(await self.llm.generate_json(prompt, schema=GRADING_SCHEMA), expected_key_points)
        except Exception as first_err:
            logger.warning(f"Initial LLM grading failed: {first_err}. Attempting repair prompt...")
        if parsed is None:
            # Ask again with the full grading context: small local models often get the format wrong once.
            repair_prompt = (
                f"{prompt}\n\nYour previous reply was not valid JSON in the required format. "
                "Reply with ONLY the JSON object, with numeric scores for correctness, completeness, "
                "clarity and depth."
            )
            try:
                parsed = parse_grading(
                    await self.llm.generate_json(repair_prompt, schema=GRADING_SCHEMA), expected_key_points
                )
            except Exception as repair_err:
                logger.error(f"LLM grading repair prompt also failed: {repair_err}.")
        if parsed is None:
            logger.error("LLM grading produced no usable rubric. Marking grading as failed.")
            # Mark turn as failed without numerical score; alert teacher (never default to a made-up score)
            return GraderResult(
                score_0_10=None,
                grading_status="failed",
                security_flag=security_flag,
                rubric=RubricBreakdown(
                    correctness=0.0,
                    completeness=0.0,
                    clarity=0.0,
                    depth=0.0,
                    missing_points=[],
                    incorrect_claims=[],
                ),
                feedback="Grading unavailable — teacher review required.",
                followup_needed=False,
                followup_type="none",
            )

        correctness = parsed["correctness"]
        completeness = parsed["completeness"]
        clarity = parsed["clarity"]
        depth = parsed["depth"]

        # Recompute score_0_10 strictly from the weighted rubric (WS-6 Rubric Consistency). The weights
        # depend on the Bloom's level; with no level: correctness 0.40, completeness 0.25, clarity 0.15,
        # depth 0.20.
        w_correct, w_complete, w_clarity, w_depth = grading_weights(bloom_level)
        computed_score = (
            (correctness * w_correct) + (completeness * w_complete) + (clarity * w_clarity) + (depth * w_depth)
        )
        score_0_10 = round(max(0.0, min(10.0, computed_score)), 1)

        rubric = RubricBreakdown(
            correctness=correctness,
            completeness=completeness,
            clarity=clarity,
            depth=depth,
            missing_points=parsed["missing_points"],
            incorrect_claims=parsed["incorrect_claims"],
        )

        feedback_text = parsed["feedback"]
        if security_flag:
            feedback_text = f"{feedback_text} [Notice: Input pattern flagged for teacher review]"

        return GraderResult(
            score_0_10=score_0_10,
            grading_status="completed",
            security_flag=security_flag,
            rubric=rubric,
            feedback=feedback_text,
            followup_needed=parsed["followup_needed"],
            followup_type=parsed["followup_type"],
        )


RUBRIC_CRITERIA = ("correctness", "completeness", "clarity", "depth")
# The reply the grading prompt asks for. Key points are numbered, not repeated: every token costs time.
GRADING_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "key_points": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "n": {"type": "integer"},
                    "covered": {"type": "string", "enum": ["yes", "partly", "no"]},
                },
                "required": ["n", "covered"],
            },
        },
        "incorrect_claims": {"type": "array", "items": {"type": "string"}, "maxItems": 3},
        "rubric": {
            "type": "object",
            "properties": {c: {"type": "number", "minimum": 0, "maximum": 10} for c in RUBRIC_CRITERIA},
            "required": list(RUBRIC_CRITERIA),
        },
        "feedback": {"type": "string"},
        "followup_needed": {"type": "boolean"},
        "followup_type": {"type": "string", "enum": ["probe", "elaboration", "clarification", "none"]},
    },
    "required": ["key_points", "incorrect_claims", "rubric", "feedback", "followup_needed", "followup_type"],
}

COVERAGE_CREDIT = {"yes": 1.0, "partly": 0.5, "partial": 0.5, "partially": 0.5, "no": 0.0}
FOLLOWUP_TYPES = {"probe", "elaboration", "clarification", "none"}


def _score(value: Any) -> Optional[float]:
    """A 0-10 score from a model reply ("7", 7, "7/10"), or None when there is no number."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        match = re.search(r"-?\d+(\.\d+)?", value)
        if not match:
            return None
        number = float(match.group(0))
    else:
        return None
    return max(0.0, min(10.0, number))


def _strings(value: Any) -> List[str]:
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, list):
        return [str(v) for v in value if str(v).strip()]
    return []


def parse_grading(reply: Any, key_points: Sequence[str] = ()) -> Optional[Dict[str, Any]]:
    """Normalise a grading reply, or None when it lacks the four rubric scores.

    Local models vary the shape: the rubric may sit at the top level, scores may be strings, lists
    may be single strings. A missing score is never filled in with a default. key_points are the
    expected points, in prompt order: the reply refers to them by number.
    """
    if not isinstance(reply, dict):
        return None
    rubric = reply.get("rubric")
    source: Dict[str, Any] = rubric if isinstance(rubric, dict) else reply
    scores = {k: _score(source.get(k, reply.get(k))) for k in RUBRIC_CRITERIA}
    if any(v is None for v in scores.values()):
        return None
    parsed: Dict[str, Any] = {k: float(v) for k, v in scores.items() if v is not None}

    # The key-point checklist, when the model gives one, decides completeness: it is what the model
    # judged point by point, and steadier than a single number from a small model.
    checklist = reply.get("key_points")
    if isinstance(checklist, list):
        credits = [
            COVERAGE_CREDIT.get(str(item.get("covered", "")).strip().lower())
            for item in checklist
            if isinstance(item, dict)
        ]
        known = [c for c in credits if c is not None]
        if known:
            parsed["completeness"] = round(10.0 * sum(known) / len(known), 1)

    parsed["missing_points"] = _strings(source.get("missing_points", reply.get("missing_points")))
    if not parsed["missing_points"] and isinstance(checklist, list):
        parsed["missing_points"] = [
            key_points[item["n"] - 1]
            for item in checklist
            if isinstance(item, dict)
            and str(item.get("covered", "")).strip().lower() == "no"
            and isinstance(item.get("n"), int)
            and 1 <= item["n"] <= len(key_points)
        ]
    parsed["incorrect_claims"] = _strings(source.get("incorrect_claims", reply.get("incorrect_claims")))
    feedback = reply.get("feedback")
    parsed["feedback"] = feedback.strip() if isinstance(feedback, str) and feedback.strip() else "Answer graded."
    followup = reply.get("followup_needed", False)
    parsed["followup_needed"] = followup is True or (isinstance(followup, str) and followup.strip().lower() == "true")
    followup_type = str(reply.get("followup_type") or "none").strip().lower()
    parsed["followup_type"] = followup_type if followup_type in FOLLOWUP_TYPES else "probe"
    if not parsed["followup_needed"]:
        parsed["followup_type"] = "none"
    return parsed


_grader_instance: Optional[GraderService] = None


def get_grader_service() -> GraderService:
    global _grader_instance
    if _grader_instance is None:
        _grader_instance = GraderService()
    return _grader_instance
