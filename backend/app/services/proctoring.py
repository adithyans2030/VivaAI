"""Advisory proctoring summary: turns browser events into a concern level and readable reasons.

The student's browser detects behaviour (face missing, another person, looking away, leaving the tab)
and reports events. Nothing here decides an outcome: the concern level only tells the teacher which
vivas are worth a closer look, and every reason points at events with timestamps they can check.
"""

from collections import defaultdict
from typing import Any, Dict, Iterable, List, Literal, Optional, Protocol, Tuple

ProctoringMode = Literal["off", "advisory", "required"]

# What a student's browser may report. Server-generated kinds are deliberately not in this list.
ProctorKind = Literal[
    "started",
    "camera_unavailable",
    "no_face",
    "multiple_faces",
    "looking_away",
    "tab_hidden",
    "window_blur",
    "fullscreen_exit",
    "copy_paste",
    "extended_display",
]
# Recorded by the server itself; a browser may not send these.
#   unmonitored   a stretch of the viva when no healthy heartbeat arrived
#   photo_check   a camera picture the server asked for at a random moment (see identity_checks.py)
#   voice_change  an answer that does not sound like the others
#   second_voice  someone else speaking during an answer
SERVER_KINDS = {"unmonitored", "photo_check", "voice_change", "second_voice"}
# Of those, the ones that say how much was covered rather than what the student did.
COVERAGE_KINDS = {"unmonitored"}
Severity = Literal["none", "low", "medium", "high"]
Concern = Literal["none", "low", "medium", "high"]

# Camera events where a snapshot helps the teacher tell a real problem from a false alarm.
SNAPSHOT_KINDS = {"no_face", "multiple_faces", "looking_away"}

DISCLAIMER = (
    "Proctoring signals are advisory. They show moments worth checking, not proof of copying; "
    "lighting, camera position and nerves all cause false alarms."
)

_SECONDS_30 = 30_000
_SECONDS_15 = 15_000


def severity_for(kind: str, duration_ms: Optional[int]) -> Severity:
    """How much one event matters, from its kind and (where it has one) how long it lasted."""
    d = duration_ms or 0
    if kind in ("started", "photo_check"):
        return "none"  # a photo's severity is set once it has been looked at
    if kind in ("voice_change", "second_voice"):
        return "medium"
    if kind == "unmonitored":
        return "high" if d >= 60_000 else "medium"
    if kind in ("multiple_faces", "camera_unavailable"):
        return "high"
    if kind in ("no_face", "tab_hidden"):
        return "high" if d >= _SECONDS_30 else "medium"
    if kind in ("looking_away", "window_blur"):
        return "medium" if d >= _SECONDS_15 else "low"
    if kind == "extended_display":
        return "medium"
    return "low"  # fullscreen_exit, copy_paste


class _Event(Protocol):
    kind: str
    severity: str
    duration_ms: Optional[int]
    detail: Optional[Dict[str, Any]]


def _duration(ms: int) -> str:
    seconds = round(ms / 1000)
    if seconds < 60:
        return f"{seconds} s"
    minutes, rest = divmod(seconds, 60)
    return f"{minutes} min {rest} s" if rest else f"{minutes} min"


def _times(n: int) -> str:
    return "once" if n == 1 else f"{n} times"


# kind -> (phrase, whether durations are meaningful); order is the order reasons are listed in
_REASONS: Dict[str, Tuple[str, bool]] = {
    "multiple_faces": ("Another person appeared in view", True),
    "camera_unavailable": ("The camera stopped or was turned off", False),
    "no_face": ("The student was not visible on camera", True),
    "tab_hidden": ("Left the viva tab", True),
    "extended_display": ("A second screen was connected", False),
    "looking_away": ("Looked away from the screen", True),
    "window_blur": ("Switched to another window", True),
    "fullscreen_exit": ("Left full screen", False),
    "copy_paste": ("Used copy or paste", False),
    "voice_change": ("An answer sounded like a different person", False),
    "second_voice": ("Another voice was heard during an answer", False),
    "unmonitored": ("Proctoring stopped reporting", True),
}

# A photo_check event's detail ("problem", else "status") -> phrase; photos that were fine are not listed
_PHOTO_REASONS: Dict[str, str] = {
    "different_face": "A random photo showed a different face",
    "repeated": "The camera sent the same still picture again",
    "multiple_faces": "A random photo showed more than one person",
    "no_face": "A random photo showed no face",
    "unreadable": "A random photo could not be read",
    "unanswered": "A random photo request was not answered",
}


def summarize(events: Iterable[_Event], dropped: int = 0) -> Tuple[Concern, List[str]]:
    """Overall concern and the reasons behind it, most serious first.

    Unmonitored stretches are listed as reasons but feed coverage rather than the concern level:
    missing proctoring is a different question from suspicious behaviour. Events that went over the
    per-session limits (`dropped`) raise the concern to at least medium, so flooding the limit to
    hide later events gets a viva looked at instead of hiding it.
    """
    counts: Dict[str, int] = defaultdict(int)
    totals: Dict[str, int] = defaultdict(int)
    by_severity: Dict[str, int] = defaultdict(int)
    photos: Dict[str, int] = defaultdict(int)
    detector_off = False
    for e in events:
        if e.kind == "started":
            detail = getattr(e, "detail", None) or {}
            if detail.get("camera") and detail.get("detector") is False:
                detector_off = True
            continue
        if e.kind == "photo_check":
            detail = getattr(e, "detail", None) or {}
            outcome = detail.get("problem") or detail.get("status")
            if outcome in _PHOTO_REASONS:
                photos[outcome] += 1
                by_severity[e.severity] += 1
            continue
        counts[e.kind] += 1
        totals[e.kind] += e.duration_ms or 0
        if e.kind not in COVERAGE_KINDS:
            by_severity[e.severity] += 1

    if by_severity["high"] or by_severity["medium"] >= 3:
        concern: Concern = "high"
    elif by_severity["medium"] or by_severity["low"] >= 4 or dropped:
        concern = "medium"
    elif by_severity["low"]:
        concern = "low"
    else:
        concern = "none"

    reasons: List[str] = []
    if dropped:
        reasons.append(
            f"{dropped} proctoring {'event was' if dropped == 1 else 'events were'} over the limit and not stored"
        )
    if detector_off:
        reasons.append("Face detection could not run on this device, so the camera was not checked")
    reasons += [f"{phrase} {_times(photos[key])}" for key, phrase in _PHOTO_REASONS.items() if photos[key]]
    for kind, (phrase, timed) in _REASONS.items():
        n = counts.get(kind, 0)
        if not n:
            continue
        if kind == "extended_display":
            reasons.append(phrase)
        elif timed and totals[kind]:
            reasons.append(f"{phrase} {_times(n)} ({_duration(totals[kind])} in total)")
        else:
            reasons.append(f"{phrase} {_times(n)}")
    return concern, reasons
