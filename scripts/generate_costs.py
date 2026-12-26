"""Generate a reproducible synthetic manufacturing ledger in independent processes."""

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import csv
from datetime import date, timedelta
import hashlib
import json
import multiprocessing as mp
import os
from pathlib import Path
import random
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from processlab.audit import audit_report  # noqa: E402
from processlab.ledger import load_ledger  # noqa: E402

AS_OF = date(2026, 5, 29)
RATES = [
    ("Q1-128", "2026-01-01", "2026-04-01", 7025, 4418, 1234),
    ("Q2-401", "2026-04-01", "2026-04-22", 7135, 4510, 1276),
    ("Q2-422", "2026-04-22", "2026-05-15", 7298, 4687, 1308),
    ("Q2-515", "2026-05-15", "2026-07-01", 7463, 4872, 1393),
]
HEADERS = {
    "budget": "department as_of budget_fen plan_labor_minutes plan_equipment_minutes job_count posting_count expense_count rate_count pending_count",
    "expenses": "ref date amount_fen",
    "rates": "version start end labor_hour_fen equipment_hour_fen kit_fen",
    "jobs": "job drive date line labor_minutes equipment_minutes kits rework_of approval",
    "postings": "ref job date amount_fen",
    "pending": "ref job drive date kind amount_fen",
    "large-referrals": "tick line metric source_id job drive",
}


def _charge(day, labor, machine, kits):
    # An independent integer calculation to be checked by the production loader.
    _, _, _, wages, rent, kit = next(v for v in RATES if v[1] <= day < v[2])
    return (wages * labor + 30) // 60 + (rent * machine + 30) // 60 + kit * kits


def _day(day, seed):
    rng = random.Random(f"costs:{seed}:{day.isoformat()}")
    jobs, expenses = [], []
    # A shared shift effect adjusts both workloads. Reruns have shorter durations.
    shift = rng.choice((-6, -3, -1, 0, 2, 4, 6))
    for line, mean in (("L01", 36), ("L02", 30)):
        count = max(14, round(rng.gauss(mean + shift, 4)))
        for _ in range(count):
            hard = rng.random() < (0.12 if line == "L01" else 0.18)
            labor = max(5, round(rng.gauss(21 if hard else 13.5, 3)))
            machine = max(3, round(rng.gauss(16 if hard else 9, 2.5)))
            kits = 2 if hard and rng.random() < 0.25 else 1
            lag = rng.choices((0, 1, 2, 3), weights=(70, 19, 8, 3))[0]
            post = min(day + timedelta(days=lag), AS_OF)
            fee = _charge(day.isoformat(), labor, machine, kits)
            rerun = None
            if rng.random() < (0.11 if hard else 0.022):
                lm, em, qty = (
                    rng.randint(4, 11),
                    rng.randint(2, 8),
                    rng.choice((0, 0, 1)),
                )
                rerun = (lm, em, qty, _charge(day.isoformat(), lm, em, qty))
            jobs.append((line, labor, machine, kits, post, fee, rerun))
    # Other departmental spending is booked in irregular vouchers.
    for _ in range(rng.choice((0, 0, 1, 1, 1, 2))):
        expenses.append(rng.randint(27000, 214900))
    return day, jobs, expenses


def _init_worker(gate):
    global _gate
    _gate = gate


def _shard(days, seed):
    # Force distinct workers for each shard, even for the small demo workload.
    _gate.wait(timeout=30)
    return os.getpid(), [_day(d, seed) for d in days]


