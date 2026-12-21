"""Check that the examiner asks questions at the Bloom's level it is told to.

For every test case in evals/question_cases.json (a subject, its school, a syllabus unit and some
course material) and every Bloom's level from L1 to L6, the real ExaminerService is asked for one
question at exactly that level (the subject's level range is set to that one level). Then:

- simple checks run on each question: word and sentence limits, one question mark, fallback used;
- with --judge, a second model labels each question's level without being told the target, and
  checks discipline style, grounding in the material, one question, and answerable aloud;
- with --export-review, the questions go to a spreadsheet, without the target levels, for a
  teacher to label. --report then also compares the examiner and the judge with the teacher.

    python scripts/eval_questions.py --models ollama:gemma2:2b --judge gemini:gemini-3.5-flash-lite
    python scripts/eval_questions.py --models gemini:gemini-3.5-flash-lite --judge gemini:gemini-3.5-flash-lite --pace 4
    python scripts/eval_questions.py --report --detail
    python scripts/eval_questions.py --export-review

Results go to evals/question_results/<label>__<model>.json and are reused on the next run when
nothing that the model saw has changed, so an interrupted run carries on and a new --judge only
judges. The judge is itself a model: trust it once its labels agree with a teacher's.
"""

import argparse
import asyncio
import hashlib
import json
import os
import random
import re
import statistics
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple
from unittest.mock import patch

os.environ.setdefault("ENVIRONMENT", "development")
BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from app.services.bloom import BLOOM_LEVELS, DISCIPLINES, get_discipline, level_label  # noqa: E402
from app.services.rag import RetrievedContext, SourceReference  # noqa: E402
from app.services.syllabus import CourseOutcome, SyllabusUnit  # noqa: E402

CASES = BACKEND / "evals" / "question_cases.json"
JUDGE_PROMPT = BACKEND / "evals" / "prompts" / "bloom_judge.txt"
# Not evals/results: scripts/eval_grader.py --report reads every file there as a grading run.
RESULTS = BACKEND / "evals" / "question_results"
REVIEW = BACKEND / "evals" / "question_review.xlsx"
LEVELS = tuple(sorted(BLOOM_LEVELS))
CHECKS = ("fits_discipline", "grounded", "single_question", "speakable")


# ---- test cases -----------------------------------------------------------------------------


def load_cases(path: Path = CASES) -> List[Dict[str, Any]]:
    """The test cases, checked: unique ids, a known school, a valid unit and outcome, some material."""
    cases = json.loads(path.read_text(encoding="utf-8"))["cases"]
    seen: Set[str] = set()
    for case in cases:
        cid = case.get("id")
        if not cid or cid in seen:
            raise ValueError(f"Every case needs a unique id; got {cid!r}")
        seen.add(cid)
        if case.get("school") not in DISCIPLINES:
            raise ValueError(f"{cid}: unknown school {case.get('school')!r}")
        material = case.get("material")
        if (
            not isinstance(material, list)
            or not material
            or not all(isinstance(m, str) and m.strip() for m in material)
        ):
            raise ValueError(f"{cid}: material must be a non-empty list of text chunks")
        if not case.get("subject"):
            raise ValueError(f"{cid}: subject is required")
        case["unit_model"] = SyllabusUnit.model_validate(case["unit"]) if case.get("unit") else None
        case["outcome_model"] = CourseOutcome.model_validate(case["outcome"]) if case.get("outcome") else None
    return cases


