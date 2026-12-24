"""What students may see of their own vivas.

Scores, rubric and feedback are theirs to see once a teacher has approved (released) the results; until
then they are withheld. The advisory authenticity analysis, the proctoring summary and teacher notes are
for teachers only: they are signals to support a teacher's judgement, not results to show a student.
"""

from typing import Any, Dict, Optional, TypeVar

from app.models.session import AuthenticityLikelihood
from app.schemas.session import SessionListItem

S = TypeVar("S", bound=SessionListItem)


# What a student sees of one answer before the results are released.
WITHHELD_TURN_FIELDS: Dict[str, Any] = {"score_0_10": None, "rubric_breakdown": None, "feedback": None}


def withheld_turn_fields(released: bool) -> Dict[str, Any]:
    """Turn fields to blank for a student: the grade and feedback until the results are released."""
    return {} if released else dict(WITHHELD_TURN_FIELDS)


def withheld_total(total: Optional[float], released: bool) -> Optional[float]:
    return total if released else None


def for_student(session: S) -> S:
    """Copy of a session response with teacher-only fields removed (works for list items and details).

    Before the teacher releases the results, the score, rubric and feedback are removed as well.
    """
    released = session.grades_released_at is not None
    update: Dict[str, Any] = {
        "total_score": withheld_total(session.total_score, released),
        "overall_authenticity_likelihood": AuthenticityLikelihood.UNKNOWN,
        "overall_authenticity_confidence": None,
        "overall_authenticity_reasons": None,
        "teacher_notes": None,
        "proctoring_concern": None,
        "proctoring_reasons": None,
        "proctoring_coverage": None,
        "identity_checks": None,
        # Without the mode the computed coverage level is empty too.
        "proctoring_mode": None,
        "lti_grade_error": None,
    }
    if hasattr(session, "turns"):
        update["turns"] = [
            t.model_copy(
                update={
                    "authenticity_likelihood": AuthenticityLikelihood.UNKNOWN,
                    "authenticity_confidence": None,
                    "authenticity_reasons": None,
                    "word_timestamps": None,
                    **withheld_turn_fields(released),
                }
            )
            for t in session.turns
        ]
        update["final_report"] = None
    return session.model_copy(update=update)


def completion_summary_for_student(report: Dict[str, Any]) -> Dict[str, Any]:
    """The end-of-viva summary sent over the WebSocket, without the authenticity analysis."""
    return {
        **{k: v for k, v in report.items() if k != "authenticity"},
        "turn_summaries": [
            {k: v for k, v in t.items() if k != "authenticity_likelihood"} for t in report.get("turn_summaries", [])
        ],
    }
