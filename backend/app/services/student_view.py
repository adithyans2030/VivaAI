"""What students may see of their own vivas.

Scores, rubric and feedback are theirs to see. The advisory authenticity analysis, the proctoring summary
and teacher notes are for teachers only: they are signals to support a teacher's judgement, not results to show a student.
"""

from typing import Any, Dict, TypeVar

from app.models.session import AuthenticityLikelihood
from app.schemas.session import SessionListItem

S = TypeVar("S", bound=SessionListItem)


def for_student(session: S) -> S:
    """Copy of a session response with teacher-only fields removed (works for list items and details)."""
    update: Dict[str, Any] = {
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
