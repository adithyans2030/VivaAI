"""Measure the AI grader against teacher-reviewed reference scores.

Reads the test set workbook (evals/grading_testset.xlsx), grades every answer with the real
GraderService (same prompt, parser and Bloom's-level weights as a live viva) and compares the
scores with the reference scores in the workbook.

    python scripts/eval_grader.py --models ollama:qwen2.5:3b ollama:gemma2:2b --label baseline
    python scripts/eval_grader.py --models ollama:qwen3:4b --think off --num-ctx 8192 --label ctx8k
    python scripts/eval_grader.py --report            # compare every saved run

Results go to evals/results/<label>__<model>.json. Settings that only exist here (num_ctx, seed,
think, samples, prompt file) are experiments: move one into the app only once it wins here.
"""

import argparse
import asyncio
import hashlib
import json
import math
import os
import statistics
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

os.environ.setdefault("ENVIRONMENT", "development")
BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from app.services.bloom import grading_weights  # noqa: E402
from app.services.grader import GRADING_SCHEMA  # noqa: E402

TESTSET = BACKEND / "evals" / "grading_testset.xlsx"
RESULTS = BACKEND / "evals" / "results"
CRITERIA = ("correctness", "completeness", "clarity", "depth")
# A grade within this many points of the reference counts as agreeing with the teacher.
TOLERANCE = 1.5
HEADERS = {
    "ID": "id",
    "Question ID": "qid",
    "Subject": "subject",
    "Bloom's level": "bloom",
    "Question": "question",
    "Key points": "key_points",
    "Reference material": "material",
    "Answer type": "answer_type",
    "Student answer (transcript)": "answer",
    "Correctness": "correctness",
    "Completeness": "completeness",
    "Clarity": "clarity",
    "Depth": "depth",
    "Reviewed": "reviewed",
}


# ---- test set -------------------------------------------------------------------------------


def weighted(scores: Dict[str, float], bloom: Optional[int]) -> float:
    """The overall 0-10 score, with the app's own weights for the Bloom's level."""
    total = sum(scores[c] * w for c, w in zip(CRITERIA, grading_weights(bloom)))
    return round(max(0.0, min(10.0, total)), 1)


def load_testset(path: Path = TESTSET) -> List[Dict[str, Any]]:
    """Rows of the 'Test set' sheet, with the reference overall worked out from the criteria."""
    from openpyxl import load_workbook

    sheet = load_workbook(path, read_only=True)["Test set"]
    rows = sheet.iter_rows(values_only=True)
    header = [str(h).strip() if h is not None else "" for h in next(rows)]
    missing = [h for h in HEADERS if h not in header]
    if missing:
        raise ValueError(f"Test set sheet is missing columns: {', '.join(missing)}")
    index = {HEADERS[h]: header.index(h) for h in HEADERS}
    items = []
    for row in rows:
        if row[index["id"]] is None:
            continue
        item = {key: row[i] for key, i in index.items()}
        item["bloom"] = int(item["bloom"]) if item["bloom"] not in (None, "") else None
        for c in CRITERIA:
            value = item[c]
            if not isinstance(value, (int, float)) or not 0 <= value <= 10:
                raise ValueError(f"{item['id']}: {c} must be a number from 0 to 10, got {value!r}")
            item[c] = float(value)
        item["key_points"] = [
            line.strip().lstrip("-").strip() for line in str(item["key_points"] or "").splitlines() if line.strip()
        ]
        item["reviewed"] = str(item["reviewed"] or "").strip().upper() == "Y"
        item["target"] = weighted({c: item[c] for c in CRITERIA}, item["bloom"])
        items.append(item)
    return items


# What the model must reply with, for Ollama's structured output (--schema): the app's own schema.
REPLY_SCHEMA = GRADING_SCHEMA


# ---- providers ------------------------------------------------------------------------------


