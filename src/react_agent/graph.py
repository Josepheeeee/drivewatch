"""Two bounded, read-only LangGraph graphs adapted from langchain-ai/react-agent."""

import asyncio
import json
import logging
import os
from dataclasses import replace
from typing import Literal

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.graph import StateGraph
from langgraph.prebuilt import ToolNode
from langgraph.runtime import Runtime

from processlab.report import external
from react_agent.context import Context
from react_agent.planner import (
    _compare, _drives, _text, _topics, image_needs_alerts, image_queries, offline, prepare,
)
from react_agent.prompts import SYSTEM_PROMPT
from react_agent.state import InputState, State
from react_agent.tools import LABELS, TOOLS
from react_agent.utils import load_chat_model

logger = logging.getLogger(__name__)


class StopPlan(Exception):
    """A bounded model run was not suitable for publishing."""


def model_allowed() -> bool:
    """A configured model may see external inputs only after explicit opt-in."""
    flag = os.getenv("PROCESS_ALLOW_EXTERNAL_MODEL", "").strip().lower()
    return not external() or flag in {"1", "true", "yes"}


def _image_scope(args: dict) -> tuple[str, int, str]:
    """Compare full filters before redaction. Never accept widened model queries."""
    drive = args.get("drive_id", "")
    days = args.get("date_window_days", 1)
    keyword = args.get("keyword", "")
    if (
        args.keys() - {"drive_id", "date_window_days", "keyword"}
        or not isinstance(drive, str)
        or type(days) is not int
        or not isinstance(keyword, str)
    ):
        raise StopPlan("image_scope_mismatch")
    return drive.strip(), days, keyword.strip().casefold()


def route_model_output(state: State) -> Literal["__end__", "tools"]:
    last = state.messages[-1]
    if not isinstance(last, AIMessage):
        raise ValueError("Expected an AIMessage from the planner")
    return "tools" if last.tool_calls else "__end__"


def build_graph(role: str):
    tools = TOOLS[role]
    standard = [t for t in tools if t.name != "trace_drive_images"]

    async def call_model(state: State, runtime: Runtime[Context]):
        ctx = runtime.context or Context()
        if ctx.model and model_allowed():
            base = load_chat_model(ctx.model)
            try:
                # Keep ordinary monitor schemas stable across the entire conversation.
                question = next(
                    m for m in reversed(state.messages) if isinstance(m, HumanMessage)
                )
                images = role == "monitor" and image_queries(str(question.content))
                model = base.bind_tools(tools if images else standard)
                prompt = SYSTEM_PROMPT.format(
                    role="质量监控" if role == "monitor" else "预算核算"
                )
                if images:
                    prompt += "图像查询须按原盘号逐盘调用 trace_drive_images，保留关键词和日期窗口。"
                prompt += f" 当前窗口 {ctx.tick}，范围 {ctx.line}，试算单价 {ctx.price} 元，待拆 {ctx.remaining} 块。"
                response = await model.ainvoke(
                    [{"role": "system", "content": prompt}, *state.messages]
                )
            finally:
                await base.http_async_client.aclose()
            if response.invalid_tool_calls:
                raise StopPlan("invalid_tool_json")
        else:
            response = offline(role, state)
        if len(response.tool_calls) > 8 or (state.is_last_step and response.tool_calls):
            raise StopPlan("tool_limit")
        return {"messages": [response]}

    builder = StateGraph(State, input_schema=InputState, context_schema=Context)
    builder.add_node("call_model", call_model)
    builder.add_node("tools", ToolNode(tools))
    builder.add_edge("__start__", "call_model")
    builder.add_conditional_edges("call_model", route_model_output)
    builder.add_edge("tools", "call_model")
    return builder.compile(name=f"Process {role}")


monitor_graph = build_graph("monitor")
audit_graph = build_graph("audit")
GRAPHS = {"monitor": monitor_graph, "audit": audit_graph}


def _redact(args):
    # No free-form prompt, secrets, sender or model reasoning in the persisted log.
    return {
        k: str(v)[:48]
        for k, v in args.items()
        if k in {"metric", "drive_id", "compare_lines", "date_window_days"}
    }


def _attempt(call: dict, ctx: Context, good: bool) -> dict:
    return {
        "tool": call["name"][:70],
        "args": _redact(call["args"]),
        "call_id": call["id"][:80],
        "status": "ok" if good else "rejected",
        "path": "model" if ctx.model else "offline",
    }


