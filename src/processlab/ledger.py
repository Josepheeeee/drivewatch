"""Read a single synthetic departmental snapshot and verify it before reporting."""

import csv
import os
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

DEFAULT_LEDGER = Path(__file__).resolve().parents[2] / "data" / "ledger"
_SCHEMA = {
    "budget": "department as_of budget_fen plan_labor_minutes plan_equipment_minutes "
    "job_count posting_count expense_count rate_count pending_count",
    "expenses": "ref date amount_fen",
    "rates": "version start end labor_hour_fen equipment_hour_fen kit_fen",
    "jobs": "job drive date line labor_minutes equipment_minutes kits rework_of approval",
    "postings": "ref job date amount_fen",
    "pending": "ref job drive date kind amount_fen",
}


def _field(key, value):
    if key in ("rework_of", "approval") and value == "":
        return ""
    if key in ("as_of", "start", "end", "date"):
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value:
            raise ValueError("日期需采用 YYYY-MM-DD")
        return parsed
    if key.endswith(("_fen", "_minutes", "_count")) or key == "kits":
        if not re.fullmatch(r"[0-9]{1,12}", value):
            raise ValueError("需填写非负整数")
        n = int(value)
        if n == 0 and key not in (
            "pending_count",
            "labor_minutes",
            "equipment_minutes",
            "kits",
        ):
            raise ValueError("数值须大于零")
        return n
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", value):
        raise ValueError("编号为空或含无效字符")
    return value


def _rows(folder, name):
    """The first field is the stable identifier. Retries must be byte-equivalent in values."""
    path = folder / f"{name}.csv"
    fields = _SCHEMA[name].split()
    seen = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        if next(reader, None) != fields:
            raise ValueError(f"{path.name} 表头应为 {','.join(fields)}")
        for values in reader:
            source = f"{path.name} 第 {reader.line_num} 行"
            if len(values) != len(fields):
                raise ValueError(f"{source} 列数不符")
            row = {}
            for key, value in zip(fields, values, strict=True):
                try:
                    row[key] = _field(key, value)
                except ValueError as exc:
                    raise ValueError(f"{source} {key} 无效，{exc}") from exc
            ref = row[fields[0]]
            if ref in seen and seen[ref] != row:
                raise ValueError(f"{source} 编号 {ref} 对应多条冲突记录")
            seen[ref] = row
    if not seen and name != "pending":
        raise ValueError(f"{path.name} 没有数据")
    return seen


def quarter(day):
    return (day.month - 1) // 3 + 1


def _rate(rates, day):
    for rate in rates:
        if rate["start"] <= day < rate["end"]:
            return rate
    raise ValueError(f"{day} 缺少生效费率")


def cost(job, rate):
    """Round each positive hourly charge half up to whole fen before summing."""
    return {
        "labor": (job["labor_minutes"] * rate["labor_hour_fen"] + 30) // 60,
        "equipment": (job["equipment_minutes"] * rate["equipment_hour_fen"] + 30) // 60,
        "material": job["kits"] * rate["kit_fen"],
    }


@dataclass
class Ledger:
    budget: dict
    expenses: dict
    rates: list[dict]
    jobs: dict
    postings: dict  # keyed by job, with the original GL reference retained
    pending: dict

    def rate(self, day):
        return _rate(self.rates, day)


def _verify_jobs(ledger):
    primary, approvals = set(), set()
    for job_id, job in ledger.jobs.items():
        if not (job["labor_minutes"] or job["equipment_minutes"] or job["kits"]):
            raise ValueError(f"{job_id} 未记录任何作业消耗")
        ledger.rate(job["date"])
        if not job["rework_of"]:
            if job["approval"] or job["drive"] in primary:
                raise ValueError(f"{job_id} 重复盘号或缺少返工关联")
            primary.add(job["drive"])
            continue
        parent = ledger.jobs.get(job["rework_of"])
        if (
            not parent
            or parent["rework_of"]
            or parent["job"] not in ledger.postings
            or parent["date"] > job["date"]
            or parent["drive"] != job["drive"]
            or not job["approval"]
            or job["approval"] in approvals
        ):
            raise ValueError(f"{job_id} 返工原单或审批无效")
        approvals.add(job["approval"])

    for job_id, posted in ledger.postings.items():
        job = ledger.jobs.get(job_id)
        if not job or posted["date"] < job["date"]:
            raise ValueError(f"{posted['ref']} 关联未知工单 {job_id} 或入账早于作业")
        rate = ledger.rate(job["date"])
        expected = sum(cost(job, rate).values())
        if posted["amount_fen"] != expected:
            raise ValueError(
                f"{posted['ref']} 工单 {job_id} 实际入账 {posted['amount_fen']} 分，"
                f"按 {rate['version']} 应为 {expected} 分，请先对账"
            )

    covered = set(ledger.postings)
    for row in ledger.pending.values():
        if row["kind"] not in ("quote", "charge"):
            raise ValueError(f"{row['ref']} 凭证类型无效")
        job = ledger.jobs.get(row["job"])
        if job and row["drive"] != job["drive"]:
            raise ValueError(f"{row['ref']} 盘号与工单不符")
        if job and row["kind"] == "charge":
            if row["date"] < job["date"]:
                raise ValueError(f"{row['ref']} 待审费用日期早于作业")
            covered.add(job["job"])
    missing = ledger.jobs.keys() - covered
    if missing:
        raise ValueError(f"{min(missing)} 缺少相应总账或待审费用")


def load_ledger(folder: str | Path | None = None) -> Ledger:
    """Validate before use. No caching, fallback to demo, or automatic journal writes."""
    if folder is None:
        folder = os.environ.get("DRIVEWATCH_LEDGER_DIR", DEFAULT_LEDGER)
    if not folder:
        raise ValueError("未指定账本目录")
    try:
        tables = {name: _rows(Path(folder), name) for name in _SCHEMA}
    except (csv.Error, OSError, UnicodeError) as exc:
        raise ValueError(f"账本读取失败，{exc}") from exc
    if len(tables["budget"]) != 1:
        raise ValueError("仅支持单个部门的一份季度快照")
    budget = next(iter(tables["budget"].values()))
    as_of = budget["as_of"]
    start = date(as_of.year, 3 * quarter(as_of) - 2, 1)
    for table, control in (
        ("pending", "pending_count"),
        ("expenses", "expense_count"),
        ("rates", "rate_count"),
        ("jobs", "job_count"),
        ("postings", "posting_count"),
    ):
        if len(tables[table]) != budget[control]:
            raise ValueError(f"{table}.csv 去重后的记录数与 {control} 不符")
    refs = set()
    for table in ("jobs", "expenses", "postings", "pending"):
        for key, row in tables[table].items():
            if not start <= row["date"] <= as_of:
                raise ValueError(f"{table}.csv {key} 超出本季截至日范围")
            if table != "jobs":
                if key in refs:
                    raise ValueError(f"跨表凭证编号重复 {key}")
                refs.add(key)
    rates = sorted(tables["rates"].values(), key=lambda r: r["start"])
    for i, rate in enumerate(rates):
        if rate["start"] >= rate["end"] or (i and rates[i - 1]["end"] > rate["start"]):
            raise ValueError(f"{rate['version']} 费率区间为空或重叠")
    _rate(rates, as_of)
    postings = {}
    for row in tables["postings"].values():
        if row["job"] in postings:
            raise ValueError(f"{row['job']} 已重复入账，需人工核对")
        postings[row["job"]] = row
    ledger = Ledger(
        budget, tables["expenses"], rates, tables["jobs"], postings, tables["pending"]
    )
    _verify_jobs(ledger)
    return ledger