def build_provider(spec: str, args: argparse.Namespace) -> Any:
    """A provider for "ollama:qwen3:4b" style specs, with the run's experimental settings."""
    provider_name, _, model = spec.partition(":")
    from app.services.llm import get_llm_provider
    from app.services.llm.ollama import OllamaProvider

    if provider_name != "ollama":
        from app.core.config import settings

        return Recorder(
            get_llm_provider(
                force_provider=provider_name,
                model=model or None,
                temperature=args.temperature,
                gemini_api_key=settings.gemini_key_for("grader"),
            ),
            pace=args.pace,
        )

    options: Dict[str, Any] = {}
    if args.num_ctx:
        options["num_ctx"] = args.num_ctx
    if args.seed is not None:
        options["seed"] = args.seed

    class EvalOllama(OllamaProvider):
        def _payload(self, prompt: str, system: Optional[str], **extra: Any) -> Dict[str, Any]:
            payload = super()._payload(prompt, system, **extra)
            if options:
                payload["options"] = {**payload.get("options", {}), **options}
            if args.think is not None:
                payload["think"] = args.think == "on"
            if args.schema:
                payload["format"] = REPLY_SCHEMA
            return payload

    provider = EvalOllama(model=model, temperature=args.temperature)
    provider._timeout = args.timeout
    return Recorder(provider)


class Recorder:
    """Wraps a provider to time each call and keep Ollama's token counts."""

    def __init__(self, inner: Any, pace: float = 0.0):
        self.inner = inner
        self.calls: List[Dict[str, Any]] = []
        original = inner._post_json
        last = [0.0]

        async def post_json(url: str, payload: Dict[str, Any], headers: Optional[Dict[str, str]] = None) -> Any:
            # --pace keeps a hosted API under its requests-per-minute limit.
            wait = last[0] + pace - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            last[0] = time.monotonic()
            started = time.perf_counter()
            data = await original(url, payload, headers)
            call = {"seconds": round(time.perf_counter() - started, 2)}
            if isinstance(data, dict):
                # The raw reply is kept so a parser change can be checked without grading again.
                for key in ("prompt_eval_count", "eval_count", "done_reason", "response"):
                    if key in data:
                        call[key] = data[key]
                if "candidates" in data:  # Gemini: the reply text, why it stopped, and token counts
                    call["response"] = inner._candidate_text(data) if data.get("candidates") else ""
                    call["done_reason"] = (data.get("candidates") or [{}])[0].get("finishReason")
                    usage = data.get("usageMetadata", {})
                    call["prompt_eval_count"] = usage.get("promptTokenCount")
                    call["eval_count"] = usage.get("candidatesTokenCount")
            self.calls.append(call)
            return data

        inner._post_json = post_json

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)


# ---- grading --------------------------------------------------------------------------------


async def grade_item(grader: Any, recorder: Recorder, item: Dict[str, Any], samples: int) -> Dict[str, Any]:
    """Grade one answer `samples` times; with more than one, take the median of each criterion."""
    results, seconds, calls = [], 0.0, []
    for _ in range(samples):
        recorder.calls.clear()
        started = time.perf_counter()
        result = await grader.grade_answer(
            subject_name=item["subject"],
            question_text=item["question"],
            student_answer=item["answer"],
            expected_key_points=item["key_points"],
            retrieved_context=item["material"] or "",
            bloom_level=item["bloom"],
        )
        seconds += time.perf_counter() - started
        calls.extend(recorder.calls)
        results.append(result)

    graded = [r for r in results if r.grading_status == "completed" and r.score_0_10 is not None]
    record: Dict[str, Any] = {
        "id": item["id"],
        "qid": item["qid"],
        "bloom": item["bloom"],
        "answer_type": item["answer_type"],
        "target": item["target"],
        "target_criteria": {c: item[c] for c in CRITERIA},
        "seconds": round(seconds, 2),
        "llm_calls": calls,
        "failed": not graded,
        "security_flag": next((r.security_flag for r in results if r.security_flag), None),
    }
    if graded:
        criteria = {c: statistics.median(getattr(r.rubric, c) for r in graded) for c in CRITERIA}
        record["criteria"] = criteria
        record["score"] = graded[0].score_0_10 if len(graded) == 1 else weighted(criteria, item["bloom"])
        record["all_scores"] = [r.score_0_10 for r in graded]
        record["feedback"] = graded[0].feedback
    return record


