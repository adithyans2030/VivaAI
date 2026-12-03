"""Proctoring event schemas."""

from datetime import datetime
from typing import Dict, List, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.services.proctoring import DISCLAIMER, ProctorKind

SIX_HOURS_MS = 6 * 3600 * 1000
# A 320x240 JPEG is ~10-25 KB; allow headroom but keep a hard cap on what a client can upload.
MAX_SNAPSHOT_BYTES = 200 * 1024
MAX_SNAPSHOT_B64 = (MAX_SNAPSHOT_BYTES * 4) // 3 + 4

DetailValue = Union[str, int, float, bool]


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
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ProctoringReport(BaseModel):
    session_id: str
    started_at: Optional[datetime] = None
    concern: Optional[str] = None
    reasons: List[str] = []
    events: List[ProctorEventOut] = []
    is_advisory: bool = True
    disclaimer: str = DISCLAIMER
