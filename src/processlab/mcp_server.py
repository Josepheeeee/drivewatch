"""DriveWatch read-only MCP tools over UTF-8 stdio or a stateless RPC adapter."""

import argparse
from collections.abc import Callable
import json
import logging
import re
import sys
from typing import Literal

from langgraph.func import entrypoint
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from processlab.audit import default_price
from processlab.image_trace import (
    MAX_DRIVE_ID,
    MAX_KEYWORD,
    MAX_WINDOW_DAYS,
    TEXT_PATTERN,
)
from react_agent.context import Context
from react_agent.tools import TOOLS

PROTOCOL_VERSION = "2024-11-05"
MAX_MESSAGE_BYTES = 65_536
ROLES = ("monitor", "audit", "all")
type ContextSource = Context | Callable[[str], Context | None] | None


# Generate JSON Schema and validate with the same rules. No type coercion.
class _Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class _History(_Arguments):
    metric: Literal["progress", "process", "quality", "resource", "cost"]
    compare_lines: bool = False


class _Drive(_Arguments):
    drive_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


class _Review(_Arguments):
    drive_id: str = Field(default="", pattern=r"^(?:[A-Za-z0-9][A-Za-z0-9_.-]{0,63})?$")


class _Images(_Arguments):
    drive_id: str = Field(default="", max_length=MAX_DRIVE_ID, pattern=TEXT_PATTERN)
    date_window_days: int = Field(default=1, ge=0, le=MAX_WINDOW_DAYS)
    keyword: str = Field(default="", max_length=MAX_KEYWORD, pattern=TEXT_PATTERN)


# Only explicitly reviewed tools are exportable, even if the agent later gains more.
_INPUTS = {
    "line_summary": _Arguments,
    "inspect_alerts": _Arguments,
    "metric_history": _History,
    "trace_drive_images": _Images,
    "budget_status": _Arguments,
    "reprice_plan": _Arguments,
    "audit_exceptions": _Review,
    "drive_cost": _Drive,
    "budget_capacity": _Arguments,
}
_TOOLS = {
    tool.name: (scope, tool)
    for scope, tools in TOOLS.items()
    for tool in tools
    if tool.name in _INPUTS
}


@entrypoint(context_schema=Context)
def _invoke(call: tuple[str, dict]) -> str:
    """Supply get_runtime() without a model, global context, or server database."""
    name, arguments = call
    return _TOOLS[name][1].invoke(arguments)


def _error(request_id: str | int | None, code: int, message: str) -> dict:
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "error": {"code": code, "message": message},
    }


def _execute(name: str, arguments: dict, context: ContextSource) -> dict:
    try:
        # Resolve a live HTTP snapshot only after role and argument checks.
        if callable(context):
            context = context(name)
        if context is None and _TOOLS[name][0] == "audit":
            context = Context(price=default_price())
        text = _invoke.invoke((name, arguments), context=context or Context())
    except Exception as exc:
        # Business failures are tool results. Paths and raw ledger errors stay local.
        logging.getLogger(__name__).warning("MCP tool %s failed (%s)", name, type(exc).__name__)
        return {
            "content": [{"type": "text", "text": "工具查询失败，请核查输入数据。"}],
            "isError": True,
        }
    return {"content": [{"type": "text", "text": text}], "isError": False}


def handle_request(
    request: object, role: str = "all", context: ContextSource = None
) -> dict | None:
    """Dispatch one MCP message. Only the trusted transport supplies the role."""
    if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
        return _error(None, -32600, "Invalid Request")
    method = request.get("method")
    if not isinstance(method, str) or not method:
        return _error(None, -32600, "Invalid Request")
    if "id" not in request:
        # notifications/initialized and all other notifications have no response.
        return None
    request_id = request["id"]
    # Exclude bool (a subclass of int) and unpaired surrogates from echoed IDs.
    if type(request_id) not in (int, str) or (
        isinstance(request_id, str) and re.search(r"[\ud800-\udfff]", request_id)
    ):
        return _error(None, -32600, "Invalid Request")

    params = request.get("params", {})
    if not isinstance(params, dict) or not isinstance(params.get("_meta", {}), dict):
        return _error(request_id, -32602, "Invalid params")
    if role not in ROLES:
        return _error(request_id, -32602, "Invalid tool scope")
    if method == "initialize":
        result = {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "DriveWatch", "version": "2.0.0"},
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        # All nine tools fit in one page; this server never issues a cursor.
        if set(params) - {"_meta"}:
            return _error(request_id, -32602, "Invalid params")
        result = {
            "tools": [
                {
                    "name": name,
                    "description": tool.description,
                    "inputSchema": _INPUTS[name].model_json_schema(),
                }
                for name, (scope, tool) in _TOOLS.items()
                if role in (scope, "all")
            ]
        }
    elif method == "tools/call":
        name = params.get("name")
        if set(params) - {"name", "arguments", "_meta"} or not isinstance(name, str):
            return _error(request_id, -32602, "Invalid params")
        if name not in _TOOLS or role not in (_TOOLS[name][0], "all"):
            return _error(request_id, -32602, "Unknown tool")
        try:
            arguments = _INPUTS[name].model_validate(params.get("arguments", {}))
        except ValidationError:
            return _error(request_id, -32602, "Invalid tool arguments")
        result = _execute(name, arguments.model_dump(), context)
    else:
        return _error(request_id, -32601, "Method not found")
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _reject_constant(_value: str) -> None:
    raise ValueError("Non-JSON numeric constant")


def _unique_keys(pairs: list[tuple[str, object]]) -> dict:
    obj = dict(pairs)
    if len(pairs) != len(obj):
        raise ValueError("Duplicate JSON key")
    return obj


def handle_message(
    raw: bytes | str, role: str = "all", context: ContextSource = None
) -> dict | None:
    """Parse one bounded UTF-8 request for either transport."""
    try:
        if isinstance(raw, str):
            raw = raw.encode("utf-8")
        if len(raw) > MAX_MESSAGE_BYTES:
            return _error(None, -32600, "Message too large")
        request = json.loads(
            raw.decode("utf-8"),
            parse_constant=_reject_constant,
            object_pairs_hook=_unique_keys,
        )
    except (ValueError, RecursionError):
        return _error(None, -32700, "Parse error")
    return handle_request(request, role, context)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="DriveWatch MCP stdio server")
    parser.add_argument("--role", choices=ROLES, default="all")
    args = parser.parse_args(argv)
    stream = sys.stdin.buffer
    while line := stream.readline(MAX_MESSAGE_BYTES + 2):
        frame = line.removesuffix(b"\n").removesuffix(b"\r")
        response = handle_message(frame, args.role)
        # Drain any oversized frame before considering the next line.
        while line and not line.endswith(b"\n"):
            line = stream.readline(MAX_MESSAGE_BYTES + 2)
        if response is not None:
            data = json.dumps(response, ensure_ascii=False).encode("utf-8")
            sys.stdout.buffer.write(data + b"\n")
            sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