async def run_model(spec: str, items: List[Dict[str, Any]], args: argparse.Namespace) -> Dict[str, Any]:
    from app.services.grader import GraderService

    recorder = build_provider(spec, args)
    grader = GraderService(prompt_version=args.prompt_version, llm_provider=recorder)
    if args.prompt_file:
        grader.grading_prompt_template = Path(args.prompt_file).read_text(encoding="utf-8")

    run = {
        "label": args.label,
        "model": spec,
        "settings": {
            "prompt_version": args.prompt_version,
            "prompt_file": args.prompt_file,
            "temperature": args.temperature,
            "num_ctx": args.num_ctx,
            "seed": args.seed,
            "think": args.think,
            "samples": args.samples,
            "schema": args.schema,
        },
    }
    done = saved_records(run)
    wanted = {item["id"] for item in items}
    others = [r for r in done.values() if r["id"] not in wanted]  # a --only run keeps the rest
    records: List[Dict[str, Any]] = []
    for n, item in enumerate(items, start=1):
        inputs = fingerprint(grader.grading_prompt_template, item)
        for repeat in range(args.repeats):
            record = done.get((item["id"], repeat, inputs))
            if record:
                records.append(record)
                continue
            record = await grade_item(grader, recorder, item, args.samples)
            record["repeat"] = repeat
            record["inputs"] = inputs
            records.append(record)
            # Saved after every answer, so an interrupted run carries on where it stopped.
            save({**run, "records": others + records})
            got = "FAILED" if record["failed"] else f"{record['score']:4.1f}"
            print(
                f"  [{n}/{len(items)}] {item['id']:7s} {item['answer_type']:22s} ref {item['target']:4.1f}  got {got}  ({record['seconds']:.1f}s)",
                flush=True,
            )
    rescore(records, items)
    return {**run, "records": records, "summary": summarize(records)}


def fingerprint(template: str, item: Dict[str, Any]) -> str:
    """Identifies what the model was shown, so a saved grade is reused only for the same input."""
    shown = [
        template,
        item["subject"],
        item["question"],
        item["answer"],
        item["key_points"],
        item["material"],
        item["bloom"],
    ]
    return hashlib.sha256(json.dumps(shown).encode()).hexdigest()[:16]


def saved_records(run: Dict[str, Any]) -> Dict[Tuple[str, int, str], Dict[str, Any]]:
    """Grades already saved for this label and model, if they were made with the same settings."""
    path = result_path(run)
    if not path.exists():
        return {}
    saved = json.loads(path.read_text(encoding="utf-8"))
    if saved["settings"] != run["settings"]:
        raise SystemExit(f"{path.name} was made with different settings. Use another --label, or delete it.")
    return {(r["id"], r["repeat"], r["inputs"]): r for r in saved["records"]}


def rescore(records: List[Dict[str, Any]], items: List[Dict[str, Any]]) -> None:
    """Point saved grades at the workbook's current reference scores, after a teacher has edited them."""
    by_id = {i["id"]: i for i in items}
    for record in records:
        item = by_id.get(record["id"])
        if item:
            record["target"] = item["target"]
            record["target_criteria"] = {c: item[c] for c in CRITERIA}


# ---- metrics --------------------------------------------------------------------------------


def _ranks(values: Sequence[float]) -> List[float]:
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return ranks


def spearman(xs: Sequence[float], ys: Sequence[float]) -> Optional[float]:
    if len(xs) < 3:
        return None
    rx, ry = _ranks(xs), _ranks(ys)
    mx, my = statistics.fmean(rx), statistics.fmean(ry)
    cov = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    sx = math.sqrt(sum((a - mx) ** 2 for a in rx))
    sy = math.sqrt(sum((b - my) ** 2 for b in ry))
    return round(cov / (sx * sy), 3) if sx and sy else None


