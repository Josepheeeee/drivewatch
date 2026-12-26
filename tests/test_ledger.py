"""Reconciliation tests with independent, miniature input snapshots."""

import csv
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

from processlab.audit import audit_report
from processlab.ledger import DEFAULT_LEDGER, load_ledger

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def tables():
    # Both jobs cost 40 yuan. One uses more labor, the other uses the new kit rate.
    return {
        "budget": [["Demo", "2025-09-16", 200000, 20, 10, 2, 2, 1, 2, 2]],
        "expenses": [["E-9", "2025-09-15", 5000]],
        "rates": [
            ["V2", "2025-09-01", "2025-10-01", 6000, 3000, 1500],
            ["V1", "2025-07-01", "2025-09-01", 6000, 3000, 1000],
        ],
        "jobs": [
            ["JOB-A", "HD-1001", "2025-08-31", "L01", 25, 10, 1, "", ""],
            ["JOB-B", "HD-1002", "2025-09-01", "L02", 20, 10, 1, "", ""],
        ],
        "postings": [
            ["GL-A", "JOB-A", "2025-09-02", 4000],
            ["GL-B", "JOB-B", "2025-09-02", 4000],
        ],
        "pending": [
            ["CLAIM", "JOB-B", "HD-1002", "2025-09-03", "charge", 4000],
            ["QUOTE", "JOB-B", "HD-1002", "2025-09-03", "quote", 1000],
        ],
    }


def save(folder, tables):
    folder.mkdir(exist_ok=True)
    for name, rows in tables.items():
        filename = f"{name}.csv"
        header = (DEFAULT_LEDGER / filename).read_text(encoding="utf-8").splitlines()[0]
        with (folder / filename).open("w", encoding="utf-8-sig", newline="") as f:
            f.write(header + "\n")
            csv.writer(f).writerows(rows)
    return folder


def test_different_ledger_env_and_explicit_path(tables, tmp_path, monkeypatch):
    folder = save(tmp_path, tables)
    monkeypatch.setenv("DRIVEWATCH_LEDGER_DIR", str(folder))
    ledger = load_ledger()
    assert ledger.rate(date(2025, 8, 31))["version"] == "V1"
    assert ledger.rate(date(2025, 9, 1))["version"] == "V2"
    assert ledger.postings["JOB-A"]["ref"] == "GL-A"
    report = audit_report(50, 10)
    assert report["quarter"] == "2025 Q3"
    assert report["budget"] == 2000
    assert report["booked"] == 80 and report["spent"] == 130
    assert report["old_forecast"] == 530 and report["forecast"] == 630
    assert report["material_price"] == 25
    assert [(f["id"], f["amount"]) for f in report["findings"]] == [
        ("CLAIM", 40),
        ("QUOTE", 5),
    ]
    assert "V1" in report["findings"][1]["reason"]
    assert [r["material"] for r in report["records"]] == [15, 10]
    assert audit_report(ledger_dir=DEFAULT_LEDGER)["completed"] == 640
    tables["expenses"][0][-1] += 200
    save(folder, tables)
    assert audit_report()["spent"] == 132


def test_new_job_same_amount_does_not_duplicate_another_job(tables, tmp_path):
    tables["postings"].pop()
    tables["budget"][0][6] = 1
    tables["pending"][1][-1] = 1500
    r = audit_report(ledger_dir=save(tmp_path, tables))
    assert r["booked"] == 40 and not r["findings"]
    tables["pending"].append(["RETRY", *tables["pending"][0][1:]])
    tables["budget"][0][-1] += 1
    r = audit_report(ledger_dir=save(tmp_path, tables))
    assert [f["id"] for f in r["findings"]] == ["RETRY"]
    assert "待审" in r["findings"][0]["reason"]


def test_unknown_job_and_unrecognized_quote_are_visible(tables, tmp_path):
    tables["pending"][0][1] = "MISSING"
    tables["pending"][1][-1] = 1599
    r = audit_report(ledger_dir=save(tmp_path, tables))
    unknown, quote = r["findings"]
    assert "MISSING" in unknown["reason"]
    assert quote["amount"] == 0.99 and "旧价" not in quote["title"]
    assert r["booked"] == 80


def test_conflicting_amount_and_replay(tables, tmp_path):
    tables["pending"][0][-1] = 3900
    for rows in tables.values():
        rows += rows[:1]
    r = audit_report(ledger_dir=save(tmp_path, tables))
    assert r["booked"] == 80 and len(r["findings"]) == 2
    assert r["findings"][0]["amount"] == 1
    assert "冲突" in r["findings"][0]["title"]


def test_authorized_rework_rolls_up_after_posting(tables, tmp_path):
    tables["jobs"].append(
        ["A-0", "HD-1002", "2025-09-01", "L01", 20, 10, 1, "JOB-B", "OK-9"]
    )
    tables["budget"][0][5] += 1
    tables["pending"][0][1] = "A-0"
    r = audit_report(ledger_dir=save(tmp_path, tables))
    assert [f["id"] for f in r["findings"]] == ["QUOTE"]
    assert r["booked"] == 80
    tables["pending"].pop(0)
    tables["postings"].append(["REWORK-GL", "A-0", "2025-09-16", 4000])
    tables["budget"][0][6] += 1
    tables["budget"][0][-1] -= 1
    r = audit_report(ledger_dir=save(tmp_path, tables))
    assert r["completed"] == 2
    assert r["booked"] == 120
    combined = next(row for row in r["records"] if row["id"] == "HD-1002")
    assert combined["job"] == "JOB-B / A-0" and combined["line"] == "L02"
    assert combined["labor_minutes"] == 40 and combined["equipment_minutes"] == 20
    assert combined["total"] == 80


