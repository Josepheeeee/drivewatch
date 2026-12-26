"""One reproducible statement per shift snapshot, with independent accounting evidence."""

import csv
import io
import os
import json
from hashlib import sha256
from pathlib import Path
from datetime import datetime, timezone


from processlab.ledger import DEFAULT_LEDGER, load_ledger
from processlab.analytics import ledger_trend
from processlab.monitor import window_records, monitor_report

ROOT = Path(__file__).resolve().parents[2]
STATES = {"open": "待复核", "follow_up": "待补证", "closed": "已复核"}


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def digest(data):
    return sha256(
        json.dumps(data, sort_keys=True, ensure_ascii=False, default=str).encode()
    ).hexdigest()[:20]


def external():
    return any(
        os.getenv(k)
        for k in (
            "DRIVEWATCH_LEDGER_DIR",
            "DRIVEWATCH_MONITOR_DIR",
            "DRIVEWATCH_REFERRALS",
        )
    )


def pilot_inputs():
    """Recognise only the bundled demonstration with its own referral table."""
    shipped = ROOT / "data" / "large-ledger"
    return (
        Path(os.getenv("DRIVEWATCH_LEDGER_DIR", "")).resolve() == shipped.resolve()
        and not os.getenv("DRIVEWATCH_MONITOR_DIR")
        and Path(os.getenv("DRIVEWATCH_REFERRALS", "")).resolve()
        == (ROOT / "data/large-referrals.csv").resolve()
    )


def dataset_id():
    """Content, not local paths or mtimes, identifies an input revision."""
    ledger = Path(os.getenv("DRIVEWATCH_LEDGER_DIR", DEFAULT_LEDGER))
    paths = [
        ledger / f"{key}.csv"
        for key in ("budget", "expenses", "rates", "jobs", "postings", "pending")
    ]
    if folder := os.getenv("DRIVEWATCH_MONITOR_DIR"):
        paths.extend(
            Path(folder) / f"{key}.csv"
            for key in ("plans", "units", "orders", "devices")
        )
    else:
        paths.append(Path(__file__).with_name("monitor.py"))
    if custom := os.getenv("DRIVEWATCH_REFERRALS"):
        paths.append(Path(custom))
    elif not external():
        paths.append(ROOT / "data/referrals.csv")
    inputs = []
    for path in paths:
        try:
            with path.open("rb") as stream:
                inputs.append((path.name, sha256(stream.read()).hexdigest()))
        except OSError as exc:
            raise ValueError(f"{path.name} 缺失或无法读取") from exc
    return digest([external(), inputs])


def referrals(tick, lines, ledger):
    custom = os.getenv("DRIVEWATCH_REFERRALS")
    # A modified dataset must supply its own source-to-job mapping.
    if external() and not custom:
        return []
    path = Path(custom) if custom else ROOT / "data/referrals.csv"
    joined = {}
    if not path.is_file():
        raise ValueError("缺少转检关联表")
    fields = "tick,line,metric,source_id,job,drive".split(",")
    with path.open(encoding="utf-8-sig", newline="") as f:
        r = csv.DictReader(f)
        if r.fieldnames != fields:
            raise ValueError("转检关联表列名与约定不符")
        for n, row in enumerate(r, 2):
            err = f"转检表第 {n} 行"
            if None in row or not all(row.values()):
                raise ValueError(err + "字段不全")
            try:
                t = int(row["tick"])
            except ValueError:
                raise ValueError(err + "窗口编号无效") from None
            if not -11 <= t <= 48:
                raise ValueError(err + "窗口越界")
            if t > tick:
                continue
            line, metric, uid, job_key, drive = (row[k] for k in fields[1:])
            job = ledger.jobs.get(job_key)
            if not job or job["line"] != line or job["drive"] != drive:
                raise ValueError(err + "工单、产线或盘号不匹配")
            w = window_records(t, line)
            if job["date"].isoformat() != w["as_of"][:10]:
                raise ValueError(err + "作业日不匹配")
            if metric == "quality":
                valid = {u["id"] for u in w["units"] if u["fault"]}
            elif metric == "process":
                valid = {o["id"] for o in w["open_orders"] if o["wait_minutes"] > 30}
            else:
                raise ValueError(err + "只支持不良盘或超时工单转检")
            if uid not in valid:
                raise ValueError(err + "原始记录未见所述异常")
            if uid in joined and joined[uid]["job"] != job_key:
                raise ValueError(err + "同一来源重复指向不同工单")
            # Link an *event* if a rule actually fired, never infer it solely from the line.
            matching = next(
                (
                    a
                    for m in lines
                    for a in m["alerts"]
                    if a["line"] == line
                    and a["metric"] == metric
                    and a["time"] <= w["as_of"]
                ),
                None,
            )
            posted = ledger.postings.get(job_key)
            joined[uid] = dict(
                alert_id=matching["id"] if matching else uid,
                source_id=uid,
                line=line,
                job=job_key,
                drive=drive,
                ref=posted["ref"] if posted else "待入账",
                amount=posted["amount_fen"] / 100 if posted else None,
                status="已入账" if posted else "待入账",
                reason=("不良盘转检" if metric == "quality" else "超时工单转检")
                + " · "
                + uid,
            )
    return list(joined.values())


def tables(db):
    db.execute("""CREATE TABLE IF NOT EXISTS decisions(
      id TEXT,version INTEGER,state TEXT,note TEXT,updated_at TEXT,
      item_json TEXT,PRIMARY KEY(id,version))""")
    db.execute("""CREATE TABLE IF NOT EXISTS statements(
      id TEXT PRIMARY KEY,payload TEXT,created_at TEXT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS investigations(
      id TEXT PRIMARY KEY,payload TEXT,created_at TEXT)""")


