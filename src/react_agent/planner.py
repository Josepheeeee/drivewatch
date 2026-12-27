"""Parse a single user request before either planner, then route deterministic tools."""

import re
import unicodedata
from dataclasses import replace
from datetime import datetime
from decimal import Decimal

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from processlab.image_trace import (
    FAULT_KEYWORDS, MAX_DRIVE_ID, MAX_KEYWORD, MAX_WINDOW_DAYS,
)
from processlab.ledger import load_ledger, quarter
from processlab.monitor import window_records
from react_agent.context import Context
from react_agent.state import State

TOPICS = {
    "progress": ("进度", "产量", "生产", "完成", "排产", "达成率"),
    "process": ("工序", "积压", "超时", "滞留", "逾期"),
    "quality": ("良率", "质量", "故障", "失效", "不良", "fail", "缺陷"),
    "resource": ("资源", "设备", "利用", "稼动"),
    "cost": ("成本", "均价", "费用", "单价", "抽检价"),
}
_LINE = re.compile(r"(?<![a-z])l\s*([0-9]+)(?![a-z0-9])")
_ID = re.compile(
    r"(?<![a-z0-9])(?:(?:hd|jc|imp|mat)[- ]?\d+|[a-z]{2,16}[-_]\d+)(?![a-z0-9])"
)
_IMAGE = re.compile(
    r"图像|图片|查图|找图|补回|截图|影像|照片|(?<![a-z])(?:image|photo|screenshot|picture)s?(?![a-z])"
)
_IMAGE_SN = re.compile(
    r"(?<![a-z0-9])(?:sim[-_ ]?l\d{1,2}[-_ ]?\d{8}[-_ ]?d\d+|"
    r"(?:(?:s/?n|serial)[-_: ]*)?hdd?[-_ ]?\d+|s/?n[-_: ]*\d+|"
    r"[a-z]{2,16}[-_]\d+|hd-[a-z][a-z0-9]*)(?![a-z0-9])",
    re.IGNORECASE,
)
_WINDOW = re.compile(
    r"(?:±|前后|窗口|within|date_window_days\s*[=:])\s*([+-]?\d+(?:\.\d+)?)"
    r"\s*(?:天|日|days?)?"
)
_KEYWORD = re.compile(
    r"(?:关键词|关键字|故障码|keyword|fault\s*code)\s*[:=]?\s*[\"'“]?([\w.-]+?)"
    r"(?=的|图像|图片|截图|影像|补回|查图|查询|[^\w.-]|$)"
)
_FILENAME = re.compile(r"(?<![a-z0-9])([a-z0-9_.-]+\.png)(?![a-z0-9])", re.I)
_NUMBER = r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_UNIT = re.compile(rf"(?<![\d.+-])({_NUMBER})\s*(元|块|个|台|片|盘)")
_PRICE = re.compile(
    rf"(?:单价|均价|每盘|每块|单盘(?:成本)?|¥)\s*(?:调整为|改成|改为|降为|升至|降至|按|是|为|=|:)?\s*({_NUMBER})"
)
_COUNT = re.compile(
    rf"(?:剩余(?:量|数量)?|还剩|余量|数量|计划(?:拆检)?)\s*(?:调整为|改为|是|为|=|:)?\s*({_NUMBER})"
)


def _text(question: str) -> str:
    return unicodedata.normalize("NFKC", question).lower().strip().replace("−", "-")


def image_queries(question: str) -> list[dict]:
    """Resolve the same bounded image filters for rules and model evidence."""
    q = _text(question)
    if not _IMAGE.search(q):
        return []
    windows = set(_WINDOW.findall(q))
    days = 1
    if windows:
        value = next(iter(windows))
        days = int(value) if len(windows) == 1 and "." not in value else -1
    if match := _FILENAME.search(q) or _KEYWORD.search(q):
        keyword = match[1]
    elif code := re.search(r"(?<![a-z0-9])e[-_]?\d+(?![a-z0-9])", q):
        keyword = code[0].upper()
    else:
        keyword = next((w for w in FAULT_KEYWORDS if w.casefold() in q), "")
    # Preserve camera spelling: changing case can turn fuzzy recovery into an exact hit.
    text = _FILENAME.sub("", unicodedata.normalize("NFKC", question))
    drives = dict.fromkeys(_IMAGE_SN.findall(text))
    return [
        {"drive_id": drive, "date_window_days": days, "keyword": keyword}
        for drive in drives or [""]
    ]


