"""Render one archived DriveWatch snapshot. Never reload live ledgers or decisions."""

from datetime import datetime, time
from io import BytesIO
from math import ceil
from unicodedata import east_asian_width

import xlsxwriter

NAVY = "#153253"
BLUE = "#1F66CF"
TEAL = "#00877F"
ORANGE = "#C26A16"
CNY = '"¥"#,##0.00;[Red]("¥"#,##0.00);"-"'
FONT = "Helvetica Neue"
STATE = {"open": "待复核", "follow_up": "待补证", "closed": "已复核"}
METRICS = (
    ("quality", "不良盘率", "rate"),
    ("resource", "设备利用率", "rate"),
    ("progress", "完成率", "rate"),
    ("process", "超时工单数", "count"),
    ("cost", "抽检均价", "money"),
)


def _formats(wb):
    def make(**kwargs):
        return wb.add_format(
            {
                "font_name": FONT,
                "font_size": 10,
                "font_color": NAVY,
                "valign": "vcenter",
                **kwargs,
            }
        )

    line = {"bottom": 1, "bottom_color": "#E1EAF2"}
    return {
        "title": make(font_size=14, bold=True, bottom=1, bottom_color="#BBD3ED"),
        "tab": make(bold=True, font_color=TEAL),
        "meta": make(font_color="#516D84"),
        "mark": make(font_color="#CCD8E4", align="center"),
        "band": make(bg_color=NAVY, font_color="#FFFFFF", bold=True, indent=1),
        "label": make(bg_color="#EAF1F9", align="center", bold=True, text_wrap=True),
        "text": make(text_wrap=True, align="left", **line),
        "identifier": make(text_wrap=True, align="center", indent=1, **line),
        "money": make(num_format=CNY, align="right", **line),
        "rate": make(num_format="0.00%", align="right", **line),
        "count": make(num_format="#,##0", align="right", **line),
        "date": make(num_format="yyyy-mm-dd", align="center", **line),
        "time": make(num_format="hh:mm", align="center", **line),
        "risk": make(
            font_color="#A4420D", bg_color="#FFF0DD", bold=True, text_wrap=True, **line
        ),
        "good": make(
            font_color="#006D62", bg_color="#E4F5F1", bold=True, text_wrap=True, **line
        ),
        "decision": make(
            num_format=CNY, align="right", bg_color="#EDF7F7", bold=True, **line
        ),
        "warn": make(bg_color="#FFF0DD", font_color="#9E3F08", bold=True),
    }


def _sheet(wb, f, tab, title, widths, tag, *, header=6, color=TEAL):
    sheet = wb.add_worksheet(tab)
    sheet.hide_gridlines(2)
    sheet.set_tab_color(color)
    sheet.set_zoom(90)
    sheet.set_landscape()
    sheet.set_paper(9)
    sheet.fit_to_pages(1, int(tab in ("季度预算", "生产趋势")))
    sheet.set_margins(0.32, 0.32, 0.45, 0.46)
    sheet.set_footer("&LDriveWatch   &A&R&P / &N")
    sheet.set_default_row(20)
    sheet.set_row(0, 7)
    sheet.set_row(1, 29)
    sheet.set_row(3, 7)
    sheet.set_column(0, 0, 2)
    for i, width in enumerate(widths, 1):
        sheet.set_column(i, i, width)
    sheet.write_string(1, 1, title, f["title"])
    for i in range(2, len(widths) + 1):
        sheet.write_blank(1, i, None, f["title"])
    sheet.write_string(2, 1, tab, f["tab"])
    sheet.write_string(2, 2, tag, f["meta"])
    sheet.freeze_panes(header, 2)
    sheet.repeat_rows(0, header - 1)
    return sheet


def _band(ws, f, row, last, text):
    ws.set_row(row, 23)
    ws.write_string(row, 0, "x", f["mark"])
    ws.write_string(row, 1, text, f["band"])
    for col in range(2, last + 1):
        ws.write_blank(row, col, None, f["band"])


def _header(ws, f, row, labels):
    ws.set_row(row, 30)
    for col, label in enumerate(labels, 1):
        ws.write_string(row, col, label, f["label"])


