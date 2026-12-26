"""Read-only review of a single department's synthetic quarterly ledger."""

from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from .ledger import Ledger, cost, load_ledger, quarter


def _price_fen(value: float) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not 30 <= value <= 90
    ):
        raise ValueError("单盘综合成本须在 30 至 90 元之间")
    return int((Decimal(str(value)) * 100).to_integral_value(rounding=ROUND_HALF_UP))


def _finding(row, title, reason, action, fen):
    return {
        "id": row["ref"],
        "drive": row["drive"],
        "title": title,
        "reason": reason,
        "action": action,
        "amount": fen / 100,
    }


def _review(ledger: Ledger):
    """Check pending charges by job and quotes by their job's effective price."""
    seen = {}
    for ref, row in sorted(ledger.pending.items(), key=lambda x: (x[1]["date"], x[0])):
        key = row["job"]
        job = ledger.jobs.get(key)
        amount = row["amount_fen"]
        if not job:
            yield _finding(
                row,
                "关联工单不存在",
                f"凭证 {ref} 指向未知工单 {key}，无法核算。",
                "核对盘号并补齐原工单后重新审核。",
                amount,
            )
            continue
        rate = ledger.rate(job["date"])
        if row["kind"] == "charge":
            expected = sum(cost(job, rate).values())
            existing = ledger.postings.get(key) or seen.get(key)
            seen.setdefault(key, row)
            if existing and amount == existing["amount_fen"]:
                state = "已入账" if key in ledger.postings else "待审"
                yield _finding(
                    row,
                    "疑似重复计费",
                    f"待导入单 {ref} 关联{state}工单 {key}，金额也相同"
                    f"（{amount / 100:.2f} 元），未计入本季支出。",
                    "核对原工单及返工审批，确认是否为重复导入。",
                    amount,
                )
            elif existing or amount != expected:
                title = "同一工单金额冲突" if existing else "工单计费差异"
                other = f"另见 {existing['ref']}，" if existing else ""
                yield _finding(
                    row,
                    title,
                    f"{ref} 关联 {key}，{other}申报 {amount / 100:.2f} 元，"
                    f"按 {rate['version']} 应为 {expected / 100:.2f} 元。",
                    "核对原工单、费率和付款凭证。",
                    abs(amount - (existing["amount_fen"] if existing else expected)),
                )
            continue

        current = rate["kit_fen"]
        if amount == current:
            continue
        prior = next(
            (
                r
                for r in reversed(ledger.rates)
                if r["end"] <= rate["start"] and r["kit_fen"] == amount
            ),
            None,
        )
        label = "一二三四"[quarter(job["date"]) - 1]
        basis = "已按" if key in ledger.postings else "应按"
        reason = f"{key} {basis}{label}季度每套 {current / 100:.2f} 元"
        reason += "入账，" if key in ledger.postings else "核算，"
        reason += f"待核报价 {ref} 为 {amount / 100:.2f} 元"
        if (
            prior
            and prior["start"].year == job["date"].year
            and quarter(prior["start"]) != quarter(job["date"])
        ):
            old_label = "一二三四"[quarter(prior["start"]) - 1]
            reason += f"，与{old_label}季度单价相同。"
        elif prior:
            reason += f"，与 {prior['start']} 生效的 {prior['version']} 单价相同。"
        else:
            reason += f"，未匹配已知历史价格，当前版本为 {rate['version']}。"
        yield _finding(
            row,
            "材料报价疑似沿用旧价" if prior else "材料报价偏离价表",
            reason,
            "复核报价生效日及价表版本，已审定金额保持不变。",
            abs(amount - current),
        )


def _records(ledger: Ledger):
    """Aggregate approved rework into the same physical drive. Never count it twice."""
    rows = {}
    for key, job in sorted(
        ledger.jobs.items(), key=lambda x: (x[1]["date"], bool(x[1]["rework_of"]), x[0])
    ):
        if key not in ledger.postings:
            continue
        drive = job["drive"]
        r = rows.setdefault(
            drive,
            {
                "id": drive,
                "job": "",
                "date": job["date"].isoformat(),
                "line": job["line"],
                "labor_minutes": 0,
                "equipment_minutes": 0,
                "labor": 0,
                "material": 0,
                "equipment": 0,
                "total": 0,
            },
        )
        r["job"] = (r["job"] + " / " + key) if r["job"] else key
        r["labor_minutes"] += job["labor_minutes"]
        r["equipment_minutes"] += job["equipment_minutes"]
        for field, value in cost(job, ledger.rate(job["date"])).items():
            r[field] += value
        r["total"] += ledger.postings[key]["amount_fen"]
    return list(reversed(rows.values()))