class CaseStore:
    """Stands in for the RAG store: serves one case's material, ranked by shared words.

    The script never touches the real vector database, and each case sees only its own material.
    """

    def __init__(self, case: Dict[str, Any]):
        self.chunks = [
            SourceReference(
                document_id=case["id"], filename=f"{case['id']}.txt", page=i + 1, chunk_index=i, score=0.0, excerpt=text
            )
            for i, text in enumerate(case["material"])
        ]

    @staticmethod
    def _words(text: str) -> Set[str]:
        return set(re.findall(r"\w+", text.lower()))

    async def retrieve(self, subject_id: str, query: str, top_k: Optional[int] = None) -> RetrievedContext:
        q = self._words(query)
        ranked = sorted(self.chunks, key=lambda c: len(q & self._words(c.excerpt)), reverse=True)[: top_k or 4]
        combined = "\n\n---\n\n".join(f"[{s.filename} P.{s.page}]: {s.excerpt}" for s in ranked)
        return RetrievedContext(subject_id=subject_id, query=query, sources=ranked, combined_context=combined)

    async def sample_chunks(
        self,
        subject_id: str,
        count: int,
        exclude: Optional[Set[Tuple[str, int]]] = None,
        rng: Optional[random.Random] = None,
    ) -> List[SourceReference]:
        pool = [c for c in self.chunks if (c.document_id, c.chunk_index) not in (exclude or set())] or self.chunks
        return (rng or random.Random()).sample(pool, min(count, len(pool)))


# ---- providers ------------------------------------------------------------------------------


class Capture:
    """Wraps a provider: keeps each prompt, reply and timing, and spaces calls with --pace."""

    def __init__(self, inner: Any, pace: float = 0.0):
        self.inner = inner
        self.pace = pace
        self.calls: List[Dict[str, Any]] = []
        self._last = 0.0

    async def generate_json(self, prompt: str, system: Optional[str] = None) -> Dict[str, Any]:
        wait = self._last + self.pace - time.monotonic()
        if wait > 0:
            await asyncio.sleep(wait)
        self._last = time.monotonic()
        started = time.perf_counter()
        call: Dict[str, Any] = {"prompt": prompt}
        try:
            reply = await self.inner.generate_json(prompt, system)
            call["reply"] = reply
            return reply
        except Exception as exc:
            call["error"] = f"{type(exc).__name__}: {exc}"[:300]
            raise
        finally:
            call["seconds"] = round(time.perf_counter() - started, 2)
            self.calls.append(call)


def build_provider(spec: str, temperature: float, role: str, pace: float) -> Capture:
    """A provider for 'ollama:gemma2:2b' or 'gemini:gemini-3.5-flash-lite' style specs."""
    from app.core.config import settings
    from app.services.llm import get_llm_provider

    name, _, model = spec.partition(":")
    inner = get_llm_provider(
        force_provider=name,
        model=model or None,
        temperature=temperature,
        gemini_api_key=settings.gemini_key_for(role) if name == "gemini" else None,  # type: ignore[arg-type]
    )
    return Capture(inner, pace=pace)


# ---- checks that need no model --------------------------------------------------------------


def format_checks(question: str, level: int) -> Dict[str, Any]:
    """Length and shape limits the examiner prompt sets for the level."""
    limits = BLOOM_LEVELS[level]
    words = len(re.findall(r"\b[\w'’-]+\b", question))
    sentences = len([s for s in re.split(r"(?<=[.?!])\s+", question.strip()) if s])
    return {
        "words": words,
        "sentences": sentences,
        "words_ok": words <= limits.max_words,
        "sentences_ok": sentences <= limits.max_sentences,
        "question_marks": question.count("?"),
        "ends_with_question": question.rstrip().endswith("?"),
        "starts_with_imagine": question.lstrip().lower().startswith("imagine"),
    }


# ---- generating -----------------------------------------------------------------------------


