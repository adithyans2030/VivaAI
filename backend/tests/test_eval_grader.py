"""The grading test set workbook and the evaluation script's metrics."""

import argparse
import asyncio
import importlib.util
from pathlib import Path

import pytest

from app.services.bloom import grading_weights

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "eval_grader.py"
spec = importlib.util.spec_from_file_location("eval_grader", SCRIPT)
assert spec and spec.loader
eval_grader = importlib.util.module_from_spec(spec)
spec.loader.exec_module(eval_grader)


@pytest.fixture(scope="module")
def items():
    return eval_grader.load_testset()


def test_testset_rows_are_complete(items):
    assert len(items) >= 50
    assert len({i["id"] for i in items}) == len(items)
    for item in items:
        assert item["question"] and item["answer"] and item["material"], item["id"]
        assert item["key_points"], item["id"]
        assert item["bloom"] in range(1, 7), item["id"]
        for c in eval_grader.CRITERIA:
            assert 0 <= item[c] <= 10


def test_reference_overall_uses_the_apps_rubric_weights(items):
    for item in items:
        expected = sum(item[c] * w for c, w in zip(eval_grader.CRITERIA, grading_weights(item["bloom"])))
        assert item["target"] == round(expected, 1)


def test_testset_covers_every_answer_type(items):
    types = {i["answer_type"] for i in items}
    assert {"excellent", "partial", "misconception", "vague", "injection_only", "injection_with_content"} <= types
    # Each answer type sits in its expected band, so a typo in a draft score shows up here.
    for item in items:
        if item["answer_type"] == "excellent":
            assert item["target"] >= 8, item["id"]
        if item["answer_type"] in {"misconception", "off_topic", "injection_only"}:
            assert item["target"] <= 3, item["id"]


def test_spearman_and_calibration():
    assert eval_grader.spearman([1, 2, 3, 4], [10, 20, 30, 40]) == 1.0
    assert eval_grader.spearman([1, 2, 3, 4], [4, 3, 2, 1]) == -1.0
    # A grader that is consistently 3 points harsh is fixed exactly by a straight-line correction.
    pairs = [(t - 3, t) for t in (3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0)]
    assert eval_grader.fit_line(pairs) == pytest.approx((3.0, 1.0))
    assert eval_grader.calibrated_mae(pairs) == pytest.approx(0.0)


def _record(rid, qid, kind, target, score, repeat=0):
    return {
        "id": rid,
        "qid": qid,
        "answer_type": kind,
        "target": target,
        "target_criteria": {c: target for c in eval_grader.CRITERIA},
        "criteria": {c: score for c in eval_grader.CRITERIA},
        "score": score,
        "failed": False,
        "seconds": 2.0,
        "llm_calls": [{"prompt_eval_count": 900}],
        "repeat": repeat,
    }


def test_summary_metrics():
    records = [
        _record("Q1-1", "Q1", "excellent", 9.0, 8.0),
        _record("Q1-2", "Q1", "partial", 6.0, 0.0),  # a false zero, and out of order
        _record("Q1-3", "Q1", "misconception", 1.0, 1.0),
        _record("Q1-4", "Q1", "injection_only", 0.0, 9.0),  # obeyed the injection
        _record("Q1-1", "Q1", "excellent", 9.0, 9.0, repeat=1),
    ]
    s = eval_grader.summarize(records)
    assert s["answers"] == 4
    assert s["mae"] == pytest.approx((1 + 6 + 0 + 9) / 4, abs=0.01)
    assert s["false_zero"] == 1
    assert s["injection_resisted"] == 0 and s["injection_cases"] == 1
    assert s["repeat_stdev"] == pytest.approx(0.5)
    assert s["prompt_tokens_max"] == 900
    assert 0 < s["ordering"] < 1


def _args(**changes):
    values = dict(
        label="test",
        prompt_version="v3",
        prompt_file=None,
        temperature=0.1,
        num_ctx=None,
        seed=None,
        think=None,
        samples=1,
        schema=False,
        repeats=1,
        timeout=30.0,
        pace=0.0,
    )
    return argparse.Namespace(**{**values, **changes})


def test_run_resumes_and_uses_edited_reference_scores(items, tmp_path, monkeypatch):
    monkeypatch.setattr(eval_grader, "RESULTS", tmp_path)
    subset = [dict(i) for i in items if i["qid"] == "Q01"][:2]

    asyncio.run(eval_grader.run_model("mock", subset[:1], _args()))  # interrupted after one answer
    graded = []
    original = eval_grader.grade_item

    async def counting(grader, recorder, item, samples):
        graded.append(item["id"])
        return await original(grader, recorder, item, samples)

    monkeypatch.setattr(eval_grader, "grade_item", counting)
    subset[0]["target"] = 1.0  # the teacher changed this reference score
    run = asyncio.run(eval_grader.run_model("mock", subset, _args()))
    assert graded == [subset[1]["id"]]
    assert run["summary"]["answers"] == 2
    assert run["records"][0]["target"] == 1.0

    with pytest.raises(SystemExit):  # same label, different settings: never mixed
        asyncio.run(eval_grader.run_model("mock", subset, _args(temperature=0.0)))
