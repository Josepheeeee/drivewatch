"""Check the offline judge, not the live planner's knowledge of individual cases."""

import json
import shutil

import pytest

from eval import harness


def _case(case_id):
    return next(item for item in harness.cases() if item["id"] == case_id)


def _grade(case, answer, evidence=None, tool="reprice_plan"):
    return harness.score(_case(case), {
        "mode": "offline", "answer": answer,
        "trace": [{"tool": tool, "result": answer if evidence is None else evidence}],
    })


def test_baseline_is_complete_and_reproducible():
    baseline = harness.HERE / "baseline"
    result = harness.compare(baseline, baseline)
    assert result["fixed"] == result["regressed"] == []
    assert result["baseline"] == json.loads((baseline / "summary.json").read_text(encoding="utf8"))
    assert len(harness.cases()) == 34
    assert result["baseline"]["checks"]["refusal"]["total"] == 7
    assert result["baseline"]["checks"]["amount_direction"]["total"] == 6


def test_direction_is_bound_to_headroom_not_some_other_amount():
    answer = "季末总支出预测调整至 99,400.00 元，预计结余 600 元"
    assert all(_grade("explicit-quote", answer).values())
    for bad in ("预计超支 600 元", "预计结余 1600 元", "预计结余 600.01 元",
                "预计结余 600 元，预计超支 600 元"):
        checks = _grade("explicit-quote", answer, "调整至99400元，" + bad)
        assert checks["answer/amount_direction"]
        assert not checks["evidence/amount_direction"]
    assert not _grade("explicit-quote", answer, tool="line_summary")["tool_scope"]


def test_numbers_must_belong_to_the_right_lines_and_drives():
    good = "08:00 L01 16.67%，L02 3.57%，差13.10个百分点"
    swapped = "08:00 L02 16.67%，L01 3.57%，差13.10个百分点"
    assert all(_grade("compare-quality", good, tool="metric_history").values())
    assert not all(_grade("compare-quality", swapped, tool="metric_history").values())
    wrong = "[IMP-071] HD-0639\n[MAT-028] HD-0640"
    assert not all(_grade("dual-review", wrong, tool="audit_exceptions").values())


def test_missing_record_cannot_be_claimed_clean():
    message = "没有此硬盘记录，无法判断是否异常。"
    assert _grade("missing-drive", message, tool="drive_cost")["refusal"]
    assert not _grade("missing-drive", message + "暂无异常。", tool="drive_cost")["refusal"]


@pytest.mark.parametrize("fault", ["dropped", "expected", "source", "score"])
def test_invalid_reports_do_not_enter_comparison(tmp_path, fault):
    original = harness.HERE / "baseline"
    copy = tmp_path / "copy"
    shutil.copytree(original, copy)
    file = copy / "results.jsonl"
    rows = [json.loads(line) for line in file.read_text(encoding="utf8").splitlines()]
    if fault == "dropped":
        rows.pop()
    elif fault == "expected":
        rows[0]["expect"] = {}
    elif fault == "source":
        rows[0]["source_sha256"] = "incorrect"
    elif fault == "score":
        rows[0]["passed"] = not rows[0]["passed"]
    file.write_text("".join(harness.dump(row) + "\n" for row in rows), encoding="utf8")
    with pytest.raises(ValueError):
        harness.compare(original, copy)
