"""User-facing planner regressions for one-turn, explicit scope selection."""

import asyncio

import pytest
from langchain_core.messages import HumanMessage, ToolMessage

from react_agent.context import Context
from react_agent.graph import investigate
from react_agent.planner import offline, prepare
from react_agent.state import State


def ask(role, question, **kwargs):
    return asyncio.run(investigate(role, question, Context(**kwargs)))


@pytest.mark.parametrize(
    "question,price,count",
    [
        ("40元320块", 40, 320),
        ("单盘均价 41.87 元，尚需拆检 320 块", 41.87, 320),
        ("单价为４０元，剩余０块", 40, 0),
        ("每块30元，剩余1,200块", 30, 1200),
        ("剩余量 315，单价 62.15", 62.15, 315),
        ("按单盘成本 50 元测算本季预算", 50, 19),
        ("还剩 123 块", 49, 123),
        ("2026年第二季度预算", 49, 19),
    ],
)
def test_explicit_parameters_precede_view_in_both_modes(question, price, count):
    for model in ("", "local-model"):
        view = Context(model=model, price=49, remaining=19)
        actual, error = prepare("audit", question, view)
        assert not error
        assert (actual.price, actual.remaining, actual.model) == (price, count, model)
        assert (view.price, view.remaining) == (49, 19)


@pytest.mark.parametrize(
    "role,question",
    [
        ("monitor", "查看L03质量"),
        ("monitor", "L01 和 L09 设备利用率"),
        ("monitor", "昨天L02成本"),
        ("monitor", "2025-05-29 质量变化"),
        ("monitor", "明天的产量"),
        ("monitor", "下个月的完成率"),
        ("monitor", "2026-05-28质量"),
        ("monitor", "L01 08:10 不良率"),
        ("audit", "2025Q2预算"),
        ("audit", "上季度预算"),
        ("audit", "单盘-40元"),
        ("audit", "按29.99元试算"),
        ("audit", "91元320块"),
        ("audit", "40.003元"),
        ("audit", "剩余 1201 块"),
        ("audit", "还剩 1.5 块"),
        ("audit", "按40元或45元测算"),
        ("audit", "40、45元的季度预算"),
        ("audit", "预算按300块和400块比较"),
        ("audit", "成本四十元"),
        ("audit", "复核HD-0639和0640"),
        ("audit", "HD-0640和未来预算"),
        ("audit", "复核HD-1、HD-2、HD-3、HD-4、HD-5"),
        ("audit", "材料费按40元"),
        ("audit", "L02本季预算"),
    ],
)
def test_unavailable_or_ambiguous_question_fails_before_model(role, question):
    ctx = Context(model="must-not-run")
    actual, error = prepare(role, question, ctx)
    assert (
        actual == ctx
        and error
        and any(term in error for term in ("不支持", "无法", "请"))
    )


def test_rule_branch_uses_tool_artifact_not_localized_text():
    state = State(
        messages=[
            HumanMessage(content="晨会简报"),
            ToolMessage(
                content="0 条活动告警",
                name="line_summary",
                tool_call_id="a",
                artifact={"has_alerts": True},
            ),
        ]
    )
    assert offline("monitor", state).tool_calls[0]["name"] == "inspect_alerts"
    state.messages[-1] = ToolMessage(
        content="alerts: none",
        name="line_summary",
        tool_call_id="b",
        artifact={"has_alerts": False},
    )
    assert not offline("monitor", state).tool_calls


def test_scenario_reversal_in_answer_and_tool_result():
    result = ask(
        "audit", "如果单盘成本改为40元，剩余320块，会超支吗？", price=45, remaining=290
    )
    assert "预计结余 600.00 元" in result["answer"]
    assert any(
        "99,400.00" in x["result"] and "剩余 320 块" in x["result"]
        for x in result["trace"]
    )


def test_double_line_history_and_percentage_points():
    result = ask("monitor", "比较L01/L02 的不良率和设备利用率历史", line="L02")
    reports = [t["result"] for t in result["trace"] if t["tool"] == "metric_history"]
    assert len(reports) == 2
    assert (
        "L01 16.67%" in reports[0]
        and "L02 3.57%" in reports[0]
        and "13.10 个百分点" in reports[0]
    )
    assert "设备利用率" in reports[1] and "55.06%" in reports[1]
    assert all("06:10" in r and "08:00" in r for r in reports)


def test_four_drives_preserve_keys_and_deduplicate_aliases():
    result = ask("audit", "复核 HD-0639/JC-0640、HD-0638、HD-0637 及 MAT-028")
    trace = result["trace"]
    info = [r["result"] for r in trace if r["tool"] == "drive_cost"]
    checks = [r["result"] for r in trace if r["tool"] == "audit_exceptions"]
    assert len(info) == len(checks) == 4
    assert all(
        any(f"HD-{k:04d}" in text and f"JC-{k:04d}" in text for text in info)
        for k in range(637, 641)
    )
    assert any(
        "HD-0639" in text and "MAT-028" in text and "IMP-071" not in text
        for text in checks
    )
    assert any(
        "HD-0640" in text and "IMP-071" in text and "MAT-028" not in text
        for text in checks
    )


def test_missing_record_never_implies_clean_audit():
    result = ask("audit", "请复核 HD-2000")
    assert "没有此硬盘记录" in result["answer"]
    assert "暂无异常" not in result["answer"]


def test_one_line_query_overrides_page_and_preserves_timestamp():
    view = Context(tick=1, line="L02")
    assert prepare("monitor", "2026年5月29日 08:10 1号线设备利用率", view) == (
        Context(tick=1, line="L01"),
        None,
    )
    result = ask("monitor", "核实L01质量波动", line="L02", tick=1)
    assert (
        "L01" in result["answer"]
        and "L02" not in result["answer"]
        and "08:10" in result["answer"]
    )


def test_combined_ratio_uses_total_counts_not_mean_of_line_ratios():
    result = ask("monitor", "两条产线合起来的不良率趋势怎样？", line="L01")
    assert result["scope"]["line"] == "ALL"
    history = next(
        r["result"] for r in result["trace"] if r["tool"] == "metric_history"
    )
    assert "10.94%" in history and "个百分点" not in history


def test_existing_overrun_cannot_give_negative_capacity(monkeypatch):
    from react_agent import tools

    monkeypatch.setattr(
        tools, "_audit", lambda: {"balance": -40, "price": 45, "remaining": 10}
    )
    result = tools.budget_capacity.invoke({})
    assert "已超支 40.00 元" in result and "最多可拆 0 块" in result


def test_pending_only_drive_is_still_reviewable(monkeypatch):
    from react_agent import tools

    raw = {
        "records": [],
        "findings": [
            {
                "drive": "HD-9000",
                "id": "P-1",
                "title": "关联工单不存在",
                "reason": "无法核算",
                "action": "核对原始工单",
            }
        ],
    }
    monkeypatch.setattr(tools, "_audit", lambda: raw)
    assert "关联工单不存在" in tools.audit_exceptions.invoke({"drive_id": "HD-9000"})
    assert "没有此硬盘记录" in tools.audit_exceptions.invoke({"drive_id": "HD-9001"})


def test_listed_drives_not_confused_with_remaining_quantity():
    result = ask("audit", "查询这三块盘的费用 HD-0638、HD-0639、HD-0640")
    assert len([x for x in result["trace"] if x["tool"] == "drive_cost"]) == 3
    assert result["scope"]["remaining"] == 320
    assert ask("audit", "查询这三块盘的费用 HD-0638、HD-0639")["status"] == "clarify"
