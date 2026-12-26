import json
from collections import Counter
from decimal import Decimal

import pytest

from processlab.audit import audit_report


def test_baseline_and_ledger():
    report = audit_report()
    assert report == json.loads(json.dumps(report, allow_nan=False))
    assert report == audit_report()
    expected = {
        "budget": 100000,
        "booked": 25600,
        "other": 61000,
        "spent": 86600,
        "balance": 13400,
        "completed": 640,
        "remaining": 320,
        "price": 45,
        "old_price": 40,
        "old_forecast": 99400,
        "forecast": 101000,
        "headroom": -1000,
        "delta": 1600,
    }
    assert {key: report[key] for key in expected} == expected
    rows = report["records"]
    assert len(rows) == len({r["job"] for r in rows}) == 640
    assert {r["id"] for r in rows} == {f"HD-{i:04d}" for i in range(1, 641)}
    assert Counter(r["line"] for r in rows) == {"L01": 320, "L02": 320}
    dates = Counter(r["date"] for r in rows)
    assert len(dates) == 40 and set(dates.values()) == {16}
    assert min(dates) == "2026-04-01" and max(dates) == "2026-05-29"
    assert [item["amount"] for item in report["breakdown"]] == [11520, 8960, 5120]
    for r in rows:
        assert Decimal(str(r["labor"])) == Decimal("1.20") * r["labor_minutes"]
        assert Decimal(str(r["equipment"])) == Decimal("0.80") * r["equipment_minutes"]
        assert sum(
            Decimal(str(r[k])) for k in ("labor", "material", "equipment")
        ) == Decimal(str(r["total"]))
    assert sum(Decimal(str(r["total"])) for r in rows) == report["booked"]


def test_findings_do_not_change_the_ledger():
    report = audit_report()
    duplicate, old_rate = report["findings"]
    for finding, row in zip(report["findings"], report["records"][:2], strict=True):
        assert finding["drive"] == row["id"]
        assert row["job"] in finding["reason"] and finding["id"] in finding["reason"]
    assert duplicate["amount"] == report["records"][0]["total"]
    assert old_rate["amount"] == 1
    assert report["spent"] == report["booked"] + report["other"]


@pytest.mark.parametrize(
    "price,remaining,forecast",
    [
        (30, 0, 86600),
        (30, 320, 96200),
        (40, 335, 100000),
        (45.125, 3, 86735.39),
        (90, 1200, 194600),
    ],
)
def test_repricing_changes_only_future_material(price, remaining, forecast):
    base = audit_report()
    report = audit_report(price, remaining)
    assert report["forecast"] == forecast
    for key in (
        "records",
        "findings",
        "booked",
        "spent",
        "balance",
        "budget",
        "breakdown",
    ):
        assert report[key] == base[key]
    assert report["material_price"] + 26 == pytest.approx(report["price"])
    assert report["headroom"] == pytest.approx(report["budget"] - forecast)


@pytest.mark.parametrize(
    "price", [29.99, 90.01, float("nan"), float("inf"), True, "40", None]
)
def test_bad_price(price):
    with pytest.raises(ValueError):
        audit_report(price)


@pytest.mark.parametrize("remaining", [-1, 1201, 0.5, True, "10", None])
def test_bad_quantity(remaining):
    with pytest.raises(ValueError):
        audit_report(remaining=remaining)
