"""Exercise the real read tools through JSON-RPC, stdio and the authenticated API."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

from fastapi.testclient import TestClient
import pytest

from processlab import access, mcp_server as mcp
from react_agent.context import Context

ROOT = Path(__file__).resolve().parents[1]
MONITOR = {"line_summary", "inspect_alerts", "metric_history", "trace_drive_images"}
AUDIT = {
    "budget_status", "reprice_plan", "drive_cost", "audit_exceptions", "budget_capacity"
}
INIT = {
    "jsonrpc": "2.0",
    "id": 0,
    "method": "initialize",
    "params": {
        "protocolVersion": "2024-11-05",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "1"},
    },
}
READY = {"jsonrpc": "2.0", "method": "notifications/initialized"}
LIST = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}


def _call(name, **arguments):
    return {
        "jsonrpc": "2.0",
        "id": "query",
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    }


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    for name in (
        "DRIVEWATCH_MONITOR_DIR", "DRIVEWATCH_LEDGER_DIR", "DRIVEWATCH_REFERRALS",
        "DRIVEWATCH_ENV", "DRIVEWATCH_AUTH_FILE", "PROCESS_WATCH_SECONDS", "PROCESS_MODEL",
    ):
        monkeypatch.delenv(name, raising=False)
    for name in ("LANGCHAIN_TRACING_V2", "LANGCHAIN_TRACING", "LANGSMITH_TRACING"):
        monkeypatch.setenv(name, "false")


def test_handshake_and_rpc_errors():
    reply = mcp.handle_request(INIT)
    assert reply["id"] == 0 and reply["jsonrpc"] == "2.0"
    assert reply["result"]["protocolVersion"] == "2024-11-05"
    assert reply["result"]["capabilities"] == {"tools": {"listChanged": False}}
    assert reply["result"]["serverInfo"]["name"] == "DriveWatch"
    assert mcp.handle_request(READY) is None
    assert mcp.handle_request({**LIST, "method": "ping"})["result"] == {}
    assert mcp.handle_request({**LIST, "method": "review"})["error"]["code"] == -32601
    assert mcp.handle_request({**LIST, "id": False})["error"]["code"] == -32600
    assert mcp.handle_request(LIST, "unknown")["error"]["code"] == -32602
    assert mcp.handle_message(b"{")["error"]["code"] == -32700
    assert mcp.handle_message('{"id":1,"id":2}')["error"]["code"] == -32700
    assert mcp.handle_message('{"id":NaN}')["error"]["code"] == -32700
    malformed = {**LIST, "id": "\ud800"}
    assert mcp.handle_message(json.dumps(malformed))["error"]["code"] == -32600


def test_schemas_match_role_and_required_arguments():
    for role, names in (("all", MONITOR | AUDIT), ("monitor", MONITOR), ("audit", AUDIT)):
        tools = mcp.handle_request(LIST, role)["result"]["tools"]
        assert len(tools) == len(names) and {t["name"] for t in tools} == names
        for tool in tools:
            schema = tool["inputSchema"]
            assert tool["description"] and schema["type"] == "object"
            assert schema["additionalProperties"] is False
            assert set(schema.get("required", [])) <= schema["properties"].keys()
    schemas = {
        t["name"]: t["inputSchema"] for t in mcp.handle_request(LIST)["result"]["tools"]
    }
    assert schemas["drive_cost"]["required"] == ["drive_id"]
    assert schemas["metric_history"]["required"] == ["metric"]
    window = schemas["trace_drive_images"]["properties"]["date_window_days"]
    assert (window["minimum"], window["default"], window["maximum"]) == (0, 1, 31)


@pytest.mark.parametrize(
    "name, arguments, expected",
    [
        ("line_summary", {}, "09:00 · L01"),
        ("inspect_alerts", {}, "建议"),
        ("metric_history", {"metric": "quality", "compare_lines": True}, "L01 比 L02"),
        ("trace_drive_images", {"drive_id": "HD-0002"}, "match_stage=fuzzy"),
        ("budget_status", {}, "100,000.00"),
        ("reprice_plan", {}, "剩余 100 块"),
        ("drive_cost", {"drive_id": "HD-0640"}, "38.80"),
        ("audit_exceptions", {"drive_id": "HD-0639"}, "MAT-028"),
        ("budget_capacity", {}, "单盘均价上限"),
    ],
)
def test_read_tools_use_request_context(name, arguments, expected):
    role = "monitor" if name in MONITOR else "audit"
    context = Context(line="L01", tick=6, remaining=100)
    reply = mcp.handle_request(_call(name, **arguments), role, context)
    assert reply["id"] == "query"
    result = reply["result"]
    assert result["isError"] is False
    (item,) = result["content"]
    assert item["type"] == "text" and expected in item["text"]


def test_rejects_unknown_out_of_role_and_malformed_arguments():
    for name, role in (
        ("write", "all"), ("budget_status", "monitor"), ("line_summary", "audit")
    ):
        assert mcp.handle_request(_call(name), role)["error"]["code"] == -32602
    for request in (
        _call("line_summary", role="audit"),
        _call("metric_history", metric="quality", compare_lines="false"),
        _call("metric_history", metric="unknown"),
        _call("drive_cost"),
        _call("drive_cost", drive_id=""),
        _call("trace_drive_images", date_window_days=True),
        _call("trace_drive_images", date_window_days=32),
        _call("trace_drive_images", keyword="a\nb"),
        _call("trace_drive_images", keyword="a" * 129),
        {**_call("line_summary"), "params": {"name": "line_summary", "arguments": []}},
    ):
        reply = mcp.handle_request(request)
        assert reply["error"]["code"] == -32602 and reply["id"] == "query"


def test_tool_failure_is_sanitized(monkeypatch, tmp_path):
    monkeypatch.setenv("DRIVEWATCH_LEDGER_DIR", str(tmp_path / "private"))
    result = mcp.handle_request(_call("budget_status"), "audit")["result"]
    assert result["isError"] is True
    assert "private" not in result["content"][0]["text"]


def test_stdio_roundtrip():
    messages = [
        INIT, READY, LIST, _call("trace_drive_images", keyword="划痕"),
        {**_call("budget_status"), "id": 2},
    ]
    lines = [json.dumps(m, ensure_ascii=False) for m in messages]
    # Oversized lines must not be split into multiple requests.
    lines.insert(2, " " * (mcp.MAX_MESSAGE_BYTES + 10) + json.dumps(LIST))
    proc = subprocess.run(
        [sys.executable, "-m", "processlab.mcp_server", "--role", "monitor"],
        input="\n".join(lines) + "\n",
        encoding="utf-8", capture_output=True, check=True, timeout=30,
        cwd=ROOT, env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
    )
    init, invalid, listing, images, denied = map(json.loads, proc.stdout.splitlines())
    assert init["result"]["protocolVersion"] == "2024-11-05"
    assert invalid["error"]["code"] == -32600
    assert {t["name"] for t in listing["result"]["tools"]} == MONITOR
    assert "synthetic=true" in images["result"]["content"][0]["text"]
    assert denied["error"]["code"] == -32602


def test_http_mcp_observes_the_clock_without_publishing(tmp_path):
    from processlab.server import create_app

    with TestClient(create_app(tmp_path / "clock.db")) as client:
        def summary():
            reply = client.post("/api/mcp", json=_call("line_summary")).json()
            return reply["result"]["content"][0]["text"]

        assert "08:00" in summary()
        assert client.get("/api/reports").json() == []
        client.post("/api/advance").raise_for_status()
        before = client.get("/api/ops").json()
        assert "08:10" in summary()
        assert client.get("/api/ops").json() == before


def test_http_local_and_controlled_rbac(monkeypatch, tmp_path):
    monkeypatch.setenv("PROCESS_DB", str(tmp_path / "local.db"))
    from processlab.server import create_app

    with TestClient(create_app()) as client:
        assert len(client.post("/api/mcp", json=LIST).json()["result"]["tools"]) == 9
        assert client.post("/api/mcp", json=READY).status_code == 204
        assert client.post("/api/mcp", content=b"{").json()["error"]["code"] == -32700
        oversized = b" " * (mcp.MAX_MESSAGE_BYTES + 1)
        assert client.post("/api/mcp", content=oversized).status_code == 413

    # Exercise real Basic auth and scope enforcement without POSIX-only file ownership checks.
    users = {
        role: {"role": role, "sha256": hashlib.sha256(b"test").hexdigest()}
        for role in ("monitor", "audit", "operator")
    }
    monkeypatch.setattr(access, "_read_credentials", lambda _: access._validate_users(users))
    monkeypatch.setenv("DRIVEWATCH_ENV", "controlled")
    monkeypatch.setenv("DRIVEWATCH_AUTH_FILE", str(tmp_path / "users.json"))
    app = create_app(tmp_path / "controlled.db")
    with TestClient(app, base_url="https://testserver") as client:
        assert client.post("/api/mcp", json=LIST).status_code == 401
        for role, allowed in (
            ("monitor", MONITOR), ("audit", AUDIT), ("operator", MONITOR | AUDIT)
        ):
            auth = (role, "test")
            listed = client.post("/api/mcp", json=LIST, auth=auth).json()
            tools = listed["result"]["tools"]
            assert {t["name"] for t in tools} == allowed
            for name in ("line_summary", "budget_status"):
                call = client.post("/api/mcp?role=all", json=_call(name), auth=auth)
                reply = call.json()
                if name in allowed:
                    assert reply["result"]["isError"] is False
                else:
                    assert reply["error"]["code"] == -32602
            status = client.get("/api/images/trace", auth=auth).status_code
            assert status == (403 if role == "audit" else 200)
            if role != "operator":
                other = "audit" if role == "monitor" else "monitor"
                payload = {"role": other, "question": "跨角色查询"}
                assert client.post("/api/agent", json=payload, auth=auth).status_code == 403
                assert client.get("/api/dashboard", auth=auth).status_code == 403
