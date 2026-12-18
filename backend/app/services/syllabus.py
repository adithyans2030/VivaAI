"""Syllabus units and course outcomes (COs) of a subject, and how a viva covers them.

A teacher may list a subject's course outcomes (CO1, CO2, ... each with an optional target Bloom's
level) and its units (number, title, topics, and the COs the unit serves). When a subject has units,
each question is drawn from the unit asked about least so far in the viva, and tagged with one of
that unit's COs, so a viva spreads across the syllabus and reports can show a score per outcome.
Subjects without units are examined as before, from anywhere in their material.
"""

import random
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from pydantic import BaseModel, Field, ValidationError, field_validator

from app.core.logging import logger

MAX_UNITS = 30
MAX_OUTCOMES = 30


def normalize_code(code: str) -> str:
    """'co 1' -> 'CO1': upper case, no spaces."""
    return re.sub(r"\s+", "", str(code)).upper()


class CourseOutcome(BaseModel):
    code: str = Field(..., min_length=1, max_length=10)
    description: str = Field(..., min_length=1, max_length=500)
    # The Bloom's level the outcome is written at, e.g. "Apply" -> 3. Optional, informational.
    bloom_level: Optional[int] = Field(None, ge=1, le=6)

    @field_validator("code", mode="before")
    @classmethod
    def _code(cls, value: Any) -> str:
        code = normalize_code(value)
        if not re.fullmatch(r"[A-Z0-9]{1,10}", code):
            raise ValueError("An outcome code may contain only letters and digits, e.g. CO1")
        return code

    @field_validator("description", mode="before")
    @classmethod
    def _description(cls, value: Any) -> str:
        return str(value or "").strip()


class SyllabusUnit(BaseModel):
    number: int = Field(..., ge=1, le=99)
    title: str = Field(..., min_length=1, max_length=255)
    topics: str = Field(default="", max_length=2000)
    # Codes of the course outcomes this unit serves. Empty: any of the subject's outcomes.
    course_outcomes: List[str] = Field(default_factory=list, max_length=MAX_OUTCOMES)

    @field_validator("title", "topics", mode="before")
    @classmethod
    def _strip(cls, value: Any) -> str:
        return str(value or "").strip()

    @field_validator("course_outcomes", mode="before")
    @classmethod
    def _codes(cls, value: Any) -> List[str]:
        return list(dict.fromkeys(normalize_code(c) for c in (value or []) if str(c).strip()))

    @property
    def label(self) -> str:
        return f"Unit {self.number}: {self.title}"


def check_syllabus(units: Sequence[SyllabusUnit], outcomes: Sequence[CourseOutcome]) -> None:
    """Raise ValueError when units or outcomes are inconsistent with each other."""
    if len(units) > MAX_UNITS:
        raise ValueError(f"A subject can have at most {MAX_UNITS} units")
    if len(outcomes) > MAX_OUTCOMES:
        raise ValueError(f"A subject can have at most {MAX_OUTCOMES} course outcomes")
    codes = [o.code for o in outcomes]
    duplicates = sorted({c for c in codes if codes.count(c) > 1})
    if duplicates:
        raise ValueError(f"Course outcome codes must be unique: {', '.join(duplicates)}")
    numbers = [u.number for u in units]
    repeated = sorted({n for n in numbers if numbers.count(n) > 1})
    if repeated:
        raise ValueError(f"Unit numbers must be unique: {', '.join(map(str, repeated))}")
    known = set(codes)
    for unit in units:
        unknown = [c for c in unit.course_outcomes if c not in known]
        if unknown:
            raise ValueError(f"Unit {unit.number} refers to course outcomes that do not exist: {', '.join(unknown)}")


def parse_units(raw: Optional[Iterable[Any]]) -> List[SyllabusUnit]:
    """Units as stored on a subject (JSON). An entry that no longer validates is skipped, not fatal."""
    units = []
    for item in raw or []:
        try:
            units.append(SyllabusUnit.model_validate(item))
        except ValidationError as exc:
            logger.warning(f"Skipping an invalid stored syllabus unit: {exc.errors()[0].get('msg')}")
    return sorted(units, key=lambda u: u.number)


