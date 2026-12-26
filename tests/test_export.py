import codecs
import csv
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

import pytest

from processlab.audit import audit_report
from processlab.monitor import window_records

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "export_demo.py"


def _run(out, *args, check=True):
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--out", str(out), *args],
        cwd=out.parent,
        text=True,
        capture_output=True,
        check=check,
    )


def _rows(out, name):
    path = out / f"{name}.csv"
    assert path.read_bytes().startswith(codecs.BOM_UTF8)
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


@pytest.mark.parametrize("args,first", [((), 1), (("--include-history",), -11)])
def test_reconstruct_all_windows(tmp_path, args, first):
    out = tmp_path / "导出"
    _run(out, *args)
    assert "合成" in (out / "README.md").read_text(encoding="utf-8")
    plans = _rows(out, "plans")
    assert len(plans) == 2 * (49 - first)
    assert len({p["window_id"] for p in plans}) == len(plans)
    assert {(int(p["tick"]), p["line"]) for p in plans} == {
        (tick, line) for tick in range(first, 49) for line in ("L01", "L02")
    }
    windows = defaultdict(lambda: {"units": [], "devices": [], "open_orders": []})
    for table in ("units", "devices", "orders"):
        for row in _rows(out, table):
            window = windows[row["window_id"]]
            if table == "units":
                fees = {
                    k: int(row[f"{k}_cents"])
                    for k in ("labor", "material", "equipment")
                    if row[f"{k}_cents"]
                }
                window["units"].append(
                    {
                        "id": row["id"],
                        "fault": row["fault"] or None,
                        "sample_cents": fees or None,
                    }
                )
            elif table == "devices":
                window["devices"].append(
                    {"id": row["id"], "busy_seconds": int(row["busy_seconds"])}
                )
            else:
                window["open_orders"].append(
                    {"id": row["id"], "wait_minutes": int(row["wait_minutes"])}
                )
    assert set(windows) == {p["window_id"] for p in plans}
    for p in plans:
        actual = {
            **windows[p["window_id"]],
            "id": p["window_id"],
            "as_of": p["as_of"],
            "line": p["line"],
            "plan": int(p["plan"]),
        }
        assert actual == window_records(int(p["tick"]), p["line"])


def test_audit_and_repeatability(tmp_path):
    out = tmp_path / "demo"
    args = ("--price", "39.22", "--remaining", "104")
    _run(out, *args)
    report = audit_report(39.22, 104)
    for key in ("records", "findings"):
        assert _rows(out, f"audit_{key}") == [
            {k: str(v) for k, v in r.items()} for r in report[key]
        ]
    assert _rows(out, "audit_scenario") == [
        {k: str(v) for k, v in report.items() if not isinstance(v, list)}
    ]
    files = {p.name: p.read_bytes() for p in out.iterdir()}
    _run(out, *args)
    assert {p.name: p.read_bytes() for p in out.iterdir()} == files
    _run(tmp_path / "second", *args)
    assert {p.name: p.read_bytes() for p in (tmp_path / "second").iterdir()} == files


def test_existing_file_is_preserved_before_any_writes(tmp_path):
    out = tmp_path / "keep"
    out.mkdir()
    original = out / "README.md"
    original.write_text("用户文件", encoding="utf-8")
    assert _run(out, check=False).returncode != 0
    assert list(out.iterdir()) == [original]
    assert original.read_text(encoding="utf-8") == "用户文件"