def image_needs_alerts(q: str) -> bool:
    # A fault name such as 读取异常 is a search filter, not an alert request.
    return any(word in q for word in ("告警", "预警", "晨会", "alert"))


def _lines(q):
    names = {"L" + n for n in _LINE.findall(q)}
    for n in re.findall(r"([零一二三四五六七八九十\d]+)号(?:产)?线", q):
        names.add({"一": "L01", "二": "L02", "1": "L01", "2": "L02"}.get(n, "invalid"))
    return names


def _all_lines(q):
    return len(_lines(q)) == 2 or any(
        s in q for s in ("双线", "两条线", "两条产线", "两线", "各产线", "各条线")
    )


def _compare(q):
    return _all_lines(q) and not re.search("合起来|合计|汇总|整体|合并|总体", q)


def _topics(q):
    return [key for key, words in TOPICS.items() if any(w in q for w in words)]


def _unsupported_time(q, role, ctx):
    """Accept only the displayed timestamp or the audit snapshot's quarter."""
    q = _ID.sub(" ", q)
    q = re.sub(r"\d+号(?:产)?线", "", q)
    if not re.search(r"\d{4}[-/.年]|[月日号点时]|\d[:/]\d|季度|q\d|[天周年季]", q):
        return False
    if role == "audit":
        now = load_ledger().budget["as_of"]
        n = quarter(now)
        q = re.sub(
            rf"(?<!\d)(?:{now.year}年?\s*)?(?:q{n}|第?[{'一二三四'[n - 1]}{n}]季度)",
            "",
            q,
        )
    else:
        now = datetime.fromisoformat(window_records(ctx.tick, "L01")["as_of"])
        q = re.sub(rf"(?<!\d)0?{now.hour}:{now.minute:02}(?!\d)", "", q)
    q = re.sub(
        rf"(?<!\d)(?:{now.year}[-/.年])?0?{now.month}[-/.月]0?{now.day}(?:日|号)?(?!\d)",
        "",
        q,
    )
    return re.search(
        r"\d{4}[-/.年]|\d+[月日号点时]|\d{1,2}[:/]\d{1,2}|q\d|[一二三四1-4]季度|"
        r"[前昨明后]天|[昨明前后]日|[上下去过](?:一|个)?(?:周|月|季|年)|去年|过去\d+",
        q,
    )


def _business_ids(q):
    # Preserve the ID namespace. A job number need not equal a drive number.
    return list(dict.fromkeys(key.upper() for key in _ID.findall(q)))


def _resolve_drives(q):
    keys = _business_ids(q)
    if not keys:
        return [], []
    ledger = load_ledger()
    known = {}
    for job_id, entry in ledger.postings.items():
        drive = ledger.jobs[job_id]["drive"]
        for key in (drive, job_id, entry["ref"]):
            known[key.upper()] = drive
    for ref, pending in ledger.pending.items():
        drive = pending["drive"]
        known[drive.upper()] = drive
        known[ref.upper()] = drive
    resolved, missing = [], []
    for key in keys:
        if key not in known:
            short = re.fullmatch(r"(HD|JC|IMP|MAT)[- ]?(\d+)", key)
            if short:
                prefix, num = short.groups()
                key = prefix + "-" + num.zfill(4 if prefix in ("HD", "JC") else 3)
        if key in known:
            if known[key] not in resolved:
                resolved.append(known[key])
        else:
            missing.append(key)
    return resolved, missing


def _drives(q):
    """Canonical IDs for model tool coverage after prepare has checked for missing keys."""
    return _resolve_drives(q)[0]


def _scenario(q: str):
    """Only quantities and unit costs are writable. Never infer from an ID."""
    text = _ID.sub(" ", q)
    prices, counts = set(), set()
    spans = []
    for match in _UNIT.finditer(text):
        amount, unit = match.groups()
        (prices if unit == "元" else counts).add(Decimal(amount.replace(",", "")))
        spans.append(match.span(1))
    for pattern, dest in ((_PRICE, prices), (_COUNT, counts)):
        for match in pattern.finditer(text):
            if match.span(1) not in spans:
                dest.add(Decimal(match[1].replace(",", "")))
    return prices, counts