def _value(ws, f, row, col, value, kind="text"):
    if value is None:
        ws.write_blank(row, col, None, f[kind])
    elif isinstance(value, str):
        # Never let a note, identifier, title or URL enter Excel's formula parser.
        ws.write_string(row, col, value, f[kind])
    elif isinstance(value, (datetime, time)):
        ws.write_datetime(row, col, value, f[kind])
    else:
        ws.write_number(row, col, value / 100 if kind == "rate" else value, f[kind])


def _table(wb, f, tab, title, tag, caption, fields, rows):
    widths = [col[1] for col in fields]
    ws = _sheet(wb, f, tab, title, widths, tag)
    _band(ws, f, 4, len(fields), caption)
    _header(ws, f, 5, [field[0] for field in fields])
    if not rows:
        ws.write_string(6, 1, "此快照无相关记录", f["meta"])
        return
    ws.autofilter(5, 1, 5 + len(rows), len(fields))
    for i, items in enumerate(rows, 6):
        lines = 1
        for j, (value, (_, width, kind)) in enumerate(
            zip(items, fields, strict=True), 1
        ):
            if kind == "state":
                kind = "good" if value == "已复核" else "risk"
            if isinstance(value, str):
                # CJK glyphs occupy roughly two Latin columns. Preserve manual line breaks.
                lines = max(
                    lines,
                    sum(
                        max(
                            1,
                            ceil(
                                sum(
                                    2 if east_asian_width(ch) in "WFA" else 1
                                    for ch in part
                                )
                                / max(1, width - 3)
                            ),
                        )
                        for part in value.split("\n")
                    ),
                )
            _value(ws, f, i, j, value, kind)
        ws.set_row(i, min(408, max(33, lines * 17 + 8)))


def _chart(
    wb, dest, anchor, source, end, title, series, *, fmt="0%", daily=False, width=495
):
    chart = wb.add_chart({"type": "line"})
    font = {"name": FONT, "size": 10, "color": NAVY}
    chart.set_title({"name": title, "name_font": {**font, "bold": True}})
    chart.set_size({"width": width, "height": 250})
    chart.set_chartarea({"border": {"color": "#DCE7EF"}, "fill": {"color": "#FFFFFF"}})
    chart.set_plotarea({"border": {"none": True}})
    chart.set_legend({"position": "top", "font": font})
    chart.set_x_axis(
        {
            "num_font": font,
            "num_format": "mm-dd" if daily else "hh:mm",
            "interval_unit": max(1, ceil((end - 5) / 6)),
            "major_gridlines": {"visible": False},
            "major_tick_mark": "none",
            "label_position": "low",
            "line": {"color": "#CBDAEA"},
        }
    )
    chart.set_y_axis(
        {
            "num_font": font,
            "num_format": fmt,
            "min": 0,
            "major_gridlines": {"visible": True, "line": {"color": "#EDF1F6"}},
            "major_tick_mark": "none",
            "line": {"none": True},
        }
    )
    for name, col, color in series:
        line = {"color": color, "width": 2}
        if color == ORANGE:
            line.update(dash_type="dash", width=1.5)
        chart.add_series(
            {
                "name": name,
                "categories": [source, 6, 1, end, 1],
                "values": [source, 6, col, end, col],
                "line": line,
                "marker": {"type": "circle", "size": 5}
                if end == 6
                else {"type": "none"},
            }
        )
    dest.insert_chart(anchor, chart, {"x_offset": 2, "y_offset": 3})


def _daily(wb, f, tag, report):
    ws = _sheet(
        wb, f, "逐日入账", "本季度入账与累计支出", [18, 20, 20, 20, 20, 20, 20], tag
    )
    _band(
        ws,
        f,
        4,
        7,
        "按实际入账日汇总，单位为人民币元。累计支出不含待审费用和未来计划。",
    )
    _header(
        ws,
        f,
        5,
        [
            "入账日",
            "当日拆检",
            "当日其他",
            "累计拆检",
            "累计其他",
            "累计支出",
            "季度预算",
        ],
    )
    daily = report.get("daily") or []
    if not daily:
        ws.write_string(6, 1, "该归档未包含逐日明细。", f["meta"])
        return
    for row, day in enumerate(daily, 6):
        _value(ws, f, row, 1, datetime.fromisoformat(day["date"]), "date")
        for col, key in enumerate(
            ("day_booked", "day_other", "booked", "other", "spent"), 2
        ):
            _value(ws, f, row, col, day[key], "money")
        ws.write_formula(
            row, 7, "='季度预算'!$B$7", f["money"], report["audit"]["budget"]
        )
    ws.autofilter(5, 1, 5 + len(daily), 7)


