#!/usr/bin/env python3
"""Read-only DriveWatch v3 reconciliation, independent of application and generator."""

import argparse
from collections import Counter
import csv
from datetime import date
from decimal import Decimal, ROUND_HALF_EVEN, ROUND_HALF_UP
import hashlib
import io
import json
from pathlib import Path
import sys

DATA = Path(__file__).resolve().parents[1] / "data"
UNITS, PRICE = 320, 4500  # Explicit scenario, amounts in fen.


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def cny(fen):
    return f"{Decimal(fen) / 100:.2f}"


def parts(job, rate):
    # Common denominator 60, in fen. Keep the numerators exact even for the
    # counterfactual that adds all components before rounding a half-fen tie.
    return (
        int(job["labor_minutes"]) * int(rate["labor_hour_fen"]),
        60 * int(job["kits"]) * int(rate["kit_fen"]),
        int(job["equipment_minutes"]) * int(rate["equipment_hour_fen"]),
    )


def rounded(numerators, mode=ROUND_HALF_UP):
    return [int((Decimal(n) / 60).to_integral_value(rounding=mode)) for n in numerators]


def reconcile(data):
    ledger = data / "large-ledger"
    digests = {}

    def read(name):
        path = (data if name == "large-referrals" else ledger) / f"{name}.csv"
        raw = path.read_bytes()
        digests[path.name] = hashlib.sha256(raw).hexdigest()
        return list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))

    def index(rows, key):
        result = {r[key]: r for r in rows}
        check(len(result) == len(rows) and "" not in result, f"{key} 重复或为空")
        return result

    [budget] = read("budget")
    rates, expenses, pending = read("rates"), read("expenses"), read("pending")
    jobs, gl = index(read("jobs"), "job"), index(read("postings"), "job")
    links = read("large-referrals")
    index([*expenses, *pending, *gl.values()], "ref")
    check(gl.keys() <= jobs.keys(), "入账凭证缺少工单")
    for field, rows in zip(
        ("job", "posting", "rate", "expense", "pending"),
        (jobs, gl, rates, expenses, pending),
        strict=True,
    ):
        check(len(rows) == int(budget[field + "_count"]), f"{field} 行数不符")

    def rate(day):
        matches = [r for r in rates if r["start"] <= day < r["end"]]
        check(len(matches) == 1, f"{day} 应有且仅有一版费率")
        return matches[0]

    totals = [0, 0, 0]
    first, approvals, unposted = set(), set(), {}
    delays, changed, difference = Counter(), Counter(), Counter()
    for key, job in jobs.items():
        if job["rework_of"]:
            parent = jobs[job["rework_of"]]
            check(
                not parent["rework_of"]
                and parent["drive"] == job["drive"]
                and parent["date"] <= job["date"]
                and job["approval"]
                and job["approval"] not in approvals,
                f"{key} 返工依据异常",
            )
            approvals.add(job["approval"])
        else:
            check(job["drive"] not in first, f"{key} 首次盘号重复")
            first.add(job["drive"])
        numerators = parts(job, rate(job["date"]))
        fees = rounded(numerators)
        if key not in gl:
            check(not job["rework_of"], f"{key} 非预期未入账返工")
            unposted[key] = sum(fees)
            continue
        posting = gl[key]
        booked = int(posting["amount_fen"])
        check(sum(fees) == booked, f"{key} 三费复算与总账不一致")
        lag = (
            date.fromisoformat(posting["date"]) - date.fromisoformat(job["date"])
        ).days
        check(0 <= lag <= 3 and posting["date"] <= budget["as_of"], f"{key} 入账日异常")
        delays[lag] += 1
        for i, fee in enumerate(fees):
            totals[i] += fee
        alternatives = {
            "posting_date_rate": sum(rounded(parts(job, rate(posting["date"])))),
            "round_after_sum": rounded([sum(numerators)])[0],
            "half_even_by_component": sum(rounded(numerators, ROUND_HALF_EVEN)),
        }
        for rule, value in alternatives.items():
            changed[rule] += value != booked
            difference[rule] += value - booked

    drives = len({jobs[k]["drive"] for k in gl})
    check(
        (len(jobs), len(first), len(approvals), len(gl), drives)
        == (2748, 2652, 96, 2746, 2650),
        "工单、返工或盘数与 v3 不一致",
    )
    check(unposted == {"JC-7590": 5175, "JC-7629": 5716}, "未过账复算不符")
    check(delays == {0: 1940, 1: 525, 2: 218, 3: 63}, "入账滞后天数不符")
    for rule, count, delta in (
        ("posting_date_rate", 53, 6709),
        ("round_after_sum", 625, -187),
        ("half_even_by_component", 281, -289),
    ):
        check((changed[rule], difference[rule]) == (count, delta), f"{rule} 对照不符")

    evidence = []
    for link in links:
        key = link["job"]
        job = jobs[key]
        [item] = [p for p in pending if p["job"] == key]
        check(
            link["drive"] == job["drive"] == item["drive"]
            and link["line"] == job["line"],
            f"{key} 转检关联不一致",
        )
        expected = int(
            gl[key]["amount_fen"]
            if item["kind"] == "charge"
            else rate(job["date"])["kit_fen"]
        )
        evidence.append(
            dict(
                source=link["source_id"],
                job=key,
                drive=job["drive"],
                posting=gl[key]["ref"],
                posted=cny(gl[key]["amount_fen"]),
                pending=item["ref"],
                submitted=cny(item["amount_fen"]),
                expected=cny(expected),
            )
        )

    booked = sum(totals)
    other = sum(int(e["amount_fen"]) for e in expenses)
    spent = booked + other
    limit = int(budget["budget_fen"])
    balance = limit - spent
    reserve = sum(unposted.values())
    plan = dict(
        labor_minutes=budget["plan_labor_minutes"],
        equipment_minutes=budget["plan_equipment_minutes"],
        kits=1,
    )
    labor, kit, machine = rounded(parts(plan, rate(budget["as_of"])))
    old = labor + kit + machine
    forecast = spent + PRICE * UNITS
    ceiling, capacity = balance // UNITS, balance // PRICE
    check(
        totals == [4731341, 3676381, 2098407]
        and other == 3705144
        and limit == 15600000,
        "三费、其他支出或预算不符",
    )
    check(
        (old, ceiling, capacity, forecast - limit, forecast + reserve - limit)
        == (4027, 4339, 308, 51273, 62164),
        "价格、数量边界或超支复算不符",
    )
    # Use the manifest only for byte identity, never for the accounting inputs.
    manifest = json.loads((ledger / "manifest.json").read_text(encoding="utf-8"))
    check(digests == manifest["sha256"], "七张 CSV 的 SHA-256 摘要与清单不符")
    return {
        "ok": True,
        "synthetic": True,
        "currency": "CNY",
        "as_of": budget["as_of"],
        "counts": dict(
            jobs=len(jobs),
            first_jobs=len(first),
            approved_rework=len(approvals),
            postings=len(gl),
            posted_drives=drives,
            delayed=len(gl) - delays[0],
            delay_days=dict(sorted(delays.items())),
            verified_csv=len(digests),
        ),
        "ledger": dict(
            labor=cny(totals[0]),
            material=cny(totals[1]),
            equipment=cny(totals[2]),
            booked=cny(booked),
            other=cny(other),
            spent=cny(spent),
            budget=cny(limit),
            balance=cny(balance),
        ),
        "unposted": {k: cny(v) for k, v in unposted.items()},
        "referrals": evidence,
        "counterfactuals": {
            k: dict(changed_postings=changed[k], net_minus_booked=cny(difference[k]))
            for k in changed
        },
        "plan": dict(
            units=UNITS,
            old_price=cny(old),
            old_material=cny(kit),
            price=cny(PRICE),
            material=cny(PRICE - labor - machine),
            old_forecast=cny(spent + old * UNITS),
            old_headroom=cny(balance - old * UNITS),
            forecast=cny(forecast),
            delta=cny((PRICE - old) * UNITS),
            overrun=cny(forecast - limit),
            ceiling=cny(ceiling),
            at_ceiling_left=cny(balance - ceiling * UNITS),
            next_cent_overrun=cny((ceiling + 1) * UNITS - balance),
            capacity=capacity,
            at_capacity_left=cny(balance - PRICE * capacity),
            next_drive_overrun=cny(PRICE * (capacity + 1) - balance),
        ),
        "if_unposted_additional_to_plan": dict(
            reserve=cny(reserve),
            forecast=cny(forecast + reserve),
            overrun=cny(forecast + reserve - limit),
            ceiling=cny((balance - reserve) // UNITS),
        ),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="从七张合成 CSV 独立复核 DriveWatch v3 大账本，金额输出为元"
    )
    parser.add_argument(
        "--data",
        type=Path,
        default=DATA,
        help="包含 large-ledger 和 large-referrals.csv 的目录",
    )
    try:
        report = reconcile(parser.parse_args(argv).data)
    except (
        ValueError,
        KeyError,
        TypeError,
        OSError,
        ArithmeticError,
        csv.Error,
    ) as exc:
        print(
            json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False),
            file=sys.stderr,
        )
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
