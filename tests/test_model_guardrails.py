"""Script only the model boundary. The graph, tool execution and recovery are real."""

import asyncio
from unittest.mock import AsyncMock, Mock

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from react_agent import graph
from react_agent.context import Context

FABRICATION = "模拟模型声称费用为 9,999.99 元。"


@pytest.fixture
def run_audit(monkeypatch):
    for key in (
        "DRIVEWATCH_MONITOR_DIR",
        "DRIVEWATCH_LEDGER_DIR",
        "DRIVEWATCH_REFERRALS",
    ):
        monkeypatch.delenv(key, raising=False)
    for key in ("LANGCHAIN_TRACING_V2", "LANGCHAIN_TRACING", "LANGSMITH_TRACING"):
        monkeypatch.setenv(key, "false")

    def run(question, calls):
        # Distinct call IDs ensure repetition is detected from observations, not ID reuse.
        replies = [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": f"script-{index}",
                        "name": tool,
                        "args": {"drive_id": drive},
                    }
                ],
            )
            for index, (tool, drive) in enumerate(calls)
        ]
        replies.append(AIMessage(content=FABRICATION))
        invoke = AsyncMock(side_effect=replies)
        clients = []

        def load(_name):
            model = Mock()
            model.bind_tools.return_value.ainvoke = invoke
            model.http_async_client.aclose = AsyncMock()
            clients.append(model.http_async_client)
            return model

        monkeypatch.setattr(graph, "load_chat_model", load)
        result = asyncio.run(
            graph.investigate("audit", question, Context(model="scripted"))
        )
        assert result["status"] == "answered"
        assert FABRICATION not in result["answer"]
        assert len(clients) == invoke.await_count
        for client in clients:
            client.aclose.assert_awaited_once_with()
        # Observe messages the real ToolNode sent back before each subsequent model turn.
        observations = [call.args[0][-1] for call in invoke.await_args_list[1:]]
        for index, message in enumerate(observations):
            assert isinstance(message, ToolMessage) and message.status == "success"
            assert message.tool_call_id == f"script-{index}"
        return result, observations

    return run


def _assert_recovery(result, reason):
    assert result["mode"] == "offline"
    assert result["fallback"] == reason
    assert "已改用离线规则" in result["answer"]
    model = [a for a in result["attempts"] if a["path"] == "model"]
    offline = [a for a in result["attempts"] if a["path"] == "offline"]
    assert model and offline
    assert all(a["status"] == "ok" for a in model)
    assert [t["call_id"] for t in result["trace"]] == [a["call_id"] for a in offline]
    return model


@pytest.mark.parametrize("count", [2, 3])
def test_same_observation_stops_before_fourth_model_turn(run_audit, count):
    result, seen = run_audit("查 HD-0640 费用", [("drive_cost", "HD-0640")] * count)
    assert len(seen) == 2
    assert seen[0].content == seen[1].content
    assert "38.80" in result["answer"]
    if count == 2:
        assert result["mode"] == "model" and result["fallback"] is None
        assert result["answer"] == seen[0].content
        return
    model = _assert_recovery(result, "repeated_observation")
    assert [a["call_id"] for a in model] == ["script-0", "script-1", "script-2"]
    assert all(
        a["tool"] == "drive_cost" and a["args"] == {"drive_id": "HD-0640"}
        for a in model
    )


@pytest.mark.parametrize("wrong_tool", ["drive_cost", "audit_exceptions"])
def test_valid_tool_for_wrong_drive_never_reaches_published_evidence(
    run_audit, wrong_tool
):
    calls = [
        (tool, "HD-0640" if tool == wrong_tool else "HD-0639")
        for tool in ("drive_cost", "audit_exceptions")
    ]
    result, seen = run_audit("请复核 HD-0639 的费用和凭证", calls)
    assert any("HD-0640" in msg.content for msg in seen)
    model = _assert_recovery(result, "entity_mismatch")
    assert any(
        a["tool"] == wrong_tool and a["args"]["drive_id"] == "HD-0640" for a in model
    )
    assert "HD-0639" in result["answer"] and "MAT-028" in result["answer"]
    for text in [result["answer"], *(t["result"] for t in result["trace"])]:
        assert "HD-0640" not in text and "IMP-071" not in text
    assert all(t["args"]["drive_id"] == "HD-0639" for t in result["trace"])


def test_three_distinct_drives_are_not_a_loop(run_audit):
    drives = ["HD-0638", "HD-0639", "HD-0640"]
    result, seen = run_audit(
        "查询以下硬盘的费用 " + "、".join(drives),
        [("drive_cost", drive) for drive in drives],
    )
    assert result["mode"] == "model" and result["fallback"] is None
    assert [t["args"]["drive_id"] for t in result["trace"]] == drives
    assert len(seen) == 3
    for drive, message in zip(drives, seen, strict=True):
        assert drive in message.content and message.content in result["answer"]
