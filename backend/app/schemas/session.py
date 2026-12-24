"""VivaSession Schemas."""

from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, computed_field

from app.models.session import AuthenticityLikelihood, SessionStatus
from app.schemas.turn import TurnResponse


class SessionCreate(BaseModel):
    subject_id: str
    # Set when the viva is started from a Moodle activity, so its score can go to Moodle's gradebook.
    lti_launch_id: Optional[str] = None


class ConsentUpdate(BaseModel):
    recording_consent: bool = Field(..., description="Student consent to record audio for viva")
    # Asked for separately from recording: comparing voices and faces is processing biometric data.
    identity_checks_consent: bool = Field(False, description="Student agrees to the voice and photo checks")


class SessionResponse(BaseModel):
    id: str
    student_id: str
    subject_id: str
    status: SessionStatus
    recording_consent: bool
    total_score: Optional[float] = None
    overall_authenticity_likelihood: AuthenticityLikelihood
    overall_authenticity_confidence: Optional[float] = None
    overall_authenticity_reasons: Optional[List[str]] = None
    teacher_notes: Optional[str] = None
    # Advisory proctoring summary (teacher-only); None when proctoring never ran for this viva
    proctoring_started_at: Optional[datetime] = None
    proctoring_concern: Optional[str] = None
    proctoring_reasons: Optional[List[str]] = None
    # Mode the viva was taken under (off | advisory | required); None for vivas from before modes existed
    proctoring_mode: Optional[str] = None
    # Share of the viva during which proctoring was confirmed running (teacher-only)
    proctoring_coverage: Optional[float] = None
    # Voice and photo checks (teacher-only): status and similarity figures; None when the subject has them off
    identity_checks: Optional[Dict[str, Any]] = None
    # Moodle gradebook sync (None when the viva was not started from Moodle)
    lti_resource_link_id: Optional[str] = None
    lti_grade_synced_at: Optional[datetime] = None
    lti_grade_error: Optional[str] = None
    # Teacher approval: until results are released the student sees no score, feedback or rubric.
    grades_released_at: Optional[datetime] = None
    # not_finished | grading | awaiting_approval | released
    results_status: str = "not_finished"
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def proctoring_coverage_level(self) -> Optional[str]:
        """full | partial | none for proctored vivas, so every screen and export uses the same thresholds."""
        from app.services.proctoring_monitor import coverage_level

        return coverage_level(self.proctoring_mode, self.proctoring_started_at, self.proctoring_coverage)


class SessionListItem(SessionResponse):
    """Session row for dashboards: includes display names so lists need no extra lookups."""

    subject_name: Optional[str] = None
    subject_code: Optional[str] = None
    student_name: Optional[str] = None
    student_register_number: Optional[str] = None


class SessionDetailResponse(SessionListItem):
    turns: List[TurnResponse] = []
    final_report: Optional[Dict[str, Any]] = None

    model_config = ConfigDict(from_attributes=True)
