"""Local monitor CSVs must reconcile, including when they disagree with the demo."""

import csv
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from processlab.monitor import monitor_report, window_records
from processlab.monitor_input import MonitorInputError, load_monitor_csv


def _save(folder, tables):
    for name, rows in tables.items():
        with (folder / f"{name}.csv").open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)


@pytest.fixture
def tables(tmp_path, monkeypatch):
    data = {name: [] for name in ("plans", "devices", "orders", "units")}
    for tick in range(-11, 1):
        for line, count in (("L01", 2), ("L02", 3)):
            stamp = datetime(2026, 4, 28, 8) + timedelta(minutes=10 * tick)
            keys = dict(window_id=f"WIN-{tick}-{line}", tick=tick, line=line,
                        as_of=stamp.strftime("%Y-%m-%d %H:%M"))
            data["plans"].append(dict(**keys, plan=4))
            data["devices"].append(dict(**keys, id="EQ1", busy_seconds=480))
            data["orders"].append(dict(**keys, id="WO1", wait_minutes=30 if line == "L01" else 31))
            for i in range(count):
                data["units"].append(dict(
                    **keys, id=f"D{i}", fault="E2" if line == "L01" and i == 1 and tick == 0 else "",
                    labor_cents=100 if i == 0 else "", equipment_cents=0 if i == 0 else "",
                    material_cents=(200 if line == "L01" else 400) if i == 0 else "",
                ))
    monkeypatch.setenv("DRIVEWATCH_MONITOR_DIR", str(tmp_path))
    return data


def test_exported_demo_matches_full_replay(monkeypatch):
    monkeypatch.delenv("DRIVEWATCH_MONITOR_DIR", raising=False)
    sample = window_records(0, "L02")
    expected = monitor_report(48)
    monkeypatch.setenv("DRIVEWATCH_MONITOR_DIR", str(Path(__file__).resolve().parents[1] / "demo-data"))
    assert window_records(0, "L02") == sample
    assert monitor_report(48) == expected


def test_imported_quantities_date_and_stable_deduplication(tmp_path, tables):
    for rows in tables.values():
        rows.extend([rows[0], rows[-1]])
    _save(tmp_path, tables)
    report = monitor_report()
    assert report["as_of"] == "2026-04-28 08:00"
    assert [m["value"] for m in report["metrics"]] == [62.5, 1, 20, 80, 4]
    assert monitor_report(0, "L01")["metrics"][2]["value"] == 50
    assert monitor_report(0, "L02")["metrics"][2]["value"] == 0
    assert len(window_records(0, "L01")["units"]) == 2
    assert len(load_monitor_csv(tmp_path)) == 24
    # Same entity ID on another line or at another time is a distinct observation.
    assert monitor_report() == report
    tables["units"][-1]["fault"] = "E-NEW"
    _save(tmp_path, tables)
    assert monitor_report()["metrics"][2]["value"] == 40


@pytest.mark.parametrize(("table", "column", "change"), [
    ("units", "fault", "other"), ("orders", "wait_minutes", 1),
    ("plans", "plan", 5), ("devices", "busy_seconds", 299),
])
def test_reject_nonidentical_duplicate(tmp_path, tables, table, column, change):
    tables[table].append({**tables[table][0], column: change})
    _save(tmp_path, tables)
    with pytest.raises(MonitorInputError, match="冲突"):
        monitor_report()


@pytest.mark.parametrize(("table", "field", "bad"), [
    ("units", "id", ""), ("units", "material_cents", ""),
    ("units", "labor_cents", "10.5"), ("units", "equipment_cents", -1),
    ("orders", "wait_minutes", -1), ("devices", "busy_seconds", 601),
    ("plans", "as_of", "2026-04-28 06:11"), ("plans", "plan", 0),
    ("plans", "tick", 50), ("plans", "line", "L03"),
    ("devices", "window_id", "unknown"), ("orders", "line", "L02"),
])
def test_invalid_numeric_and_join_fields(tmp_path, tables, table, field, bad):
    tables[table][0][field] = bad
    _save(tmp_path, tables)
    with pytest.raises(MonitorInputError, match=f"{table}.csv"):
        monitor_report()


@pytest.mark.parametrize(("table", "issue"), [
    ("units", "无完检盘"), ("devices", "无设备"), ("sample", "无费用样本"),
])
def test_no_denominator_is_never_converted_to_zero(tmp_path, tables, table, issue):
    if table == "sample":
        for key in ("labor_cents", "equipment_cents", "material_cents"):
            tables["units"][0][key] = ""
    else:
        tables[table] = [row for row in tables[table] if row["window_id"] != "WIN--11-L01"]
    _save(tmp_path, tables)
    with pytest.raises(MonitorInputError, match=issue):
        monitor_report()


def test_missing_or_malformed_data_never_uses_synthetic_fallback(tmp_path, tables):
    with pytest.raises(MonitorInputError, match="plans.csv"):
        monitor_report()
    _save(tmp_path, tables)
    with pytest.raises(MonitorInputError, match="缺少"):
        monitor_report(1)
    path = tmp_path / "orders.csv"
    path.write_text("id,id\n", encoding="utf8")
    with pytest.raises(MonitorInputError, match="表头"):
        monitor_report()
    path.write_text("window_id,tick,line,as_of,id,wait_minutes\n", encoding="utf8")
    assert monitor_report()["metrics"][1]["value"] == 0
    path.unlink()
    with pytest.raises(MonitorInputError, match="orders.csv"):
        monitor_report()
