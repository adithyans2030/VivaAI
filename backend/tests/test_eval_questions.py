"""The Bloom's level question check (scripts/eval_questions.py), run offline with scripted models."""

import argparse
import asyncio
import importlib.util
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

from app.services.bloom import BLOOM_LEVELS

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "eval_questions.py"
spec = importlib.util.spec_from_file_location("eval_questions", SCRIPT)
assert spec and spec.loader
eq = importlib.util.module_from_spec(spec)
spec.loader.exec_module(eq)


class ScriptedExaminerModel:
    """Writes a question that names the level it was asked for, so the judge can read it back."""

    def __init__(self, fail: bool = False):
        self.fail = fail
        self.prompts: List[str] = []

    async def generate_json(self, prompt: str, system: Optional[str] = None) -> Dict[str, Any]:
        self.prompts.append(prompt)
        if self.fail:
            raise RuntimeError("model offline")
        level = int(re.search(r"BLOOM'S LEVEL FOR THIS QUESTION: L(\d)", prompt).group(1))  # type: ignore[union-attr]
        return {
            "topic": "T",
            "question_type": "x",
            "question_text": f"Which reasoning at stage {level} would you use for the case described here?",
            "expected_key_points": ["a", "b"],
        }


class ScriptedJudge:
    """Agrees with the asked-for level, except that it places every L6 question at L5."""

    def __init__(self) -> None:
        self.calls = 0

    async def generate_json(self, prompt: str, system: Optional[str] = None) -> Dict[str, Any]:
        self.calls += 1
        level = int(re.search(r"at stage (\d)", prompt).group(1))  # type: ignore[union-attr]
        return {
            "level": 5 if level == 6 else level,
            "reason": "r",
            "fits_discipline": True,
            "grounded": level != 1,
            "single_question": True,
            "speakable": True,
        }


def _args(**overrides: Any) -> argparse.Namespace:
    values = dict(
        label="t",
        judge="scripted:judge",
        levels=[1, 2, 3, 4, 5, 6],
        samples=1,
        prompt_version="v3",
        temperature=0.9,
        judge_temperature=0.0,
        seed=1,
        pace=0.0,
    )
    values.update(overrides)
    return argparse.Namespace(**values)


@pytest.fixture
def scripted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Dict[str, Any]:
    models = {"examiner": ScriptedExaminerModel(), "judge": ScriptedJudge()}
    monkeypatch.setattr(eq, "RESULTS", tmp_path / "results")
    monkeypatch.setattr(
        eq,
        "build_provider",
        lambda spec, temperature, role, pace: eq.Capture(
            models["judge" if spec.startswith("scripted:judge") else "examiner"]
        ),
    )
    return models


# --------------------------------------------------------------------------- Test cases


def test_shipped_cases_are_valid_and_cover_every_school() -> None:
    cases = eq.load_cases()
    assert len(cases) >= 10
    schools = {c["school"] for c in cases}
    assert schools >= {
        "sciences_engineering",
        "commerce_management",
        "law",
        "social_sciences_humanities",
        "architecture_education",
    }
    for case in cases:
        assert case["unit_model"] and case["outcome_model"] and len(case["material"]) >= 2, case["id"]