def _assemble(chunks):
    tables = {name: [] for name in HEADERS}
    tables["rates"] = list(RATES)
    day_rows = sorted(row for _, chunk in chunks for row in chunk)
    serial = 0
    same_day = {"L01": [], "L02": []}
    for day, jobs, expenses in day_rows:
        for amount in expenses:
            tables["expenses"].append(
                (f"EXP-{701 + len(tables['expenses'])}", day, amount)
            )
        for line, lm, em, qty, post, amount, rerun in jobs:
            serial += 1
            job = f"JC-{5000 + serial}"
            drive = f"HD-{1000 + serial}"
            tables["jobs"].append((job, drive, day, line, lm, em, qty, "", ""))
            if day == AS_OF and not rerun:
                same_day[line].append((job, drive, amount))
                # These two new charges are not in the posted ledger yet.
                if len(same_day[line]) == 3:
                    continue
            tables["postings"].append((f"GL-{5000 + serial}", job, post, amount))
            if rerun:
                lm, em, qty, fee = rerun
                rework = f"RW-{5000 + serial}"
                tables["jobs"].append(
                    (rework, drive, day, line, lm, em, qty, job, f"AP-{5000 + serial}")
                )
                tables["postings"].append((f"GR-{5000 + serial}", rework, post, fee))

    a, b = same_day["L01"], same_day["L02"]
    tables["large-referrals"] = [
        (-2, "L01", "quality", "SIM-L01-05290740-D07", *a[0][:2]),
        (-1, "L02", "process", "SIM-L02-05290750-WO1", *b[0][:2]),
    ]

    def pending(ref, item, kind, amount):
        return (ref, *item[:2], AS_OF, kind, amount)

    tables["pending"] = [
        pending("IMP-871", a[0], "charge", a[0][2]),
        pending("MAT-872", b[0], "quote", RATES[-2][-1]),
        pending("IMP-873", b[1], "charge", b[1][2] + 176),
        pending("MAT-874", a[1], "quote", 1462),
        pending("IMP-875", a[2], "charge", a[2][2] + 95),
        pending("IMP-876", b[2], "charge", b[2][2]),
        pending("MAT-877", a[3], "quote", RATES[-1][-1]),
        pending("IMP-878", ("JC-9499", "HD-9499"), "charge", 3717),
    ]
    spent = sum(p[-1] for p in tables["postings"]) + sum(
        e[-1] for e in tables["expenses"]
    )
    # Deliberately straddle the budget boundary for a controlled price-change scenario.
    current = _charge(AS_OF.isoformat(), 14, 11, 1)
    midpoint = spent + (current + 4500) * 320 // 2
    target = ((midpoint + 25000) // 50000) * 50000
    counts = [
        len(tables[t]) for t in ("jobs", "postings", "expenses", "rates", "pending")
    ]
    tables["budget"] = [("Process", AS_OF, target, 14, 11, *counts)]
    return tables


def generate(out: Path, workers: int = 3, seed: int = 20260529):
    if workers not in (2, 3):
        raise ValueError("使用 2 或 3 个进程")
    ledger_dir, referrals = out / "large-ledger", out / "large-referrals.csv"
    if any(p.exists() or p.is_symlink() for p in (ledger_dir, referrals)):
        raise FileExistsError("目标目录已有大账本或转检表，请使用 --out 指定新目录")
    start = date(2026, 4, 1)
    closed = {date(2026, 4, 6), date(2026, 5, 1), date(2026, 5, 4)}
    days = [start + timedelta(days=k) for k in range((AS_OF - start).days + 1)]
    days = [d for d in days if d.weekday() < 5 and d not in closed]
    ctx = mp.get_context("spawn")
    with ProcessPoolExecutor(
        max_workers=workers,
        mp_context=ctx,
        initializer=_init_worker,
        initargs=(ctx.Barrier(workers),),
    ) as pool:
        work = [pool.submit(_shard, days[i::workers], seed) for i in range(workers)]
        chunks = [w.result() for w in work]
    tables = _assemble(chunks)
    ledger_dir.mkdir(parents=True, exist_ok=False)
    hashes = {}
    for name, rows in tables.items():
        target = referrals if name == "large-referrals" else ledger_dir / f"{name}.csv"
        with target.open("x", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f, lineterminator="\n")
            writer.writerow(HEADERS[name].split())
            writer.writerows(rows)
        hashes[target.name] = hashlib.sha256(target.read_bytes()).hexdigest()
    ledger = load_ledger(ledger_dir)
    report = audit_report(45, 320, ledger_dir=ledger_dir)
    manifest = {
        "synthetic": True,
        "seed": seed,
        "as_of": AS_OF.isoformat(),
        "workdays": len(days),
        "worker_count": len({pid for pid, _ in chunks}),
        "workers": [
            {
                "pid": pid,
                "workdays": len(shard),
                "drives": sum(len(r[1]) for r in shard),
            }
            for pid, shard in chunks
        ],
        "counts": {name: len(rows) for name, rows in tables.items()},
        "approved_rework": sum(bool(j["rework_of"]) for j in ledger.jobs.values()),
        "unposted": sorted(ledger.jobs.keys() - ledger.postings.keys()),
        "delayed_postings": sum(
            p["date"] > ledger.jobs[j]["date"] for j, p in ledger.postings.items()
        ),
        "findings": Counter(f["title"] for f in report["findings"]),
        "scenario_cny": {k: v for k, v in report.items() if type(v) in (int, float)},
        "sha256": hashes,
    }
    with (ledger_dir / "manifest.json").open("x", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)
        f.write("\n")
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="并行生成独立的季度拆检合成账本")
    parser.add_argument(
        "--out", type=Path, default=ROOT / ".runtime" / "synthetic-costs"
    )
    parser.add_argument("--workers", type=int, default=3, choices=(2, 3))
    parser.add_argument("--seed", type=int, default=20260529)
    args = parser.parse_args()
    try:
        result = generate(args.out, args.workers, args.seed)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))