def parse_outcomes(raw: Optional[Iterable[Any]]) -> List[CourseOutcome]:
    outcomes = []
    for item in raw or []:
        try:
            outcomes.append(CourseOutcome.model_validate(item))
        except ValidationError as exc:
            logger.warning(f"Skipping an invalid stored course outcome: {exc.errors()[0].get('msg')}")
    return outcomes


def choose_unit(
    units: Sequence[SyllabusUnit], asked_units: Sequence[Optional[int]], rng: random.Random
) -> Optional[SyllabusUnit]:
    """The unit for the next question: one of those asked about least so far, picked at random."""
    if not units:
        return None
    counts = {u.number: 0 for u in units}
    for number in asked_units:
        if number in counts:
            counts[number] += 1
    fewest = min(counts.values())
    return rng.choice([u for u in units if counts[u.number] == fewest])


def choose_outcome(
    unit: Optional[SyllabusUnit],
    outcomes: Sequence[CourseOutcome],
    asked_outcomes: Sequence[Optional[str]],
    bloom_level: int,
    rng: random.Random,
) -> Optional[CourseOutcome]:
    """The outcome the next question assesses.

    From the unit's outcomes (all of the subject's when the unit lists none, or when there is no
    unit): the one assessed least so far, and among those, the one whose target Bloom's level is
    closest to the level of the question. Ties are broken at random.
    """
    if not outcomes:
        return None
    by_code = {o.code: o for o in outcomes}
    pool = [by_code[c] for c in (unit.course_outcomes if unit else []) if c in by_code] or list(outcomes)

    def key(o: CourseOutcome) -> Tuple[int, int]:
        distance = abs(o.bloom_level - bloom_level) if o.bloom_level is not None else 0
        return asked_outcomes.count(o.code), distance

    best = min(key(o) for o in pool)
    return rng.choice([o for o in pool if key(o) == best])


def outcome_breakdown(
    outcomes: Sequence[CourseOutcome], turns: Sequence[Tuple[Optional[str], Optional[float]]]
) -> List[Dict[str, Any]]:
    """For every outcome, in the subject's order: how many graded questions assessed it and their
    average score. Outcomes no question reached are listed with 0 questions, so gaps show."""
    scores: Dict[str, List[float]] = {}
    for code, score in turns:
        if code and score is not None:
            scores.setdefault(code, []).append(score)
    rows = []
    for o in outcomes:
        got = scores.pop(o.code, [])
        rows.append(_row(o.code, o.description, o.bloom_level, got))
    # Questions tagged with an outcome that the teacher has since removed.
    for code, got in sorted(scores.items()):
        rows.append(_row(code, "", None, got))
    return rows


def _row(code: str, description: str, bloom_level: Optional[int], scores: List[float]) -> Dict[str, Any]:
    return {
        "code": code,
        "description": description,
        "bloom_level": bloom_level,
        "questions": len(scores),
        "average_score": round(sum(scores) / len(scores), 2) if scores else None,
    }


def unit_cell(units: Sequence[SyllabusUnit], number: Optional[int]) -> str:
    """'Unit 2: Fundamental Rights' for a turn's unit number ('Unit 2' if since removed); '' for none."""
    if number is None:
        return ""
    unit = next((u for u in units if u.number == number), None)
    return unit.label if unit else f"Unit {number}"


def unit_breakdown(
    units: Sequence[SyllabusUnit], turns: Sequence[Tuple[Optional[int], Optional[float]]]
) -> List[Dict[str, Any]]:
    """For every unit: graded questions drawn from it and their average score."""
    scores: Dict[int, List[float]] = {}
    for number, score in turns:
        if number is not None and score is not None:
            scores.setdefault(number, []).append(score)
    rows = []
    for u in units:
        got = scores.pop(u.number, [])
        rows.append(
            {
                "number": u.number,
                "title": u.title,
                "questions": len(got),
                "average_score": round(sum(got) / len(got), 2) if got else None,
            }
        )
    for number, got in sorted(scores.items()):
        rows.append(
            {"number": number, "title": "", "questions": len(got), "average_score": round(sum(got) / len(got), 2)}
        )
    return rows