async def generate_one(
    examiner: Any, capture: Capture, case: Dict[str, Any], level: int, sample: int, seed: int
) -> Dict[str, Any]:
    """One question at exactly `level`, through the examiner's real generate_question."""
    import app.services.examiner as examiner_module

    examiner.rng = random.Random(f"{seed}:{case['id']}:{level}:{sample}")
    capture.calls.clear()
    store = CaseStore(case)
    started = time.perf_counter()
    with patch.object(examiner_module, "get_rag_store", lambda: store):
        q = await examiner.generate_question(
            subject_id=case["id"],
            subject_name=case["subject"],
            turn_number=2,  # not the warm-up
            covered_topics=[],
            previous_question_types=["warmup"],
            discipline=case["school"],
            program=case.get("program", ""),
            bloom_range=(level, level),
            units=[case["unit_model"]] if case["unit_model"] else [],
            outcomes=[case["outcome_model"]] if case["outcome_model"] else [],
        )
    seconds = round(time.perf_counter() - started, 2)
    fallback = q.bloom_level is None  # the examiner gave up on the model and used a stand-in question
    return {
        "case": case["id"],
        "school": case["school"],
        "target": level,
        "sample": sample,
        "question": q.question_text,
        "question_type": q.question_type,
        "topic": q.topic,
        "expected_key_points": q.expected_key_points,
        "fallback": fallback,
        "format": format_checks(q.question_text, level),
        "seconds": seconds,
        "llm_calls": [{k: v for k, v in c.items() if k != "prompt"} for c in capture.calls],
        "prompt": capture.calls[-1]["prompt"] if capture.calls else None,
    }


# ---- judging --------------------------------------------------------------------------------


def levels_text() -> str:
    return "\n".join(f"L{lv.level} {lv.name} ({lv.verbs}): {lv.demand}" for lv in BLOOM_LEVELS.values())


def fill_judge_prompt(template: str, case: Dict[str, Any], question: str) -> str:
    school = get_discipline(case["school"])
    replacements = {
        "{{subject}}": case["subject"],
        "{{discipline_label}}": school.label,
        "{{discipline_style}}": school.style,
        "{{material}}": "\n\n".join(case["material"]),
        "{{levels}}": levels_text(),
        # Last: generated text, so nothing in it can be taken for a placeholder.
        "{{question}}": question,
    }
    for placeholder, value in replacements.items():
        template = template.replace(placeholder, value)
    return template


_NAMES = {lv.name.lower(): lv.level for lv in BLOOM_LEVELS.values()}
_NAMES["analyse"] = 4


def parse_level(value: Any) -> Optional[int]:
    """3, '3', 'L3', 'Apply' or 'L3 Apply' -> 3; anything else -> None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and float(value).is_integer() and int(value) in LEVELS:
        return int(value)
    if isinstance(value, str):
        match = re.search(r"\b[Ll]?([1-6])\b", value)
        if match:
            return int(match.group(1))
        for name, number in _NAMES.items():
            if name in value.lower():
                return number
    return None


def parse_judgement(reply: Any) -> Optional[Dict[str, Any]]:
    """The judge's reply, or None when it gave no usable level."""
    if not isinstance(reply, dict):
        return None
    level = parse_level(reply.get("level"))
    if level is None:
        return None
    judgement: Dict[str, Any] = {"level": level, "reason": str(reply.get("reason") or "")[:500]}
    for check in CHECKS:
        value = reply.get(check)
        if isinstance(value, str):
            value = value.strip().lower() in ("true", "yes", "y")
        judgement[check] = bool(value) if value is not None else None
    return judgement


async def judge_one(judge: Capture, template: str, case: Dict[str, Any], question: str) -> Dict[str, Any]:
    prompt = fill_judge_prompt(template, case, question)
    for attempt in range(2):
        try:
            parsed = parse_judgement(await judge.generate_json(prompt))
        except Exception as exc:  # network, quota, bad JSON
            parsed, error = None, f"{type(exc).__name__}: {exc}"[:300]
        else:
            error = "no usable level in the reply"
        if parsed:
            return parsed
        if attempt == 0:
            prompt += "\n\nReply with ONLY the JSON object, with level as an integer from 1 to 6."
    return {"level": None, "error": error}


# ---- running --------------------------------------------------------------------------------


def digest(*parts: Any) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:16]