def test_fractional_fen_rounding_and_multi_kit_job(tables, tmp_path):
    tables["rates"][0][-3:] = [6003, 3003, 1500]
    tables["jobs"][1][6] = 2
    tables["postings"][1][-1] = 5502
    r = audit_report(ledger_dir=save(tmp_path, tables))
    row = r["records"][0]
    assert (row["labor"], row["equipment"], row["material"]) == (20.01, 5.01, 30)
    assert r["booked"] == 95.02


@pytest.mark.parametrize(
    ("table", "index", "column", "replacement", "message"),
    [
        ("rates", 0, 1, "2025-09-02", "缺少生效费率"),
        ("rates", 0, 2, "2025-09-16", "缺少生效费率"),
        ("rates", 1, 2, "2025-09-02", "重叠"),
        ("rates", 0, 3, "", "labor_hour_fen"),
        ("postings", 0, 1, "UNKNOWN", "未知工单"),
        ("postings", 0, 1, "JOB-B", "重复入账"),
        ("postings", 0, 3, 4100, "GL-A.*V1"),
        ("postings", 0, 2, "2025-08-30", "入账早于作业"),
        ("postings", 0, 0, "E-9", "跨表凭证编号重复"),
        ("jobs", 1, 1, "HD-1001", "重复盘号"),
        ("jobs", 1, 7, "JOB-A", "返工"),
        ("jobs", 0, 4, "3.75", "labor_minutes"),
        ("jobs", 0, 5, "NaN", "equipment_minutes"),
        ("jobs", 0, 2, "2025-06-30", "超出本季"),
        ("expenses", 0, 1, "2025-09-17", "超出本季"),
        ("expenses", 0, 2, -10, "amount_fen"),
        ("pending", 0, 0, "QUOTE", "冲突记录"),
        ("pending", 0, 2, "HD-1001", "盘号与工单"),
        ("pending", 0, 4, "unexpected", "类型无效"),
        ("budget", 0, 2, 0, "budget_fen"),
    ],
)
def test_invalid_snapshot_rejected(
    tables, tmp_path, table, index, column, replacement, message
):
    tables[table][index][column] = replacement
    with pytest.raises(ValueError, match=message):
        audit_report(ledger_dir=save(tmp_path, tables))


@pytest.mark.parametrize(
    "table", ["budget", "jobs", "rates", "postings", "expenses", "pending"]
)
def test_missing_or_truncated_tables_are_not_zero(tables, tmp_path, table):
    tables[table].clear()
    save(tmp_path, tables)
    with pytest.raises(ValueError, match=table):
        audit_report(ledger_dir=tmp_path)
    (tmp_path / f"{table}.csv").unlink()
    with pytest.raises(ValueError, match=table):
        load_ledger(tmp_path)


def test_explicit_empty_pending_and_missing_journal(tables, tmp_path):
    tables["pending"].clear()
    tables["budget"][0][-1] = 0
    assert not audit_report(ledger_dir=save(tmp_path, tables))["findings"]
    tables["postings"].pop()
    with pytest.raises(ValueError, match="posting_count"):
        load_ledger(save(tmp_path, tables))
    tables["budget"][0][6] = 1
    with pytest.raises(ValueError, match="JOB-B 缺少"):
        load_ledger(save(tmp_path, tables))


@pytest.mark.parametrize(
    "variable", ["DRIVEWATCH_LEDGER_DIR", "DRIVEWATCH_MONITOR_DIR"]
)
def test_demo_export_never_reads_overrides(monkeypatch, tmp_path, variable):
    out = tmp_path / "export"
    monkeypatch.setenv(variable, str(tmp_path / "private"))
    run = subprocess.run(
        [sys.executable, str(ROOT / "scripts/export_demo.py"), "--out", str(out)],
        text=True,
        capture_output=True,
    )
    assert run.returncode != 0 and variable in run.stderr and "禁止导出" in run.stderr
    assert not out.exists()


def test_negative_balance_with_one_drive_single_line(tables, tmp_path):
    tables["jobs"].pop()
    tables["postings"].pop()
    tables["pending"].clear()
    tables["budget"][0] = ["Demo", "2025-09-16", 8000, 20, 10, 1, 1, 1, 2, 0]
    r = audit_report(remaining=0, ledger_dir=save(tmp_path, tables))
    assert r["completed"] == 1 and r["records"][0]["line"] == "L01"
    assert r["forecast"] == r["spent"] == 90
    assert r["balance"] == r["headroom"] == -10


def test_missing_historical_rate_and_partial_headers(tables, tmp_path):
    tables["rates"].pop()
    with pytest.raises(ValueError, match="rate_count"):
        load_ledger(save(tmp_path, tables))
    (tmp_path / "jobs.csv").write_text("job,drive\nA,HD-A\n", encoding="utf-8")
    with pytest.raises(ValueError, match="jobs.csv 表头"):
        load_ledger(tmp_path)


def test_authorization_required_for_rework(tables, tmp_path):
    tables["jobs"].append(
        ["R-1", "HD-1001", "2025-09-03", "L01", 20, 10, 1, "JOB-A", ""]
    )
    tables["budget"][0][5] += 1
    with pytest.raises(ValueError, match="审批无效"):
        load_ledger(save(tmp_path, tables))
