"""Run the real graph on the shipped pilot. Only the model boundary is scripted."""

import asyncio
import importlib.util
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, ToolMessage

from processlab.server import create_app
from react_agent import graph
from react_agent.context import Context

ROOT = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location("bench_reads", ROOT / "scripts/bench_reads.py")
assert _SPEC and _SPEC.loader
bench_reads = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(bench_reads)

DATA = ROOT / "data"
FABRICATED = "模型自述的错误金额 999999.99"


def _call(name: str, key: str = "a", **args) -> dict:
    return {"id": key, "name": name, "args": args}


@pytest.fixture
def pilot(monkeypatch):
    monkeypatch.setenv("DRIVEWATCH_LEDGER_DIR", str(DATA / "large-ledger"))
    monkeypatch.setenv("DRIVEWATCH_REFERRALS", str(DATA / "large-referrals.csv"))
    monkeypatch.delenv("DRIVEWATCH_MONITOR_DIR", raising=False)
    monkeypatch.setenv("PROCESS_ALLOW_EXTERNAL_MODEL", "1")
    for key in ("LANGCHAIN_TRACING_V2", "LANGSMITH_TRACING", "LANGCHAIN_TRACING"):
        monkeypatch.setenv(key, "false")

    def run(question, *calls, role="audit", error=None):
        model = Mock()
        replies = [
            AIMessage(content="", tool_calls=list(calls)),
            AIMessage(content=FABRICATED),
        ]
        invoke = AsyncMock(side_effect=error or replies)
        model.bind_tools.return_value.ainvoke = invoke
        model.http_async_client.aclose = AsyncMock()
        load = Mock(return_value=model)
        monkeypatch.setattr(graph, "load_chat_model", load)
        result = asyncio.run(graph.investigate(role, question, Context(model="scripted")))
        assert result["status"] == "answered" and FABRICATED not in result["answer"]
        assert load.call_count == invoke.await_count == model.http_async_client.aclose.await_count
        return result, invoke

    return run


@pytest.mark.parametrize("flag", [None, "", "0", " false ", "on"])
def test_external_defaults_to_rules_even_with_model_configured(pilot, monkeypatch, flag):
    if flag is None:
        monkeypatch.delenv("PROCESS_ALLOW_EXTERNAL_MODEL")
    else:
        monkeypatch.setenv("PROCESS_ALLOW_EXTERNAL_MODEL", flag)
    result, invoke = pilot("复核 HD-3588 的费用")
    invoke.assert_not_awaited()
    assert result["mode"] == "offline" and result["fallback"] is None
    assert "IMP-871" in result["answer"] and "JC-7588" in result["answer"]
    assert {e["path"] for e in result["attempts"]} == {"offline"}


def test_direct_graph_also_respects_external_default(pilot, monkeypatch):
    monkeypatch.delenv("PROCESS_ALLOW_EXTERNAL_MODEL")
    load = Mock(side_effect=AssertionError("unexpected model access"))
    monkeypatch.setattr(graph, "load_chat_model", load)
    result = asyncio.run(graph.monitor_graph.ainvoke(
        {"messages": [("user", "当前窗口告警")]}, context=Context(model="scripted")
    ))
    load.assert_not_called()
    assert "活动告警" in result["messages"][-1].content


@pytest.mark.parametrize("flag", ["1", " TRUE ", "Yes"])
def test_pilot_model_resolves_job_and_publishes_only_tool_evidence(pilot, monkeypatch, flag):
    monkeypatch.setenv("PROCESS_ALLOW_EXTERNAL_MODEL", flag)
    result, invoke = pilot("查询 JC-5001 的费用", _call("drive_cost", drive_id="HD-1001"))
    assert result["mode"] == "model" and result["fallback"] is None
    assert invoke.await_count == 2
    observation = invoke.await_args_list[-1].args[0][-1]
    assert isinstance(observation, ToolMessage) and observation.tool_call_id == "a"
    assert result["answer"] == observation.content == result["trace"][0]["result"]
    assert "JC-5001" in result["answer"] and "31.60" in result["answer"]


def test_pilot_entity_mismatch_keeps_attempt_but_excludes_wrong_evidence(pilot):
    result, _ = pilot(
        "复核 HD-3588 的凭证",
        _call("drive_cost", drive_id="HD-3588"),
        _call("audit_exceptions", "b", drive_id="HD-3627"),
    )
    assert result["fallback"] == "entity_mismatch" and result["mode"] == "offline"
    assert "IMP-871" in result["answer"] and "MAT-872" not in result["answer"]
    assert {step["args"]["drive_id"] for step in result["trace"]} == {"HD-3588"}
    assert {e["path"] for e in result["attempts"]} == {"model", "offline"}