@pytest.mark.parametrize(
    "cases, message",
    [
        ([{"id": "a", "subject": "S", "school": "law", "material": ["m"]}] * 2, "unique id"),
        ([{"id": "a", "subject": "S", "school": "astrology", "material": ["m"]}], "unknown school"),
        ([{"id": "a", "subject": "S", "school": "law", "material": []}], "material"),
    ],
)
def test_bad_cases_are_rejected(tmp_path: Path, cases: List[Any], message: str) -> None:
    path = tmp_path / "cases.json"
    path.write_text(json.dumps({"cases": cases}), encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        eq.load_cases(path)


# --------------------------------------------------------------------------- Checks and parsing


def test_format_checks_use_the_levels_limits() -> None:
    short = eq.format_checks("Why does Dijkstra fail with negative edges?", 2)
    assert short["words_ok"] and short["sentences_ok"] and short["ends_with_question"]
    assert short["question_marks"] == 1 and not short["starts_with_imagine"]

    too_long = eq.format_checks(" ".join(["word"] * (BLOOM_LEVELS[1].max_words + 1)) + "?", 1)
    assert not too_long["words_ok"]
    many = eq.format_checks("One. Two. Three. Four. Five?", 4)
    assert many["sentences"] == 5 and not many["sentences_ok"]
    assert eq.format_checks("Imagine a firm. What now?", 3)["starts_with_imagine"]


@pytest.mark.parametrize(
    "value, expected",
    [
        (3, 3),
        ("3", 3),
        ("L4", 4),
        ("L5 Evaluate", 5),
        ("Apply", 3),
        ("analyse", 4),
        (7, None),
        (True, None),
        ("high", None),
    ],
)
def test_parse_level(value: Any, expected: Optional[int]) -> None:
    assert eq.parse_level(value) == expected


def test_parse_judgement() -> None:
    got = eq.parse_judgement({"level": "L2", "reason": "explain", "fits_discipline": "yes", "grounded": False})
    assert got == {
        "level": 2,
        "reason": "explain",
        "fits_discipline": True,
        "grounded": False,
        "single_question": None,
        "speakable": None,
    }
    assert eq.parse_judgement({"reason": "no level"}) is None
    assert eq.parse_judgement("not a dict") is None


def test_judge_prompt_is_blind_to_the_target() -> None:
    case = eq.load_cases()[0]
    prompt = eq.fill_judge_prompt(eq.JUDGE_PROMPT.read_text(encoding="utf-8"), case, "Why is it so?")
    assert "{{" not in prompt and case["material"][0] in prompt and '"Why is it so?"' in prompt
    assert "asked for" not in prompt.lower() and "target" not in prompt.lower()


# --------------------------------------------------------------------------- A whole run


def test_run_judges_every_level_and_reuses_saved_work(scripted: Dict[str, Any]) -> None:
    cases = [c for c in eq.load_cases() if c["id"] in ("sci-dsa", "law-con")]
    run = asyncio.run(eq.run_model("scripted:examiner", cases, _args()))
    records = run["records"]
    assert len(records) == 12 and not any(r["fallback"] for r in records)

    # The examiner was told each level exactly, given the case's own material and the school's style.
    prompts = scripted["examiner"].prompts
    for level in range(1, 7):
        assert any(f"BLOOM'S LEVEL FOR THIS QUESTION: L{level} " in p for p in prompts)
    assert any("Bellman-Ford" in p and "Sciences & Engineering" in p for p in prompts)
    assert any("Article 19(2)" in p and "IRAC" in p for p in prompts)

    summary = eq.summarize(records)
    assert summary["judge"] == {"n": 12, "exact": round(10 / 12, 3), "within_one": 1.0, "bias": round(-2 / 12, 2)}
    assert summary["by_level"][6] == 0.0 and summary["by_level"][3] == 1.0
    assert summary["confusion"][6][5] == 2
    assert summary["grounded"] == round(10 / 12, 3)

    # Nothing changed: the second run asks neither model anything.
    calls_before = (len(scripted["examiner"].prompts), scripted["judge"].calls)
    again = asyncio.run(eq.run_model("scripted:examiner", cases, _args()))
    assert (len(scripted["examiner"].prompts), scripted["judge"].calls) == calls_before
    assert [r["question"] for r in again["records"]] == [r["question"] for r in records]

    # A run over fewer levels keeps the saved records of the others.
    asyncio.run(eq.run_model("scripted:examiner", cases, _args(levels=[2])))
    saved = json.loads(eq.result_path("t", "scripted:examiner").read_text(encoding="utf-8"))
    assert len(saved["records"]) == 12

    # Other settings, same label: refused rather than mixed.
    with pytest.raises(SystemExit, match="different settings"):
        asyncio.run(eq.run_model("scripted:examiner", cases, _args(temperature=0.2)))


def test_a_failed_model_is_counted_as_fallback_and_not_judged(scripted: Dict[str, Any]) -> None:
    scripted["examiner"].fail = True
    cases = [c for c in eq.load_cases() if c["id"] == "soc-psych"]
    run = asyncio.run(eq.run_model("scripted:examiner", cases, _args(levels=[3, 5])))
    assert all(r["fallback"] for r in run["records"]) and scripted["judge"].calls == 0
    assert eq.summarize(run["records"])["fallback"] == 2


# --------------------------------------------------------------------------- Teacher review


def test_review_sheet_is_blind_and_keeps_teacher_labels(scripted: Dict[str, Any], tmp_path: Path) -> None:
    from openpyxl import load_workbook

    cases = eq.load_cases()
    chosen = [c for c in cases if c["id"] == "com-fin"]
    run = asyncio.run(eq.run_model("scripted:examiner", chosen, _args()))
    sheet_path = tmp_path / "review.xlsx"
    assert eq.export_review([run], cases, sheet_path) == 6

    wb = load_workbook(sheet_path)
    sheet = wb["Review"]
    header = [c.value for c in sheet[1]]
    assert header == [
        "ID",
        "Subject",
        "School",
        "Unit",
        "Question",
        "Teacher level (1-6)",
        "Fits the discipline? (Y/N)",
        "Notes",
    ]
    ids = [row[0] for row in sheet.iter_rows(min_row=2, values_only=True)]
    # Nothing on the sheet gives away the asked-for level: opaque ids, no level or judge columns.
    assert all(re.fullmatch(r"Q-[0-9a-f]{8}", i) for i in ids)
    assert not any("target" in str(h).lower() or "judge" in str(h).lower() for h in header)

    # A teacher labels two questions: the asked-for L1 one correctly, the L4 one as L2.
    by_target = {r["review_id"]: r["target"] for r in run["records"]}
    for row in sheet.iter_rows(min_row=2):
        target = by_target[row[0].value]
        if target == 1:
            row[5].value, row[6].value = 1, "Y"
        elif target == 4:
            row[5].value, row[6].value, row[7].value = 2, "n", "Just recall"
    wb.save(sheet_path)

    labels = eq.read_labels(sheet_path)
    assert sorted(lab["level"] for lab in labels.values() if lab["level"]) == [1, 2]
    summary = eq.summarize(run["records"], labels)
    assert summary["teacher"] == {"n": 2, "exact": 0.5, "within_one": 0.5, "bias": -1.0}
    # The judge said L1 and L4 for those two; the teacher said L1 and L2.
    assert summary["judge_vs_teacher"]["exact"] == 0.5
    assert summary["teacher_fits_discipline"] == 0.5

    # Exporting again keeps what the teacher entered.
    eq.export_review([run], cases, sheet_path)
    assert eq.read_labels(sheet_path) == labels


def test_report_table_has_a_row_per_run(scripted: Dict[str, Any]) -> None:
    cases = [c for c in eq.load_cases() if c["id"] == "edu-ped"]
    run = asyncio.run(eq.run_model("scripted:examiner", cases, _args()))
    run["summary"] = eq.summarize(run["records"])
    text = eq.table([run])
    assert "exact" in text.splitlines()[0] and "t scripted:examiner" in text
    assert "asked-for level" in eq.detail(run) and "judged L5" in eq.detail(run)