def _trends(wb, f, tag, lines):
    ws = _sheet(wb, f, "生产趋势", "两线生产指标与窗口趋势", [14] + [13.5] * 11, tag)
    data = [{m["id"]: m for m in line["metrics"]} for line in lines]
    labels = ["窗口结束"]
    for _, name, _ in METRICS:
        labels.extend([line["line"] + "\n" + name for line in lines])
    _band(
        ws,
        f,
        4,
        12,
        "每个窗口 10 分钟。均价以元计，超时以单计。两条线各自按单线阈值判断。",
    )
    _header(ws, f, 5, labels + ["不良盘率\n上限"])
    times = [p["time"] for p in data[0]["quality"]["history"]]
    for i, t in enumerate(times, 6):
        _value(ws, f, i, 1, datetime.strptime(t, "%H:%M").time(), "time")
        _value(ws, f, i, 12, data[0]["quality"]["target"], "rate")
    for group, (key, _, kind) in enumerate(METRICS):
        for ix, metrics in enumerate(data):
            if [p["time"] for p in metrics[key]["history"]] != times:
                raise ValueError("产线指标的历史窗口未对齐")
            for i, p in enumerate(metrics[key]["history"], 6):
                _value(ws, f, i, 2 + group * 2 + ix, p["value"], kind)
    if times:
        # Include the chart rows below the populated cells in printed exports.
        ws.print_area("A1:M41")
        for col, anchor, name, fmt in [
            (4, "B20", "设备利用率", "0%"),
            (6, "H20", "完成率", "0%"),
            (8, "B31", "超时工单数（单）", "0"),
            (10, "H31", "抽检单盘均价（元）", "#,##0"),
        ]:
            _chart(
                wb,
                ws,
                anchor,
                ws.name,
                5 + len(times),
                name,
                [("L01", col, BLUE), ("L02", col + 1, TEAL)],
                fmt=fmt,
                width=543,
            )
    return len(times)