def review_items(db, lines, audit, source):
    keyed = []
    for m in lines:
        for a in m["alerts"]:
            # A decision applies to one evidence snapshot. Updated observations reopen it.
            keyed.append(("monitor", a["id"], a["title"], a["reason"], a))
    for f in audit["findings"]:
        keyed.append(("audit", f["id"], f["title"], f["reason"], f))
    result = []
    for kind, ref, title, detail, evidence in keyed:
        k = kind + "-" + digest([source, audit["quarter"], ref, evidence])
        row = db.execute(
            "SELECT version,state,note,updated_at FROM decisions WHERE id=? ORDER BY version DESC LIMIT 1",
            (k,),
        ).fetchone()
        result.append(
            dict(
                id=k,
                ref=ref,
                kind=kind,
                title=title,
                detail=detail,
                version=row[0] if row else 0,
                state=row[1] if row else "open",
                note=row[2] if row else "",
                updated_at=row[3] if row else "",
            )
        )
    return result


def make_report(db, tick, audit, source):
    lines = [monitor_report(tick, line) for line in ("L01", "L02")]
    ledger = load_ledger()
    links = referrals(tick, lines, ledger)
    items = review_items(db, lines, audit, source)
    subset = {k: v for k, v in audit.items() if k != "records"}
    snapshot = {
        "as_of": lines[0]["as_of"],
        "lines": lines,
        "links": links,
        "daily": ledger_trend(ledger, audit),
        "reviews": items,
        "audit": subset,
        "ledger_fingerprint": digest(audit["records"]),
        "dataset_id": source,
        "source": "外部快照" if external() and not pilot_inputs() else "合成样本",
    }
    rid = "DW-" + digest(snapshot)
    db.execute(
        "INSERT OR IGNORE INTO statements VALUES(?,?,?)",
        (rid, json.dumps(snapshot, ensure_ascii=False), stamp()),
    )
    return {k: v for k, v in snapshot.items() if k != "audit"} | {
        "id": rid,
        "csv_url": f"/api/reports/{rid}.csv",
        "xlsx_url": f"/api/reports/{rid}.xlsx",
    }


def render_csv(rid, report):
    out = io.StringIO(newline="")
    w = csv.writer(out)

    def row(*cells):
        def safe(v):
            if isinstance(v, str) and v.lstrip().startswith(("=", "@", "-", "+")):
                return "'" + v
            return v

        w.writerow([safe(c) for c in cells])

    row(
        "工艺与预算日报",
        rid,
        report["source"],
        report["as_of"],
        report["audit"].get("department", ""),
        report.get("dataset_id", ""),
    )
    row("产线", "指标", "当前值", "单位", "单线阈值", "告警条件", "明细")
    for m in report["lines"]:
        for x in m["metrics"]:
            row(
                m["line"],
                x["name"],
                x["value"],
                x["unit"],
                x["target"],
                "高于" if x["direction"] == "above" else "低于",
                x["detail"],
            )
    row("监控抽检费用不另计入部门账。转检关联不代表费用归因。")
    a = report["audit"]
    row(
        "季度",
        "截至日期",
        "预算",
        "已用",
        "账面余额",
        "剩余计划",
        "单盘试算",
        "预计支出",
        "预计结余（负数为超支）",
    )
    row(
        *(
            a[k]
            for k in (
                "quarter",
                "as_of",
                "budget",
                "spent",
                "balance",
                "remaining",
                "price",
                "forecast",
                "headroom",
            )
        )
    )
    row(
        "已入账独立盘数",
        "人工费",
        "材料费",
        "设备使用费",
        "拆检入账合计",
        "部门其他支出",
        "原方案单盘价",
        "原方案季末预测",
    )
    row(
        a["completed"],
        *(v["amount"] for v in a["breakdown"]),
        a["booked"],
        a["other"],
        a["old_price"],
        a["old_forecast"],
    )
    if "capacity" in a:
        row("按试算价最多可拆（块）", "保留余量的单盘上限（元）", "说明")
        row(a["capacity"], a["price_ceiling"], "假设无其他新增支出，数量和分均向下取整")
    if (extra := a.get("unposted")) and extra["items"]:
        row(
            "计划外另计的假设",
            "按作业日费率预留（元）",
            "预留后预计结余（负数为超支）",
            "预留后单盘上限",
            "预留后最多可拆",
        )
        row(
            "未入账工单不在剩余计划内时",
            extra["amount"],
            extra["headroom"],
            extra["price_ceiling"],
            extra["capacity"],
        )
        row("未入账工单", "盘号", "复算金额（元）")
        for item in extra["items"]:
            row(item["job"], item["drive"], item["estimate"])
    row("告警或来源", "源记录", "工单", "盘号", "总账凭证", "该工单已入账金额", "状态")
    for x in report["links"]:
        row(
            *(
                x[k]
                for k in (
                    "alert_id",
                    "source_id",
                    "job",
                    "drive",
                    "ref",
                    "amount",
                    "status",
                )
            )
        )
    row("编号", "复核项", "说明", "处理状态", "备注", "版本", "复核时间 UTC")
    for x in report["reviews"]:
        row(
            x["ref"],
            x["title"],
            x["detail"],
            STATES[x["state"]],
            x["note"],
            x["version"],
            x["updated_at"],
        )
    if report.get("daily"):
        row("日期", "当日拆检", "当日其他", "累计拆检", "累计其他", "累计支出")
        for day in report["daily"]:
            row(
                *(
                    day[k]
                    for k in (
                        "date",
                        "day_booked",
                        "day_other",
                        "booked",
                        "other",
                        "spent",
                    )
                )
            )
    return out.getvalue().encode("utf-8-sig")