def prepare(role: str, question: str, ctx: Context) -> tuple[Context, str | None]:
    """Resolve explicit overrides once, before model invocation and rule fallback."""
    q = _text(question)
    if not q:
        return ctx, "请先输入要核查的问题。"
    images = image_queries(question)
    scope = _WINDOW.sub("", _IMAGE_SN.sub("", _FILENAME.sub("", q))) if images else q
    if _unsupported_time(scope, role, ctx):
        return ctx, "不支持指定的日期或时间。请使用当前模拟窗口或本季度审计快照。"
    lines = _lines(scope)
    if lines - {"L01", "L02"} or re.search(r"(?<![a-z])l[-_a-z]+\d|产线[3-9]", q):
        return ctx, "不支持该产线，请选择 L01 或 L02。"
    if re.search(r"发邮件|发送通知|修改账|删除记录|批准付款|直接扣款", q):
        return ctx, "当前只能查询和试算，无法发信或改动账目。"
    if images:
        if role != "monitor":
            return ctx, "请切换到工艺监控查询缺陷图像。"
        if re.search(r"预算|余额|结余|超支|报销|入账|凭证|费用|单价|成本", q):
            return ctx, "请分开查询图像与费用，账目请切换到成本审计。"
        if len(images) > 4:
            return ctx, "一次最多支持四块硬盘，请分批查询。"
        if not 0 <= images[0]["date_window_days"] <= MAX_WINDOW_DAYS:
            return ctx, f"图像日期窗口应为 0 至 {MAX_WINDOW_DAYS} 天。"
        if len(images[0]["keyword"]) > MAX_KEYWORD or any(
            len(item["drive_id"]) > MAX_DRIVE_ID for item in images
        ):
            return ctx, "盘号或关键词过长，请缩短后再查。"
        line = "ALL" if len(lines) == 2 else next(iter(lines), ctx.line)
        return replace(ctx, line=line), None
    if role == "monitor":
        if _business_ids(q) or re.search(
            "季度预算|余额|结余|超支|报销|待入账|审计凭证", q
        ):
            return ctx, "工艺监控无法查询部门账目，请切换到成本审计。"
        if not (
            _topics(q)
            or lines
            or re.search(
                "产线|窗口|情况|简报|晨会|告警|预警|异常|监控|风险|指标|概况|工艺|汇总|看板",
                q,
            )
        ):
            return ctx, "不支持此监控问题。请查询产线指标、趋势或预警。"
        if (
            _all_lines(q)
            and re.search("合起来|合计|汇总|整体|合并|总体", q)
            and re.search("各自|分别|对比|比较", q)
        ):
            return ctx, "请区分两线合计与逐线对比，每次选择一种范围。"
        if _all_lines(q) or "全部产线" in q or "所有产线" in q:
            return replace(ctx, line="ALL"), None
        return replace(ctx, line=next(iter(lines), ctx.line)), None

    if lines or re.search("不良率|利用率|工序超时|进度趋势", q):
        return ctx, "季度审计按部门核算，不支持按产线查账。请切换到工艺监控查询产线。"
    # A counted list of identified drives is not a future workload.
    if _business_ids(q):
        listed = re.search(r"(?:这|以下|上述|这几)?([一二两三四1-4])块(?:硬盘|盘)", q)
        if listed:
            count_word = listed[1].translate(str.maketrans("一二两三四", "12234"))
            if int(count_word) != len(_drives(q)):
                return ctx, "盘号数量与所述块数不同，请核对每块硬盘的编号。"
            q = q[: listed.start()] + "硬盘" + q[listed.end() :]
    if re.search(
        r"[零〇一二两三四五六七八九十百千万亿]+(?:元|块)|\d+\s*(?:万|千|百|亿)元|\d\s*(?:到|至|或|~|-|、|和|与)\s*\d+(?:\.\d+)?\s*(?:元|块)",
        _ID.sub(" ", q),
    ):
        return ctx, "无法确定唯一的价格或数量，请用阿拉伯数字标明元和块。"
    if re.search(
        r"材料(?:单价|费|价格|报价)?\s*(?:为|改为|按|从|:)?\s*\d+\s*元|预算(?:总额)?(?:为|改为|是|:)?\s*\d+\s*元",
        q,
    ):
        return ctx, "不支持替换预算额度或直接输入材料费。请提供单盘综合成本。"
    prices, counts = _scenario(q)
    if len(prices) > 1 or len(counts) > 1:
        return ctx, "无法同时应用多个价格或数量，请每次只提供一组试算参数。"
    price = next(iter(prices), Decimal(str(ctx.price)))
    count = next(iter(counts), Decimal(str(ctx.remaining)))
    if (
        not price.is_finite()
        or not 30 <= price <= 90
        or (prices and price.as_tuple().exponent < -2)
    ):
        return ctx, "单盘成本不支持此数值，请输入 30 至 90 元，最多两位小数。"
    if not count.is_finite() or not 0 <= count <= 1200 or count != int(count):
        return ctx, "剩余量不支持此数值，请输入 0 至 1200 之间的整数块数。"
    drives, missing = _resolve_drives(q)
    if missing:
        return ctx, "、".join(
            missing
        ) + " 没有此硬盘记录，无法判断是否异常，请核对编号。"
    if len(drives) > 4:
        return ctx, "一次最多支持四块硬盘，请分批查询。"
    if drives:
        if prices or counts or re.search("预算|结余|超支|季末", q):
            return ctx, "请分开查询已入账凭证与未来预算试算。"
        if re.search(r"(?:和|、|,|/|至|到|-)\s*\d{3,}", _ID.sub(" ", q)):
            return ctx, "无法识别省略前缀的编号，请逐个写明 HD 或 JC。"
    elif re.search(r"(?<![a-z])(?:hd|jc|mat|imp)[- \d]|盘号|工单号", q):
        return ctx, "无法识别凭证，请输入完整盘号或工单号。"
    elif not (
        prices
        or counts
        or re.search(
            "预算|季度|本季|余额|费用|成本|账|价|额度|复核|结余|超支|审计|凭证|异常|预测|拆|剩余|重复|材料",
            q,
        )
    ):
        return ctx, "不支持此审计问题，请查询预算、单价或盘号。"
    return replace(ctx, price=float(price), remaining=int(count)), None