def _overview(ws, wb, f, report, n):
    a = report["audit"]
    lines = report["lines"]
    _band(
        ws,
        f,
        4,
        8,
        f"{a['quarter']}    截至 {a['as_of']}    部门 {a.get('department', '')}    金额单位为人民币元",
    )
    _header(
        ws,
        f,
        5,
        [
            "季度预算",
            "拆检入账",
            "其他支出",
            "已用金额",
            "账面余额",
            "入账盘数（块）",
            "活动预警（条）",
            "待处理（项）",
        ],
    )
    for col, key in enumerate(("budget", "booked", "other"), 1):
        _value(ws, f, 6, col, a[key], "money")
    ws.write_formula("E7", "=SUM(C7:D7)", f["money"], a["spent"])
    ws.write_formula("F7", "=B7-E7", f["decision"], a["balance"])
    _value(ws, f, 6, 6, a["completed"], "count")
    _value(ws, f, 6, 7, sum(len(line["alerts"]) for line in lines), "count")
    _value(
        ws,
        f,
        6,
        8,
        sum(item["state"] != "closed" for item in report["reviews"]),
        "count",
    )
    _band(
        ws,
        f,
        8,
        8,
        "季末预测    仅改变剩余计划的材料单价，假设没有其他新增支出。负结余表示超支。",
    )
    _header(
        ws,
        f,
        9,
        [
            "方案",
            "单盘成本",
            "剩余量（块）",
            "后续支出",
            "预计总支出",
            "预计结余",
            "单套材料价",
            "预算可拆（块）",
        ],
    )
    for r, old in ((11, True), (12, False)):
        price = a["old_price" if old else "price"]
        forecast = a["old_forecast" if old else "forecast"]
        ws.write_string(r - 1, 1, "原方案" if old else "试算方案", f["text"])
        _value(ws, f, r - 1, 2, price, "money")
        if old:
            _value(ws, f, r - 1, 3, a["remaining"], "count")
        else:
            ws.write_formula("D12", "=D11", f["count"], a["remaining"])
        ws.write_formula(
            f"E{r}", f"=ROUND(C{r}*D{r},2)", f["money"], round(forecast - a["spent"], 2)
        )
        ws.write_formula(f"F{r}", f"=$E$7+E{r}", f["decision"], forecast)
        ws.write_formula(
            f"G{r}",
            f"=ROUND($B$7-F{r},2)",
            f["decision"],
            round(a["budget"] - forecast, 2),
        )
        _value(
            ws,
            f,
            r - 1,
            7,
            a.get("old_material_price" if old else "material_price"),
            "money",
        )
        if price > 0:
            cap = max(0, round(a["balance"] * 100)) // round(price * 100)
            ws.write_formula(
                f"I{r}",
                f"=INT(MAX(0,ROUND($F$7*100,0))/ROUND(C{r}*100,0))",
                f["count"],
                cap,
            )
    ws.conditional_format(
        "G11:G12", {"type": "cell", "criteria": "<", "value": 0, "format": f["warn"]}
    )
    days = report.get("daily") or []
    if days:
        _chart(
            wb,
            ws,
            "B14",
            "逐日入账",
            5 + len(days),
            "部门累计入账（元）",
            [("累计支出", 6, BLUE), ("拆检入账", 4, TEAL), ("季度预算", 7, ORANGE)],
            daily=True,
            fmt="#,##0",
        )
    else:
        ws.write_string("B14", "该归档未包含日累计曲线。", f["meta"])
    if n:
        _chart(
            wb,
            ws,
            "F14",
            "生产趋势",
            5 + n,
            "两线不良盘率",
            [("L01", 2, BLUE), ("L02", 3, TEAL), ("预警上限", 12, ORANGE)],
        )
    _band(ws, f, 24, 8, "当前工艺窗口    抽检费用只用于工艺监控，不再计入部门账。")
    _header(
        ws,
        f,
        25,
        [
            "产线",
            "不良盘率",
            "设备利用率",
            "完成率",
            "超时工单（单）",
            "抽检均价",
            "预警数",
            "窗口结束",
        ],
    )
    for row, line in enumerate(lines, 26):
        metrics = {m["id"]: m for m in line["metrics"]}
        _value(ws, f, row, 1, line["line"])
        for col, (mid, _, kind) in enumerate(METRICS, 2):
            _value(ws, f, row, col, metrics[mid]["value"], kind)
        _value(ws, f, row, 7, len(line["alerts"]), "count")
        ws.write_string(row, 8, line["as_of"][-5:], f["identifier"])
    _band(ws, f, 29, 8, "已入账拆检费用构成    预算上限按分向下取整。")
    _header(
        ws,
        f,
        30,
        [x["name"] for x in a["breakdown"]]
        + ["拆检合计", "预测支出变化", "单盘价上限", "账本标识", "数据标识"],
    )
    for col, part in enumerate(a["breakdown"], 1):
        _value(ws, f, 31, col, part["amount"], "money")
    ws.write_formula("E32", "=SUM(B32:D32)", f["money"], a["booked"])
    ws.write_formula("F32", "=F12-F11", f["money"], a["delta"])
    _value(ws, f, 31, 6, a.get("price_ceiling"), "money")
    ws.write_string(31, 7, report.get("ledger_fingerprint") or "", f["identifier"])
    ws.write_string(31, 8, report.get("dataset_id") or "", f["identifier"])
    ws.set_row(31, 38)
    if (extra := a.get("unposted")) and extra["items"]:
        _band(
            ws,
            f,
            32,
            8,
            "情景补充    仅在未入账工单不含于剩余计划时额外预留，按作业日费率复算。负结余表示超支。",
        )
        _header(
            ws,
            f,
            33,
            ["未入账单数", "额外预留", "预留后结余", "单盘上限", "最多可拆（块）"],
        )
        for col, (value, kind) in enumerate(
            [
                (len(extra["items"]), "count"),
                (extra["amount"], "money"),
                (extra["headroom"], "money"),
                (extra["price_ceiling"], "money"),
                (extra["capacity"], "count"),
            ],
            1,
        ):
            _value(ws, f, 34, col, value, kind)
        ws.print_area("A1:I35")
    else:
        ws.print_area("A1:I32")