@pytest.mark.parametrize(
    "calls,reason",
    [
        ([_call("budget_status")], "missing_budget"),
        ([_call("budget_status"), _call("reprice_plan")], "call_id_collision"),
        ([_call("budget_status", str(i)) for i in range(9)], "tool_limit"),
        ([_call("budget_status", str(i)) for i in range(3)], "repeated_observation"),
        ([_call("line_summary")], "missing_evidence"),
        ([
            _call("budget_status"), _call("reprice_plan", "b"),
            _call("drive_cost", "c", drive_id="HD-3588"),
        ], "entity_mismatch"),
    ],
)
def test_pilot_guardrails_fall_back_with_same_scenario(pilot, calls, reason):
    result, _ = pilot("单盘均价40.27元，剩余320块，预算够吗", *calls)
    assert result["fallback"] == reason and result["mode"] == "offline"
    assert result["scope"]["price"] == 40.27 and "1,000.87" in result["answer"]
    assert all(step["tool"] != "line_summary" for step in result["trace"])


def test_pilot_model_failure_recovers_without_leaking_error(pilot):
    result, _ = pilot("季度预算", error=ConnectionError("private detail"))
    assert result["fallback"] == "ConnectionError" and result["mode"] == "offline"
    assert "private detail" not in str(result) and "156,000.00" in result["answer"]


@pytest.mark.parametrize(
    "calls,reason",
    [
        ([_call("trace_drive_images", drive_id="HD-0002", keyword="E02")], None),
        ([_call("trace_drive_images", drive_id="HD-0001", keyword="E02")], "image_scope_mismatch"),
        ([_call("trace_drive_images", drive_id="HD-0002")], "image_scope_mismatch"),
        ([_call("trace_drive_images", drive_id="HD-0002", keyword="E02", date_window_days=2)], "image_scope_mismatch"),
        ([_call("line_summary")], "image_scope_mismatch"),
    ],
)
def test_pilot_image_trace_requires_matching_evidence(pilot, calls, reason):
    result, _ = pilot("查图 HD-0002 关键词 E02", *calls, role="monitor")
    assert result["fallback"] == reason
    assert result["mode"] == ("offline" if reason else "model")
    assert [row["tool"] for row in result["trace"]] == ["trace_drive_images"]
    assert "match_stage=fuzzy" in result["answer"] and "HD-0001" not in result["answer"]
    if reason and calls[0]["name"] == "trace_drive_images":
        assert result["attempts"][0]["status"] == "rejected"


def test_pilot_monitor_guardrails(pilot):
    result, _ = pilot("当前窗口告警", _call("line_summary"), role="monitor")
    assert result["fallback"] == "missing_alerts"
    assert "inspect_alerts" in {row["tool"] for row in result["trace"]}
    result, _ = pilot("晨会简报", _call("trace_drive_images"), role="monitor")
    assert result["fallback"] == "image_scope_mismatch"
    assert "trace_drive_images" not in {row["tool"] for row in result["trace"]}


def test_dashboard_mode_tracks_opt_in_across_cache_hits(pilot, monkeypatch, tmp_path):
    monkeypatch.setenv("PROCESS_MODEL", "scripted")
    with TestClient(create_app(tmp_path / "pilot.db")) as client:
        for flag, mode in (("0", "offline"), ("0", "offline"), ("1", "model"), ("0", "offline")):
            monkeypatch.setenv("PROCESS_ALLOW_EXTERNAL_MODEL", flag)
            assert client.get("/api/dashboard").raise_for_status().json()["mode"] == mode


def test_ablation_measures_real_wal_reviews_and_cache_behavior():
    run = bench_reads.run_ablation(rounds=2)
    assert run["synthetic"] is True and run["errors"] == 0
    for name in ("cold_uncached", "warm_cached", "mixed_rw"):
        phase = run[name]
        assert phase["requests"] == run["clients"] * run["rounds"]
        assert phase["cache_hits"] + phase["cache_misses"] == phase["requests"]
        assert 0 < phase["p50_ms"] <= phase["p95_ms"] <= phase["p99_ms"]
    assert run["cold_uncached"]["cache_hits"] == run["warm_cached"]["cache_misses"] == 0
    mixed = run["mixed_rw"]
    assert mixed["journal_mode"] == "wal"
    assert mixed["write_success"] == mixed["conflicts_409"] == run["rounds"]