def review_ledger(ledger: Ledger) -> dict:
    """Findings depend only on dated vouchers, never on a what-if price."""
    day = ledger.budget["as_of"]
    return {
        "department": ledger.budget["department"],
        "quarter": f"{day.year} Q{quarter(day)}",
        "findings": list(_review(ledger)),
    }


def standard_cost(ledger: Ledger) -> dict:
    cfg = ledger.budget
    day = cfg["as_of"]
    rate = ledger.rate(day)
    return cost(
        {
            "labor_minutes": cfg["plan_labor_minutes"],
            "equipment_minutes": cfg["plan_equipment_minutes"],
            "kits": 1,
        },
        rate,
    )


def default_price() -> float:
    """Open a custom ledger at its approved cost when it cannot support 45."""
    parts = standard_cost(load_ledger())
    fixed = parts["labor"] + parts["equipment"]
    if fixed > 9000:
        raise ValueError("该账本计划人工与设备费合计已超过试算上限 90 元")
    return min(9000, sum(parts.values())) / 100 if fixed > 4500 else 45


def _reserve_scenario(ledger: Ledger, balance: int, remaining: int, price: int) -> dict:
    """Price each unposted job once, only if it is additional to the planned quantity."""
    items = []
    reserved = 0
    for key in sorted(ledger.jobs.keys() - ledger.postings.keys()):
        job = ledger.jobs[key]
        amount = sum(cost(job, ledger.rate(job["date"])).values())
        reserved += amount
        items.append({"job": key, "drive": job["drive"], "estimate": amount / 100})
    left = balance - reserved
    return {
        "items": items,
        "amount": reserved / 100,
        "headroom": (left - remaining * price) / 100,
        "capacity": max(left, 0) // price,
        "price_ceiling": left // remaining / 100 if remaining and left >= 0 else None,
    }


def audit_report(
    price: float = 45, remaining: int = 320, *, ledger_dir: str | Path | None = None
) -> dict:
    """Reprice one kit per future drive. Actuals always come from the reconciled GL."""
    new_price = _price_fen(price)
    if type(remaining) is not int or not 0 <= remaining <= 1200:
        raise ValueError("剩余拆检量须为 0 至 1200 的整数")
    ledger = load_ledger(ledger_dir)
    cfg = ledger.budget
    day = cfg["as_of"]
    rate = ledger.rate(day)
    standard = standard_cost(ledger)
    old_price = sum(standard.values())
    new_material = rate["kit_fen"] + new_price - old_price
    if new_material < 0:
        raise ValueError("指定成本低于计划人工与设备费用之和")
    target = cfg["budget_fen"]
    other = sum(row["amount_fen"] for row in ledger.expenses.values())
    booked = sum(row["amount_fen"] for row in ledger.postings.values())
    rows = _records(ledger)
    totals = {
        key: sum(row[key] for row in rows) for key in ("labor", "material", "equipment")
    }
    spent = booked + other
    forecast = spent + remaining * new_price
    old_forecast = spent + remaining * old_price
    for row in rows:
        for field in (*totals, "total"):
            row[field] /= 100
    return {
        "as_of": day.isoformat(),
        **review_ledger(ledger),
        "budget": target / 100,
        "other": other / 100,
        "booked": booked / 100,
        "spent": spent / 100,
        "balance": (target - spent) / 100,
        "capacity": max(0, target - spent) // new_price,
        "price_ceiling": (target - spent) // remaining / 100
        if remaining and spent <= target
        else None,
        "fixed_price": (standard["labor"] + standard["equipment"]) / 100,
        "completed": len(rows),
        "remaining": remaining,
        "old_price": old_price / 100,
        "price": new_price / 100,
        "old_material_price": rate["kit_fen"] / 100,
        "material_price": new_material / 100,
        "forecast": forecast / 100,
        "old_forecast": old_forecast / 100,
        "delta": (forecast - old_forecast) / 100,
        "headroom": (target - forecast) / 100,
        "unposted": _reserve_scenario(ledger, target - spent, remaining, new_price),
        "breakdown": [
            {"name": name, "amount": totals[key] / 100}
            for key, name in (
                ("labor", "人工费"),
                ("material", "材料费"),
                ("equipment", "设备使用费"),
            )
        ],
        "records": rows,
    }