def review_id(model: str, case: str, level: int, sample: int) -> str:
    """Opaque row id for the teacher's sheet: must not give away the target level."""
    return "Q-" + digest("review", model, case, level, sample)[:8]


def case_inputs(case: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in case.items() if not k.endswith("_model")}


def result_path(label: str, model: str) -> Path:
    return RESULTS / f"{label}__{model.replace(':', '_').replace('/', '_')}.json"


def save(run: Dict[str, Any]) -> None:
    path = result_path(run["label"], run["model"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(run, indent=2, ensure_ascii=False), encoding="utf-8")


async def run_model(spec: str, cases: List[Dict[str, Any]], args: argparse.Namespace) -> Dict[str, Any]:
    from app.services.examiner import ExaminerService

    generator = build_provider(spec, args.temperature, "examiner", args.pace)
    examiner = ExaminerService(prompt_version=args.prompt_version, llm_provider=generator)
    judge = build_provider(args.judge, args.judge_temperature, "grader", args.pace) if args.judge else None
    judge_template = JUDGE_PROMPT.read_text(encoding="utf-8")

    settings = {"prompt_version": args.prompt_version, "temperature": args.temperature, "seed": args.seed}
    run: Dict[str, Any] = {"label": args.label, "model": spec, "settings": settings, "records": []}
    path = result_path(args.label, spec)
    saved: Dict[str, Dict[str, Any]] = {}
    if path.exists():
        old = json.loads(path.read_text(encoding="utf-8"))
        if old["settings"] != settings:
            raise SystemExit(f"{path.name} was made with different settings. Use another --label, or delete it.")
        saved = {r["key"]: r for r in old["records"]}

    wanted = [(c, lv, s) for c in cases for lv in args.levels for s in range(args.samples)]
    keys_wanted = set()
    records: List[Dict[str, Any]] = []
    for n, (case, level, sample) in enumerate(wanted, start=1):
        key = f"{case['id']}|{level}|{sample}"
        keys_wanted.add(key)
        inputs = digest(examiner.question_prompt_template, case_inputs(case), level, sample, settings)
        record = saved.get(key)
        if not record or record.get("inputs") != inputs:
            record = await generate_one(examiner, generator, case, level, sample, args.seed)
            record.update(key=key, inputs=inputs, review_id=review_id(spec, case["id"], level, sample))
        if judge and not record["fallback"]:
            judge_inputs = digest(judge_template, args.judge, case_inputs(case), record["question"])
            current = record.get("judgement") or {}
            if current.get("inputs") != judge_inputs or current.get("level") is None:
                record["judgement"] = {
                    **(await judge_one(judge, judge_template, case, record["question"])),
                    "judge": args.judge,
                    "inputs": judge_inputs,
                }
        records.append(record)
        # Saved after every question, keeping records outside this run's --only / --levels.
        run["records"] = [r for k, r in saved.items() if k not in keys_wanted] + records
        save(run)
        judged = (record.get("judgement") or {}).get("level")
        verdict = "fallback" if record["fallback"] else (f"judged L{judged}" if judged else "not judged")
        print(f"  [{n}/{len(wanted)}] {case['id']:13s} L{level}  {verdict:11s} {record['question'][:70]}", flush=True)
    return run


# ---- teacher review sheet -------------------------------------------------------------------


def read_labels(path: Path = REVIEW) -> Dict[str, Dict[str, Any]]:
    """Teacher labels from the review sheet: {review id: {level, fits_discipline, notes}}."""
    if not path.exists():
        return {}
    from openpyxl import load_workbook

    sheet = load_workbook(path)["Review"]
    rows = sheet.iter_rows(values_only=True)
    header = [str(h or "").strip() for h in next(rows)]
    col = {name: header.index(name) for name in ("ID", "Teacher level (1-6)", "Fits the discipline? (Y/N)", "Notes")}
    labels = {}
    for row in rows:
        rid = row[col["ID"]]
        if not rid:
            continue
        level = parse_level(row[col["Teacher level (1-6)"]])
        fits_raw = str(row[col["Fits the discipline? (Y/N)"]] or "").strip().upper()
        labels[str(rid)] = {
            "level": level,
            "fits_discipline": {"Y": True, "N": False}.get(fits_raw[:1]) if fits_raw else None,
            "notes": row[col["Notes"]] or "",
        }
    return labels


def export_review(runs: List[Dict[str, Any]], cases: List[Dict[str, Any]], path: Path = REVIEW) -> int:
    """Write the questions for a teacher to label, keeping labels already entered.

    The sheet shows neither the target level nor the judge's: rows are shuffled and ids are opaque,
    so the teacher labels each question on its own.
    """
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font
    from openpyxl.worksheet.datavalidation import DataValidation

    existing = read_labels(path)
    by_case = {c["id"]: c for c in cases}
    rows = []
    for run in runs:
        for r in run["records"]:
            if r.get("fallback") or r["case"] not in by_case:
                continue
            case = by_case[r["case"]]
            rows.append((r["review_id"], case, r["question"]))
    random.Random(0).shuffle(rows)

    wb = Workbook()
    sheet = wb.active
    sheet.title = "Review"
    header = [
        "ID",
        "Subject",
        "School",
        "Unit",
        "Question",
        "Teacher level (1-6)",
        "Fits the discipline? (Y/N)",
        "Notes",
    ]
    sheet.append(header)
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for rid, case, question in rows:
        label = existing.get(rid, {})
        fits = {True: "Y", False: "N"}.get(label.get("fits_discipline"))  # type: ignore[arg-type]
        sheet.append(
            [
                rid,
                case["subject"],
                get_discipline(case["school"]).label,
                case["unit_model"].label if case["unit_model"] else "",
                question,
                label.get("level"),
                fits,
                label.get("notes") or None,
            ]
        )
    for letter, width in zip("ABCDEFGH", (12, 28, 24, 32, 80, 12, 14, 40)):
        sheet.column_dimensions[letter].width = width
    for row in sheet.iter_rows(min_row=2, min_col=5, max_col=5):
        row[0].alignment = Alignment(wrap_text=True, vertical="top")
    level_rule = DataValidation(type="whole", operator="between", formula1="1", formula2="6", allow_blank=True)
    level_rule.add(f"F2:F{max(2, sheet.max_row)}")
    sheet.add_data_validation(level_rule)
    sheet.freeze_panes = "A2"

    guide = wb.create_sheet("How to label")
    guide.column_dimensions["A"].width = 110
    for line in [
        "For each question, write the Bloom's level a good answer actually needs (1-6), judged by what the",
        "student must do to answer well, not by the verb used. A question that can be answered by reciting a",
        "definition is level 1 or 2, however it is worded. Then say whether it is asked the way your discipline",
        "assesses (Y/N). Leave a row blank to skip it. Re-exporting keeps what you have entered.",
        "",
        *[f"L{lv.level} {lv.name} ({lv.verbs}): {lv.demand}" for lv in BLOOM_LEVELS.values()],
    ]:
        guide.append([line])
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return len(rows)


# ---- metrics --------------------------------------------------------------------------------


def _rate(values: Sequence[Optional[bool]]) -> Optional[float]:
    known = [v for v in values if v is not None]
    return round(sum(known) / len(known), 3) if known else None


def summarize(records: List[Dict[str, Any]], labels: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, Any]:
    labels = labels or {}
    usable = [r for r in records if not r["fallback"]]
    judged = [r for r in usable if (r.get("judgement") or {}).get("level")]
    summary: Dict[str, Any] = {
        "questions": len(records),
        "fallback": len(records) - len(usable),
        "judged": len(judged),
        "seconds_mean": round(statistics.fmean(r["seconds"] for r in records), 1) if records else None,
        "words_ok": _rate([r["format"]["words_ok"] for r in usable]),
        "sentences_ok": _rate([r["format"]["sentences_ok"] for r in usable]),
        "one_question_mark": _rate([r["format"]["question_marks"] == 1 for r in usable]),
    }

    def agreement(pairs: List[Tuple[int, int]]) -> Dict[str, Any]:
        return {
            "n": len(pairs),
            "exact": round(sum(a == b for a, b in pairs) / len(pairs), 3) if pairs else None,
            "within_one": round(sum(abs(a - b) <= 1 for a, b in pairs) / len(pairs), 3) if pairs else None,
            # Positive: the questions came out at a higher level than asked for.
            "bias": round(statistics.fmean(b - a for a, b in pairs), 2) if pairs else None,
        }

    pairs = [(r["target"], r["judgement"]["level"]) for r in judged]
    summary["judge"] = agreement(pairs)
    summary["by_level"] = {}
    for lv in LEVELS:
        at_level = [j for t, j in pairs if t == lv]
        summary["by_level"][lv] = round(sum(j == lv for j in at_level) / len(at_level), 2) if at_level else None
    summary["by_school"] = {}
    for school in sorted({r["school"] for r in judged}):
        sp = [(r["target"], r["judgement"]["level"]) for r in judged if r["school"] == school]
        summary["by_school"][school] = round(sum(a == b for a, b in sp) / len(sp), 2)
    summary["confusion"] = {lv: {j: sum(1 for t, g in pairs if t == lv and g == j) for j in LEVELS} for lv in LEVELS}
    for check in CHECKS:
        summary[check] = _rate([r["judgement"].get(check) for r in judged])

    # Against a teacher's labels, where there are any.
    taught = [(r, labels[r["review_id"]]) for r in usable if (labels.get(r["review_id"]) or {}).get("level")]
    summary["teacher"] = agreement([(r["target"], lab["level"]) for r, lab in taught])
    summary["judge_vs_teacher"] = agreement(
        [(lab["level"], r["judgement"]["level"]) for r, lab in taught if (r.get("judgement") or {}).get("level")]
    )
    summary["teacher_fits_discipline"] = _rate([lab.get("fits_discipline") for _, lab in taught])
    return summary


COLUMNS = [
    ("questions", "n"),
    ("fallback", "fallbk"),
    ("judge.exact", "exact"),
    ("judge.within_one", "within1"),
    ("judge.bias", "bias"),
    *[(f"by_level.{lv}", f"L{lv}") for lv in LEVELS],
    ("fits_discipline", "style"),
    ("grounded", "ground"),
    ("words_ok", "length"),
    ("seconds_mean", "s/q"),
    ("teacher.exact", "t.exact"),
    ("judge_vs_teacher.exact", "jud=t"),
]


def _get(summary: Dict[str, Any], dotted: str) -> Any:
    """summary['judge']['exact'] for 'judge.exact'; level keys ('by_level.3') are integers."""
    value: Any = summary
    for part in dotted.split("."):
        if not isinstance(value, dict):
            return None
        value = value.get(int(part) if part.isdigit() else part)
    return value


def table(runs: List[Dict[str, Any]]) -> str:
    lines = [f"{'run':40s} " + " ".join(f"{h:>7s}" for _, h in COLUMNS)]
    for run in runs:
        cells = []
        for key, _ in COLUMNS:
            value = _get(run["summary"], key)
            cells.append(f"{'-' if value is None else str(value):>7s}")
        lines.append(f"{(run['label'] + ' ' + run['model'])[:40]:40s} " + " ".join(cells))
    return "\n".join(lines)


def detail(run: Dict[str, Any]) -> str:
    """Confusion matrix and the questions the judge placed at another level."""
    s = run["summary"]
    lines = [f"\n{run['label']} {run['model']}: asked-for level (rows) against judged level (columns)"]
    lines.append("        " + " ".join(f"{'L' + str(j):>4s}" for j in LEVELS))
    for lv in LEVELS:
        lines.append(f"  L{lv} {BLOOM_LEVELS[lv].name[:3]} " + " ".join(f"{s['confusion'][lv][j]:>4d}" for j in LEVELS))
    lines.append(f"  by school: {s['by_school']}")
    misses = [r for r in run["records"] if (r.get("judgement") or {}).get("level") not in (None, r["target"])]
    if misses:
        lines.append("  off-level questions:")
    for r in sorted(misses, key=lambda r: (r["target"], r["case"])):
        j = r["judgement"]
        lines.append(f"    {r['case']:13s} asked {level_label(r['target']):13s} judged L{j['level']}: {r['question']}")
        lines.append(f"    {'':13s} why: {j.get('reason', '')}")
    return "\n".join(lines)


def load_runs() -> List[Dict[str, Any]]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(RESULTS.glob("*.json"))]