async def _run(role, question, ctx, events):
    """Collect tool results on each turn so fallback cannot erase earlier rejections."""
    q = _text(question)
    image_args = image_queries(question) if role == "monitor" else []
    requested_images = {_image_scope(args) for args in image_args}
    observed_images = set()
    observed_drives = set()
    reviewed_drives = set()
    by_id = {}
    signatures = {}
    seen = 0
    final = None
    trace = []
    planned = 0
    async with asyncio.timeout(32):
        async for chunk in GRAPHS[role].astream(
            {"messages": [HumanMessage(content=question)]},
            {"recursion_limit": 15},
            context=ctx,
            stream_mode="values",
        ):
            for msg in chunk["messages"][seen:]:
                if isinstance(msg, AIMessage):
                    final = msg
                    planned += len(msg.tool_calls)
                    if planned > 16:
                        raise StopPlan("tool_limit")
                    for call in msg.tool_calls:
                        if not call["id"] or call["id"] in by_id:
                            raise StopPlan("call_id_collision")
                        if call["name"] == "trace_drive_images" and role == "monitor":
                            try:
                                if _image_scope(call["args"]) not in requested_images:
                                    raise StopPlan("image_scope_mismatch")
                            except StopPlan:
                                events.append(_attempt(call, ctx, False))
                                raise
                        by_id[call["id"]] = call
                elif isinstance(msg, ToolMessage):
                    call = by_id[msg.tool_call_id]
                    name = call["name"]
                    good = msg.status == "success" and name in {
                        x.name for x in TOOLS[role]
                    }
                    ev = _attempt(call, ctx, good)
                    events.append(ev)
                    # Stop the third identical call and observation, not legitimate repeated tools with different arguments.
                    sig = json.dumps(
                        [name, call["args"], msg.content],
                        sort_keys=True,
                        ensure_ascii=False,
                    )
                    signatures[sig] = signatures.get(sig, 0) + 1
                    if signatures[sig] >= 3:
                        raise StopPlan("repeated_observation")
                    if good:
                        if name == "trace_drive_images":
                            observed_images.add(_image_scope(call["args"]))
                        elif name == "drive_cost":
                            observed_drives.add(call["args"]["drive_id"].upper())
                        elif name == "audit_exceptions":
                            reviewed_drives.add(call["args"].get("drive_id", "").upper())
                        trace.append(
                            {
                                "tool": name,
                                "label": LABELS[name],
                                "args": ev["args"],
                                "result": str(msg.content),
                                "call_id": ev["call_id"],
                            }
                        )
                    elif not ctx.model:
                        raise StopPlan("invalid_rule_call")
            seen = len(chunk["messages"])
    if not trace or not final or final.tool_calls:
        raise StopPlan("missing_evidence")
    if not ctx.model:
        return str(final.content), trace
    # The model selects read tools. Only their exact output may appear as business facts.
    # Verify the request-dependent minimum coverage before using the model-selected evidence.
    names = {x["tool"] for x in trace}
    if requested_images:
        if observed_images != requested_images:
            raise StopPlan("image_scope_mismatch")
        if image_needs_alerts(q) and "inspect_alerts" not in names:
            raise StopPlan("missing_alerts")
    elif role == "monitor":
        expected = set(_topics(q))
        covered = {
            x["args"].get("metric")
            for x in trace
            if x["tool"] == "metric_history"
            and (not _compare(q) or x["args"].get("compare_lines") == "True")
        }
        if not expected.issubset(covered) or (
            "line_summary" not in names and not expected
        ):
            raise StopPlan("scope_mismatch")
        if (
            any(w in q for w in ("告警", "预警", "异常", "晨会"))
            and "inspect_alerts" not in names
        ):
            raise StopPlan("missing_alerts")
    else:
        drives = set(_drives(q))
        # A department-wide review has an empty drive_id. Compare the full
        # identifiers from successful calls, never truncated audit-log fields.
        if drives != observed_drives or not reviewed_drives.issubset(drives or {""}):
            raise StopPlan("entity_mismatch")
        if not drives and not {"budget_status", "reprice_plan"}.issubset(names):
            raise StopPlan("missing_budget")
        if (
            any(w in q for w in ("复核", "异常", "疑", "重复", "旧价"))
            and "audit_exceptions" not in names
        ):
            raise StopPlan("missing_review")
        if (
            any(w in q for w in ("最多", "能拆", "上限"))
            and "budget_capacity" not in names
        ):
            raise StopPlan("missing_capacity")
    return "\n".join(dict.fromkeys(item["result"] for item in trace)), trace


async def investigate(role: str, question: str, ctx: Context):
    """Validate scope first, then isolate model attempts from a deterministic recovery."""
    if role not in GRAPHS:
        raise ValueError("未知角色")
    ctx, clarification = prepare(role, question, ctx)
    effective = {
        "line": ctx.line,
        "tick": ctx.tick,
        "price": ctx.price,
        "remaining": ctx.remaining,
    }
    events = []
    out = {
        "scope": effective,
        "attempts": events,
        "trace": [],
        "mode": "offline",
        "fallback": None,
    }
    if clarification:
        return {**out, "answer": clarification, "status": "clarify"}
    if not model_allowed():
        ctx = replace(ctx, model="")
    try:
        answer, trace = await _run(role, question, ctx, events)
        out["mode"] = "model" if ctx.model else "offline"
    except Exception as exc:
        if not ctx.model:
            raise
        out["fallback"] = str(exc) if isinstance(exc, StopPlan) else type(exc).__name__
        logger.warning("Using local tools after %s", out["fallback"])
        answer, trace = await _run(role, question, replace(ctx, model=""), events)
        answer = "模型未返回可用证据，已改用离线规则。\n" + answer
    return {**out, "answer": answer, "trace": trace, "status": "answered"}
