"""Role-specific, read-only tools. Return compact, printable evidence to both planners."""

from langchain_core.tools import tool
from langgraph.runtime import get_runtime
from react_agent.context import Context
from processlab.monitor import monitor_report, window_records, _stats
from processlab.audit import audit_report
from processlab.image_trace import trace_images

_IMAGE_PREVIEW = 16


def _context():
    return get_runtime(Context).context or Context()


def _monitor():
    c = _context()
    return monitor_report(c.tick, c.line)


def _audit():
    c = _context()
    return audit_report(c.price, c.remaining)


def money(number):
    return f"{number:,.2f} 元"


@tool(response_format="content_and_artifact")
def line_summary() -> tuple[str, dict]:
    """查询当前产线所选时间窗的生产进度、工艺异常、质量、资源、成本和告警总数。"""
    m = _monitor()
    scope = "全部产线" if m["line"] == "ALL" else m["line"]
    values = "、".join(f"{x['name']} {x['value']}{x['unit']}" for x in m["metrics"])
    return (
        f"{m['as_of']} · {scope}有 {len(m['alerts'])} 条活动告警。{values}。",
        {"has_alerts": bool(m["alerts"])},
    )


@tool
def inspect_alerts() -> str:
    """查询当前活跃的所有告警、工单或样本证据、处理建议。"""
    items = _monitor()["alerts"]
    return (
        "\n".join(
            f"[{x['id']}] {x['title']}。{x['reason']} "
            f"{' / '.join(x['evidence'][:2])}。建议{x['action']}"
            for x in items
        )
        or "当前没有活动告警。"
    )


@tool
def trace_drive_images(
    drive_id: str = "", date_window_days: int = 1, keyword: str = ""
) -> str:
    """按盘号或文件名、故障码关键词查合成缺陷图像。日期偏差为 0 至 31 天，默认前后 1 天。"""
    report = trace_images(drive_id, date_window_days, keyword)
    lines = [
        f"合成图像档案 (synthetic=true) · 共 {report['total_pairs']} 项，"
        f"精确命中 {report['exact_hits']}，模糊补回 {report['fuzzy_recovered']}，"
        f"仍缺失 {report['still_missing']}。"
    ]
    for row in report["records"][:_IMAGE_PREVIEW]:
        lines.append(
            f"[{row['drive_id']}] {row['date'] or '日期未知'} · match_stage={row['match_stage']} "
            f"confidence={row['confidence']:.2f} · {row['evidence_reason']} · "
            f"{row['filename'] or '无匹配文件'}"
        )
    if report["total_pairs"] > _IMAGE_PREVIEW:
        lines.append(f"仅展示前 {_IMAGE_PREVIEW} 项。完整记录可从 /api/images/trace 按相同条件导出。")
    return "\n".join(lines)


def _history(line, m):
    h = m["history"]
    sign = "高于" if m["direction"] == "above" else "低于"
    u = m["unit"]
    scope = "全部产线" if line == "ALL" else line
    return (
        f"{scope} {m['name']} · {h[0]['time']} 至 {h[-1]['time']}，从 {h[0]['value']}{u} "
        f"变为 {h[-1]['value']}{u}，范围 {min(v['value'] for v in h)}–{max(v['value'] for v in h)}{u}。"
        f"单线{sign} {m['target']}{u} 需关注。{m['detail']}"
    )


@tool
def metric_history(metric: str, compare_lines: bool = False) -> str:
    """近十二个窗口的 progress、process、quality、resource 或 cost 指标。双线对比时设 compare_lines=true。"""
    c = _context()
    lines = ("L01", "L02") if compare_lines else (c.line,)
    metrics = []
    for line in lines:
        report = monitor_report(c.tick, line)
        row = next((x for x in report["metrics"] if x["id"] == metric), None)
        if row is None:
            return "不支持该指标，请查询进度、工序、质量、资源或成本。"
        metrics.append(row)
    histories = [_history(line, m) for line, m in zip(lines, metrics, strict=True)]
    if compare_lines:
        # Compare unrounded ratios, rather than subtracting two displayed values.
        a, b = (_stats([window_records(c.tick, line)])[metric][0] for line in lines)
        m = metrics[0]
        unit = "个百分点" if m["unit"] == "%" else m["unit"]
        direction = "高" if a > b else "低" if a < b else "持平，差值"
        histories.insert(
            0,
            f"{report['as_of']} · {m['name']}，L01 {m['value']}{m['unit']}，"
            f"L02 {metrics[1]['value']}{m['unit']}，L01 比 L02 {direction} {abs(a - b):.2f} {unit}。",
        )
    return "\n".join(histories)