def _evidence(wb, f, tag, report):
    _table(
        wb,
        f,
        "转检关联",
        "异常来源与总账凭证",
        tag,
        "转检关联仅供核查，不推断因果。金额为空表示尚未入账。",
        [
            ("产线", 13, "text"),
            ("告警或来源编号", 29, "text"),
            ("原始记录编号", 26, "text"),
            ("工单", 16, "text"),
            ("盘号", 16, "text"),
            ("总账凭证", 16, "text"),
            ("入账金额", 17, "money"),
            ("状态", 14, "text"),
        ],
        [
            (
                x["line"],
                x["alert_id"],
                x["source_id"],
                x["job"],
                x["drive"],
                x["ref"],
                x["amount"],
                x["status"],
            )
            for x in report["links"]
        ],
    )
    findings = {x["id"]: x for x in report["audit"]["findings"]}
    alerts = {a["id"]: a for line in report["lines"] for a in line["alerts"]}
    rows = []
    for item in report["reviews"]:
        ref = item["ref"]
        detail = findings.get(ref) if item["kind"] == "audit" else alerts.get(ref)
        detail = detail or {}
        rows.append(
            (
                ref,
                item["title"],
                item["detail"],
                detail.get("drive", ""),
                detail.get("amount"),
                detail.get("action", ""),
                STATE[item["state"]],
                item["note"],
                item["version"],
                item["updated_at"],
                item["id"],
            )
        )
    _table(
        wb,
        f,
        "人工复核",
        "工艺预警与待审费用",
        tag,
        "待审金额为疑似重复金额或报价差异，未计入已用金额。备注与状态以本次归档为准。",
        [
            ("事件或凭证编号", 26, "text"),
            ("复核项", 22, "text"),
            ("证据说明", 42, "text"),
            ("盘号", 14, "text"),
            ("待审金额（元）", 16, "money"),
            ("复核建议", 36, "text"),
            ("处理状态", 14, "state"),
            ("备注", 36, "text"),
            ("版本", 10, "count"),
            ("时间（UTC）", 25, "text"),
            ("复核编号", 30, "text"),
        ],
        rows,
    )
    _table(
        wb,
        f,
        "工艺证据",
        "当前窗口的单线指标与原始证据",
        tag,
        "预警按未舍入的单线指标判定，抽检费用与审计账分开核算。",
        [
            ("产线", 12, "text"),
            ("指标", 19, "text"),
            ("数值", 15, "text"),
            ("预警条件", 17, "text"),
            ("状态", 14, "text"),
            ("窗口明细", 38, "text"),
            ("告警编号", 25, "text"),
            ("原始证据", 48, "text"),
        ],
        _metric_rows(report),
    )


def _metric_rows(report):
    rows = []
    for line in report["lines"]:
        alerts = {a["metric"]: a for a in line["alerts"]}
        for m in line["metrics"]:
            a = alerts.get(m["id"], {})
            rule = (
                ("高于 " if m["direction"] == "above" else "低于 ")
                + str(m["target"])
                + m["unit"]
            )
            rows.append(
                (
                    line["line"],
                    m["name"],
                    str(m["value"]) + m["unit"],
                    rule,
                    "预警" if a else "正常",
                    m["detail"],
                    a.get("id", ""),
                    "\n".join(a.get("evidence", [])),
                )
            )
    return rows


def render_xlsx(rid: str, report: dict) -> bytes:
    """Serialize only the archived payload. No file, database or network access."""
    stream = BytesIO()
    opts = {"in_memory": True, "strings_to_formulas": False, "strings_to_urls": False}
    with xlsxwriter.Workbook(stream, opts) as wb:
        wb.set_properties(
            {
                "title": "DriveWatch 工艺与预算日报",
                "subject": rid,
                "author": "DriveWatch",
                "created": datetime.fromisoformat(report["as_of"]),
            }
        )
        tag = f"{report['as_of']}    {report['source']}    日报编号 {rid}"
        f = _formats(wb)
        ws = _sheet(
            wb, f, "季度预算", "DriveWatch 工艺与预算日报", [18] * 8, tag, color=NAVY
        )
        ws.activate()
        n = _trends(wb, f, tag, report["lines"])
        _daily(wb, f, tag, report)
        _overview(ws, wb, f, report, n)
        _evidence(wb, f, tag, report)
    return stream.getvalue()