def offline(role: str, state: State) -> AIMessage:
    """Plan bounded parallel calls. Branch on tool metadata, not rendered Chinese text."""
    start = max(
        (i for i, m in enumerate(state.messages) if isinstance(m, HumanMessage)),
        default=-1,
    )
    if start == -1:
        return AIMessage(content="请先输入要核查的问题。")
    question = str(state.messages[start].content)
    q = _text(question)
    results = [m for m in state.messages[start + 1 :] if isinstance(m, ToolMessage)]
    by_name = {m.name: m for m in results}

    def batch(tool, args):
        return AIMessage(
            content="",
            tool_calls=[
                {"name": tool, "args": arg, "id": f"{start}-{tool}-{len(results) + n}"}
                for n, arg in enumerate(args)
            ],
        )

    def call(tool):
        return batch(tool, [{}])

    if role == "monitor":
        if images := image_queries(question):
            if not results:
                return batch("trace_drive_images", images)
            if image_needs_alerts(q) and "inspect_alerts" not in by_name:
                return call("inspect_alerts")
            return AIMessage(
                content="图像追溯补回\n" + "\n".join(str(m.content) for m in results)
            )
        if not results:
            return call("line_summary")
        compare = _compare(q)
        topics = _topics(q) or (list(TOPICS) if compare else [])
        if topics and "metric_history" not in by_name:
            return batch(
                "metric_history",
                [{"metric": t, "compare_lines": compare} for t in topics],
            )
        if "inspect_alerts" not in by_name and (
            by_name["line_summary"].artifact or {}
        ).get("has_alerts"):
            return call("inspect_alerts")
        title = "产线对比" if compare else ("当前窗口复核" if topics else "晨会简报")
    else:
        drives, missing = _resolve_drives(q)
        if missing:
            return AIMessage(content="没有此硬盘记录，无法复核。")
        if drives:
            args = [{"drive_id": d} for d in drives]
            if "drive_cost" not in by_name:
                return batch("drive_cost", args)
            if "audit_exceptions" not in by_name:
                return batch("audit_exceptions", args)
            title = "单盘凭证" if len(drives) == 1 else "逐盘凭证"
        else:
            if not results:
                return call("budget_status")
            if "reprice_plan" not in by_name:
                return call("reprice_plan")
            if "budget_capacity" not in by_name and (
                (by_name["reprice_plan"].artifact or {}).get("over_budget")
                or re.search("上限|最多|额度|多少块|能拆|单价|可拆", q)
            ):
                return call("budget_capacity")
            if "audit_exceptions" not in by_name and re.search(
                "异常|审计|复核|重复|旧价|疑|差异|凭证", q
            ):
                return call("audit_exceptions")
            title = "季度预算复核"
    return AIMessage(content=title + "\n" + "\n".join(str(m.content) for m in results))
