"""Independent checks for the SQL calendar, journal dates, and cent reconciliation."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pytest

from processlab.analytics import ledger_trend
from processlab.audit import audit_report
from processlab.ledger import Ledger, load_ledger


def _snapshot(cutoff, postings=(), expenses=()):
    def indexed(entries):
        return {
            idx: {"date": date.fromisoformat(day), "amount_fen": fen}
            for idx, (day, fen) in enumerate(entries)
        }

    return Ledger(
        budget={"as_of": date.fromisoformat(cutoff)},
        expenses=indexed(expenses),
        postings=indexed(postings),
        rates=[],
        jobs={"sample": {"date": date(2024, 2, 1)}},
        pending={"duplicate": {"amount_fen": 999999}},
    )


def test_demo_forecast_does_not_change_actual_spending(monkeypatch):
    monkeypatch.delenv("DRIVEWATCH_LEDGER_DIR", raising=False)
    ledger = load_ledger()
    result = ledger_trend(ledger, audit_report())
    assert len(result) == 59
    assert result == json.loads(json.dumps(result, allow_nan=False))
    assert result == ledger_trend(ledger, audit_report(79.99, 18))
    assert result[0]["date"] == "2026-04-01" and result[0]["spent"] == 640
    assert result[3]["date"] == "2026-04-04" and result[3]["day_booked"] == 0
    assert result[3]["spent"] == result[2]["spent"]
    assert result[14]["day_other"] == 21000
    assert result[-1] == {
        "date": "2026-05-29",
        "day_booked": 640,
        "day_other": 0,
        "booked": 25600,
        "other": 61000,
        "spent": 86600,
    }


def test_same_day_fanout_leap_day_and_missing_days(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    ledger = _snapshot(
        "2024-03-02",
        postings=[("2024-03-02", 101), ("2024-02-29", 1), ("2024-02-29", 1)],
        expenses=[("2024-02-29", 3), ("2024-02-29", 7), ("2024-02-29", 90)],
    )
    rows = ledger_trend(ledger, {"booked": 1.03, "other": 1.00, "spent": 2.03})
    assert len(rows) == 62
    assert rows[0]["date"] == "2024-01-01" and rows[58]["spent"] == 0
    assert rows[59] == {
        "date": "2024-02-29",
        "day_booked": 0.02,
        "day_other": 1,
        "booked": 0.02,
        "other": 1,
        "spent": 1.02,
    }
    assert (
        rows[60]["spent"] == 1.02
        and rows[60]["day_other"] == rows[60]["day_booked"] == 0
    )
    assert rows[61]["spent"] == 2.03
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "start", ["2025-01-01", "2025-04-01", "2025-07-01", "2025-10-01"]
)
def test_quarter_boundaries_and_empty_series(start):
    rows = ledger_trend(_snapshot(start), {"booked": 0, "other": 0, "spent": 0})
    assert rows == [
        {
            "date": start,
            "day_booked": 0,
            "day_other": 0,
            "booked": 0,
            "other": 0,
            "spent": 0,
        }
    ]


@pytest.mark.parametrize("field", ["booked", "other", "spent"])
def test_one_cent_mismatch_or_missing_field_rejects_report(field):
    ledger = _snapshot("2026-10-04", postings=[("2026-10-01", 15)])
    amounts = {"booked": 0.15, "other": 0, "spent": 0.15}
    for value in (None, amounts[field] + 0.01, float("nan")):
        with pytest.raises(ValueError, match=field):
            ledger_trend(ledger, {**amounts, field: value})


def test_inconsistent_date_and_out_of_range_entries():
    audit = {"booked": 0, "other": 0, "spent": 0}
    with pytest.raises(ValueError, match="截至日期"):
        ledger_trend(_snapshot("2026-10-03"), {**audit, "as_of": "2026-10-04"})
    for day in ("2026-09-30", "2026-10-04"):
        with pytest.raises(ValueError, match="跨期"):
            ledger_trend(_snapshot("2026-10-03", expenses=[(day, 1)]), audit)


def test_concurrent_input_snapshots_are_isolated():
    def compute(n):
        ledger = _snapshot("2026-10-03", expenses=[("2026-10-02", n)])
        return ledger_trend(ledger, {"booked": 0, "other": n / 100, "spent": n / 100})[
            -1
        ]["spent"]

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert list(pool.map(compute, range(1, 9))) == [n / 100 for n in range(1, 9)]
