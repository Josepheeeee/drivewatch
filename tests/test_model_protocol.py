"""Exercise the actual ChatOpenAI transport and LangGraph ToolNode on loopback."""

import asyncio
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest

from react_agent.context import Context
from react_agent.graph import investigate


@pytest.mark.parametrize("attempt_audit", [False, True])
def test_local_monitor_model_uses_only_monitor_tools(monkeypatch, attempt_audit):
    requests = []
    question = "请概括本窗口产线情况。"
    answer = "模拟模型误报不良率 99.19%。"
    tool_names = ["line_summary"]
    if attempt_audit:
        # A model may invent a tool even when absent from the schemas it sees.
        tool_names.append("budget_status")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append((self.path, body))
            message = {"role": "assistant", "content": answer}
            if len(requests) == 1:
                message["content"] = None
                message["tool_calls"] = [
                    {
                        "id": f"call_{name}",
                        "type": "function",
                        "function": {"name": name, "arguments": "{}"},
                    }
                    for name in tool_names
                ]
            data = json.dumps(
                {
                    "id": f"chatcmpl-{len(requests)}",
                    "object": "chat.completion",
                    "created": 1780000000,
                    "model": "test-local-monitor",
                    "choices": [
                        {
                            "index": 0,
                            "message": message,
                            "finish_reason": "tool_calls"
                            if "tool_calls" in message
                            else "stop",
                        }
                    ],
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    for setting in ("LANGCHAIN_TRACING_V2", "LANGSMITH_TRACING", "LANGCHAIN_TRACING"):
        monkeypatch.setenv(setting, "false")
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        monkeypatch.setenv(
            "PROCESS_MODEL_URL", f"http://127.0.0.1:{server.server_port}/v1"
        )
        thread = Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        try:
            ctx = Context(model="test-local-monitor", tick=1, line="L02")
            result = asyncio.run(investigate("monitor", question, ctx))
        finally:
            server.shutdown()
            thread.join(timeout=2)

    assert result["mode"] == "model"
    assert result["answer"] == result["trace"][0]["result"]
    assert "99.19%" not in result["answer"]
    assert [x["tool"] for x in result["attempts"] if x["status"] == "rejected"] == (
        ["budget_status"] if attempt_audit else []
    )
    assert [t["tool"] for t in result["trace"]] == ["line_summary"]
    assert len(requests) == 2
    for path, body in requests:
        assert path == "/v1/chat/completions"
        assert body["model"] == ctx.model
        assert {t["function"]["name"] for t in body["tools"]} == {
            "line_summary",
            "inspect_alerts",
            "metric_history",
        }
    assert requests[0][1]["messages"][-1] == {"role": "user", "content": question}
    messages = requests[1][1]["messages"]
    replies = {m["tool_call_id"]: m["content"] for m in messages if m["role"] == "tool"}
    assert set(replies) == {f"call_{name}" for name in tool_names}
    evidence = replies["call_line_summary"]
    assert evidence == result["trace"][0]["result"]
    assert "2026-05-29 08:10" in evidence and "L02" in evidence
    if attempt_audit:
        rejected = replies["call_budget_status"]
        assert "budget_status" in rejected and "not a valid tool" in rejected
        assert "部门本季预算" not in rejected
