"""Proctoring event schemas."""

from datetime import datetime, timezone
from typing import Annotated, Any, Dict, List, Optional, Union

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator

from app.services.proctoring import DISCLAIMER, ProctorKind

SIX_HOURS_MS = 6 * 3600 * 1000
# A 320x240 JPEG is ~10-25 KB; allow headroom but keep a hard cap on what a client can upload.
MAX_SNAPSHOT_BYTES = 200 * 1024
MAX_SNAPSHOT_B64 = (MAX_SNAPSHOT_BYTES * 4) // 3 + 4

DetailValue = Union[str, int, float, bool]


# SQLite returns times without a timezone (they are UTC). Say so, or browsers read them as local time.
UtcDatetime = Annotated[datetime, AfterValidator(lambda d: d if d.tzinfo else d.replace(tzinfo=timezone.utc))]


class ProctorEventIn(BaseModel):
    kind: ProctorKind
    offset_ms: int = Field(..., ge=0, le=SIX_HOURS_MS, description="Milliseconds since proctoring started")
    duration_ms: Optional[int] = Field(None, ge=0, le=SIX_HOURS_MS)
    detail: Optional[Dict[str, DetailValue]] = None
    snapshot_b64: Optional[str] = Field(None, max_length=MAX_SNAPSHOT_B64, description="JPEG, base64, no data: prefix")

    @field_validator("detail")
    @classmethod
    def small_detail(cls, v: Optional[Dict[str, DetailValue]]) -> Optional[Dict[str, DetailValue]]:
        if v is None:
            return v
        if len(v) > 8 or any(len(k) > 32 for k in v):
            raise ValueError("detail may have at most 8 short keys")
        if any(isinstance(x, str) and len(x) > 64 for x in v.values()):
            raise ValueError("detail values must be short")
        return v


class ProctorHeartbeat(BaseModel):
    """Sent over the viva WebSocket every ~15 s: is proctoring actually running right now?"""

    # Random per page load; a new run means the page was reloaded and its clock restarted.
    run: str = Field(..., min_length=1, max_length=40)
    offset_ms: int = Field(..., ge=0, le=SIX_HOURS_MS, description="Proctoring clock when sent")
    camera: bool
    detector: bool
    visible: bool
    fullscreen: bool = False
    # Frames analysed since the previous heartbeat, and how many showed exactly one face
    frames: int = Field(0, ge=0, le=100_000)
    face_frames: int = Field(0, ge=0, le=100_000)


class ProctorPhoto(BaseModel):
    """The browser's answer to a photo_request."""

    image_b64: str = Field(..., min_length=1, max_length=MAX_SNAPSHOT_B64, description="JPEG, base64, no data: prefix")


class ProctorEventBatch(BaseModel):
    events: List[ProctorEventIn] = Field(..., min_length=1, max_length=25)


class ProctorBatchResult(BaseModel):
    accepted: int


class ProctorEventOut(BaseModel):
    id: str
    kind: str
    severity: str
    offset_ms: int
    duration_ms: Optional[int] = None
    detail: Optional[Dict[str, DetailValue]] = None
    has_snapshot: bool = False
    # Server-estimated time and the question open at that moment (None for older events)
    occurred_at: Optional[UtcDatetime] = None
    turn_number: Optional[int] = None
    created_at: UtcDatetime

    model_config = ConfigDict(from_attributes=True)


class ProctoringReport(BaseModel):
    session_id: str
    mode: Optional[str] = None  # off | advisory | required; None for older vivas
    started_at: Optional[UtcDatetime] = None
    # When the first question was asked: event times in the timeline count from here
    window_started_at: Optional[UtcDatetime] = None
    concern: Optional[str] = None
    coverage: Optional[float] = None
    coverage_level: Optional[str] = None
    # Share of analysed camera frames that showed exactly one face (None until enough frames)
    face_visible: Optional[float] = None
    # Voice and photo checks: {"status", "voice", "photos"}; None when the subject has them off
    identity_checks: Optional[Dict[str, Any]] = None
    reasons: List[str] = []
    events: List[ProctorEventOut] = []
    is_advisory: bool = True
    disclaimer: str = DISCLAIMER
