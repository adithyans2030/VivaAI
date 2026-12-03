"""Advisory proctoring summary: turns browser events into a concern level and readable reasons.

The student's browser detects behaviour (face missing, another person, looking away, leaving the tab)
and reports events. Nothing here decides an outcome: the concern level only tells the teacher which
vivas are worth a closer look, and every reason points at events with timestamps they can check.
"""

from collections import defaultdict
from typing import Dict, Iterable, List, Literal, Optional, Protocol, Tuple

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
    if kind == "started":
        return "none"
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
}


def summarize(events: Iterable[_Event]) -> Tuple[Concern, List[str]]:
    """Overall concern and the reasons behind it, most serious first."""
    counts: Dict[str, int] = defaultdict(int)
    totals: Dict[str, int] = defaultdict(int)
    by_severity: Dict[str, int] = defaultdict(int)
    for e in events:
        if e.kind == "started":
            continue
        counts[e.kind] += 1
        totals[e.kind] += e.duration_ms or 0
        by_severity[e.severity] += 1

    if by_severity["high"] or by_severity["medium"] >= 3:
        concern: Concern = "high"
    elif by_severity["medium"] or by_severity["low"] >= 4:
        concern = "medium"
    elif by_severity["low"]:
        concern = "low"
    else:
        concern = "none"

    reasons: List[str] = []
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