def main() -> None:
    from app.core.config import settings

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--models", nargs="+", default=[], help="examiner models, provider:model")
    parser.add_argument("--judge", help="model that labels each question's level, provider:model")
    parser.add_argument("--label", default="run", help="name for this configuration in the results")
    parser.add_argument("--cases", default=str(CASES))
    parser.add_argument("--only", help="comma-separated case ids, e.g. law-con,soc-psych")
    parser.add_argument("--levels", default="1,2,3,4,5,6", help="comma-separated Bloom's levels to ask for")
    parser.add_argument("--samples", type=int, default=1, help="questions per case and level")
    parser.add_argument("--prompt-version", default="v3")
    parser.add_argument("--temperature", type=float, default=settings.EXAMINER_TEMPERATURE)
    parser.add_argument("--judge-temperature", type=float, default=0.0)
    parser.add_argument("--seed", type=int, default=1, help="seeds the examiner's choice of framing")
    parser.add_argument("--pace", type=float, default=0.0, help="least seconds between calls to a hosted API")
    parser.add_argument("--report", action="store_true", help="compare every saved run")
    parser.add_argument("--detail", action="store_true", help="with --report: confusion matrix and misses")
    parser.add_argument("--export-review", action="store_true", help="write the teacher's labelling sheet")
    parser.add_argument("--labels", default=str(REVIEW), help="the teacher's labelled sheet")
    args = parser.parse_args()

    cases = load_cases(Path(args.cases))
    if args.only:
        wanted = {w.strip() for w in args.only.split(",")}
        unknown = wanted - {c["id"] for c in cases}
        if unknown:
            parser.error(f"unknown case ids: {', '.join(sorted(unknown))}")
        cases = [c for c in cases if c["id"] in wanted]
    args.levels = [int(x) for x in args.levels.split(",")]
    if not set(args.levels) <= set(LEVELS):
        parser.error("--levels must be numbers from 1 to 6")

    if args.export_review:
        count = export_review(load_runs(), load_cases(Path(args.cases)), Path(args.labels))
        print(f"Wrote {count} questions to {args.labels}")
        return

    if args.report:
        labels = read_labels(Path(args.labels))
        runs = load_runs()
        for run in runs:
            run["summary"] = summarize(run["records"], labels)
        print(table(runs))
        if args.detail:
            for run in runs:
                print(detail(run))
        return

    if not args.models:
        parser.error("--models is required unless --report or --export-review is given")
    labels = read_labels(Path(args.labels))
    runs = []
    for spec in args.models:
        print(
            f"\n{args.label}: {spec}"
            + (f"  (judge {args.judge})" if args.judge else "  (no judge: format checks only)")
        )
        run = asyncio.run(run_model(spec, cases, args))
        run["summary"] = summarize(run["records"], labels)
        runs.append(run)
    print()
    print(table(runs))


if __name__ == "__main__":
    main()