@tool
def budget_status() -> str:
    """查询部门本季预算、已入账成本构成及可用额度。"""
    a = _audit()
    parts = "、".join(x["name"] + " " + money(x["amount"]) for x in a["breakdown"])
    return (
        f"部门本季预算 {money(a['budget'])}，已用 {money(a['spent'])}，账面剩余 {money(a['balance'])}。"
        f"其中已入账拆检 {a['completed']} 块合计 {money(a['booked'])}（{parts}），其他支出 {money(a['other'])}。"
    )


@tool(response_format="content_and_artifact")
def reprice_plan() -> tuple[str, dict]:
    """比较剩余拆盘计划在原价和新价下的预测。已入账费用保持不变。"""
    a = _audit()
    outcome = "预计超支" if a["headroom"] < 0 else "预计结余"
    diff = a["delta"]
    change = "增加" if diff >= 0 else "减少"
    extra = a["unposted"]
    reserve = ""
    if extra["items"]:
        direction = "超支" if extra["headroom"] < 0 else "结余"
        reserve = (
            f"若另有 {len(extra['items'])} 张未入账工单在计划之外，按作业日费率再预留 "
            f"{money(extra['amount'])}，预计{direction} {money(abs(extra['headroom']))}。"
        )
        if extra["price_ceiling"] is not None:
            reserve += f"此时单盘上限为 {money(extra['price_ceiling'])}。"
    return (
        f"剩余 {a['remaining']} 块，单盘 {money(a['old_price'])} → {money(a['price'])}，"
        f"未来材料支出{change} {money(abs(diff))}。季末总支出预测由 {money(a['old_forecast'])} "
        f"调整至 {money(a['forecast'])}，{outcome} {money(abs(a['headroom']))}。已入账金额不变。{reserve}",
        {"over_budget": a["headroom"] < 0},
    )


@tool
def audit_exceptions(drive_id: str = "") -> str:
    """检查待复核费用、疑似重复计价及旧价差异，可选传入盘号仅查对应凭证。"""
    report = _audit()
    items = [
        x
        for x in report["findings"]
        if not drive_id or x["drive"].upper() == drive_id.upper()
    ]
    if (
        not items
        and drive_id
        and not any(row["id"].upper() == drive_id.upper() for row in report["records"])
    ):
        return "没有此硬盘记录，无法判断是否异常，请核对编号。"
    return (
        "\n".join(
            f"[{x['id']}] {x['drive']} {x['title']} · {x['reason']} {x['action']}"
            for x in items
        )
        or f"{drive_id.upper()} 未匹配待复核凭证。"
    )


@tool
def drive_cost(drive_id: str) -> str:
    """按完整盘号查询已入账单盘的费用明细及关联工单。"""
    r = next(
        (v for v in _audit()["records"] if v["id"].upper() == drive_id.upper()), None
    )
    if not r:
        return "没有此硬盘记录，无法判断费用，请核对编号。"
    return (
        f"[{r['id']} / {r['job']}] {r['date']} · {r['line']} 人工 {r['labor_minutes']} 分钟 {money(r['labor'])}，材料 {money(r['material'])}，"
        f"设备 {r['equipment_minutes']} 分钟 {money(r['equipment'])}，合计 {money(r['total'])}。"
    )


@tool
def budget_capacity() -> str:
    """按整块和整分向下取整，计算预算内的数量和单价上限，不修改计划。"""
    a = _audit()
    if a["balance"] < 0:
        return f"账面已超支 {money(-a['balance'])}，预算内最多可拆 0 块。请先复核支出与部门额度。"
    units = a["capacity"]
    requested = a["remaining"]
    first = (
        f"若没有其他待支出，按每块 {money(a['price'])}，当前余额最多可拆 {units:,} 块。"
    )
    if not requested:
        return first + "当前没有剩余计划，无需测算单价上限。"
    cap = a["price_ceiling"]
    advice = (
        f"当前计划超过可承担数量 {requested - units} 块，建议优先复核材料报价或排期。"
        if requested > units
        else "当前计划在可承担数量内。"
    )
    if cap < a["fixed_price"]:
        advice = "该上限低于计划人工和设备费之和，仅降材料费无法满足预算。"
    return (
        first + f"若保持 {requested:,} 块计划，单盘均价上限为 {money(cap)}。" + advice
    )


TOOLS = {
    "monitor": [line_summary, inspect_alerts, metric_history, trace_drive_images],
    "audit": [
        budget_status,
        reprice_plan,
        audit_exceptions,
        drive_cost,
        budget_capacity,
    ],
}
LABELS = {
    "line_summary": "产线汇总",
    "inspect_alerts": "告警证据",
    "metric_history": "窗口趋势",
    "trace_drive_images": "图像追溯补回",
    "budget_status": "部门账面",
    "reprice_plan": "新旧价重估",
    "audit_exceptions": "待复核凭证",
    "drive_cost": "单盘明细",
    "budget_capacity": "额度与单价上限",
}