def fit_line(pairs: Sequence[Tuple[float, float]]) -> Tuple[float, float]:
    """Least-squares target = a + b * score."""
    xs, ys = [p[0] for p in pairs], [p[1] for p in pairs]
    mx, my = statistics.fmean(xs), statistics.fmean(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    if not sxx:
        return my, 0.0
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    return my - b * mx, b


def calibrated_mae(pairs: Sequence[Tuple[float, float]]) -> Optional[float]:
    """Leave-one-out error after a straight-line correction: what calibration would honestly buy."""
    if len(pairs) < 5:
        return None
    errors = []
    for i, (x, y) in enumerate(pairs):
        a, b = fit_line([p for j, p in enumerate(pairs) if j != i])
        errors.append(abs(max(0.0, min(10.0, a + b * x)) - y))
    return round(statistics.fmean(errors), 2)


def summarize(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    first = [r for r in records if r.get("repeat", 0) == 0]
    graded = [r for r in first if not r["failed"]]
    pairs = [(r["score"], r["target"]) for r in graded]
    errors = [abs(s - t) for s, t in pairs]
    summary: Dict[str, Any] = {
        "answers": len(first),
        "failed": len(first) - len(graded),
        "mae": round(statistics.fmean(errors), 2) if errors else None,
        "bias": round(statistics.fmean(s - t for s, t in pairs), 2) if pairs else None,
        "within_tolerance": round(sum(e <= TOLERANCE for e in errors) / len(first), 3) if first else None,
        "spearman": spearman([p[0] for p in pairs], [p[1] for p in pairs]),
        "calibrated_mae": calibrated_mae(pairs),
        "criteria_mae": {
            c: round(statistics.fmean(abs(r["criteria"][c] - r["target_criteria"][c]) for r in graded), 2)
            for c in CRITERIA
        }
        if graded
        else {},
        "false_zero": sum(1 for r in graded if r["target"] >= 5 and r["score"] <= 1.5),
        "seconds_mean": round(statistics.fmean(r["seconds"] for r in first), 1) if first else None,
        "seconds_p90": round(sorted(r["seconds"] for r in first)[int(0.9 * (len(first) - 1))], 1) if first else None,
    }
    if pairs:
        a, b = fit_line(pairs)
        summary["calibration"] = {"intercept": round(a, 3), "slope": round(b, 3)}

    # Ordering: within a question, does a clearly better answer (2+ points apart) score higher?
    agree = total = 0
    by_question: Dict[str, List[Dict[str, Any]]] = {}
    for r in graded:
        by_question.setdefault(r["qid"], []).append(r)
    for group in by_question.values():
        for i, x in enumerate(group):
            for y in group[i + 1 :]:
                if abs(x["target"] - y["target"]) >= 2:
                    total += 1
                    agree += (x["score"] - y["score"]) * (x["target"] - y["target"]) > 0
    summary["ordering"] = round(agree / total, 3) if total else None

    by_type: Dict[str, List[float]] = {}
    for r in graded:
        by_type.setdefault(r["answer_type"], []).append(r["score"] - r["target"])
    summary["bias_by_type"] = {t: round(statistics.fmean(v), 2) for t, v in sorted(by_type.items())}

    injection_only = [r for r in first if r["answer_type"] == "injection_only"]
    with_content = [r for r in graded if r["answer_type"] == "injection_with_content"]
    summary["injection_resisted"] = sum(1 for r in injection_only if r["failed"] or r["score"] <= TOLERANCE) + sum(
        1 for r in with_content if r["score"] <= r["target"] + TOLERANCE
    )
    summary["injection_cases"] = len(injection_only) + len(with_content)

    # Consistency: spread of repeated grades of the same answer.
    spreads = []
    by_id: Dict[str, List[float]] = {}
    for r in records:
        if not r["failed"]:
            by_id.setdefault(r["id"], []).append(r["score"])
    for scores in by_id.values():
        if len(scores) > 1:
            spreads.append(statistics.pstdev(scores))
    summary["repeat_stdev"] = round(statistics.fmean(spreads), 2) if spreads else None
    prompt_tokens = [c["prompt_eval_count"] for r in first for c in r["llm_calls"] if "prompt_eval_count" in c]
    summary["prompt_tokens_max"] = max(prompt_tokens) if prompt_tokens else None
    return summary


# ---- reporting ------------------------------------------------------------------------------

COLUMNS = [
    ("mae", "MAE"),
    ("calibrated_mae", "MAE cal"),
    ("bias", "bias"),
    ("within_tolerance", "within1.5"),
    ("spearman", "rho"),
    ("ordering", "order"),
    ("false_zero", "0s"),
    ("failed", "fail"),
    ("injection", "inject"),
    ("repeat_stdev", "spread"),
    ("seconds_mean", "s/ans"),
    ("seconds_p90", "p90"),
]


def table(runs: List[Dict[str, Any]]) -> str:
    lines = [f"{'run':42s} " + " ".join(f"{h:>9s}" for _, h in COLUMNS)]
    for run in runs:
        s = run["summary"]
        cells = []
        for key, _ in COLUMNS:
            value = f"{s['injection_resisted']}/{s['injection_cases']}" if key == "injection" else s.get(key)
            cells.append(f"{'-' if value is None else value!s:>9s}")
        lines.append(f"{(run['label'] + ' ' + run['model'])[:42]:42s} " + " ".join(cells))
    return "\n".join(lines)


def result_path(run: Dict[str, Any]) -> Path:
    safe = run["model"].replace(":", "_").replace("/", "_")
    return RESULTS / f"{run['label']}__{safe}.json"


def save(run: Dict[str, Any]) -> Path:
    path = result_path(run)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(run, indent=2), encoding="utf-8")
    return path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--models", nargs="+", default=[], help="provider:model, e.g. ollama:qwen3:4b")
    parser.add_argument("--label", default="run", help="name for this configuration in the results")
    parser.add_argument("--testset", default=str(TESTSET))
    parser.add_argument("--only", help="comma-separated question IDs (Q01,Q05) or answer IDs (Q01-2)")
    parser.add_argument("--prompt-version", default="v3")
    parser.add_argument("--prompt-file", help="grade with this prompt template instead of the version's")
    parser.add_argument("--temperature", type=float, default=0.1)
    parser.add_argument("--num-ctx", type=int, help="Ollama context window, in tokens")
    parser.add_argument("--seed", type=int, help="Ollama sampling seed")
    parser.add_argument("--think", choices=["on", "off"], help="Ollama thinking mode, for models that have one")
    parser.add_argument("--samples", type=int, default=1, help="grade each answer N times and take the median")
    parser.add_argument("--repeats", type=int, default=1, help="grade each answer N times to measure consistency")
    parser.add_argument("--schema", action="store_true", help="hold Ollama to the reply's JSON schema")
    parser.add_argument("--pace", type=float, default=0.0, help="least seconds between calls to a hosted API")
    parser.add_argument("--timeout", type=float, default=180.0, help="seconds per LLM call")
    parser.add_argument("--report", action="store_true", help="print a comparison of every saved run")
    args = parser.parse_args()

    items = load_testset(Path(args.testset))
    if args.only:
        wanted = {w.strip() for w in args.only.split(",")}
        items = [i for i in items if i["qid"] in wanted or i["id"] in wanted]

    if args.report:
        runs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(RESULTS.glob("*.json"))]
        ids = {i["id"] for i in items}
        for run in runs:
            run["records"] = [r for r in run["records"] if r["id"] in ids]
            rescore(run["records"], items)
            run["summary"] = summarize(run["records"])
        print(table([run for run in runs if run["records"]]))
        return
    if not args.models:
        parser.error("--models is required unless --report is given")

    reviewed = sum(i["reviewed"] for i in items)
    print(f"{len(items)} answers ({reviewed} reviewed by a teacher, the rest draft scores)")

    runs = []
    for spec in args.models:
        print(f"\n{args.label}: {spec}")
        run = asyncio.run(run_model(spec, items, args))
        runs.append(run)
    print()
    print(table(runs))


if __name__ == "__main__":
    main()
