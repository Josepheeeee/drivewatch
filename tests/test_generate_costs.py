"""Rebuild and exercise the multi-process scenario without touching the sample DB."""

from decimal import Decimal, ROUND_HALF_UP
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import zipfile

from fastapi.testclient import TestClient

from processlab.audit import audit_report
from processlab.ledger import load_ledger
from processlab.server import create_app

ROOT = Path(__file__).resolve().parents[1]
LARGE = ROOT / "data" / "large-ledger"
REFERRALS = LARGE.parent / "large-referrals.csv"


def _manifest(folder):
    return json.loads((folder / "manifest.json").read_text())


def test_process_count_independence_and_non_overwrite(tmp_path):
    args = [
        sys.executable,
        "-B",
        str(ROOT / "scripts/generate_costs.py"),
        "--workers",
        "2",
        "--out",
        str(tmp_path),
    ]
    subprocess.run(args, cwd=tmp_path, capture_output=True, check=True)
    current = _manifest(tmp_path / "large-ledger")
    shipped = _manifest(LARGE)
    for expected, manifest in ((3, shipped), (2, current)):
        assert (
            len({w["pid"] for w in manifest["workers"]})
            == expected
            == manifest["worker_count"]
        )
        assert (
            sum(w["workdays"] for w in manifest["workers"])
            == manifest["workdays"]
            == 40
        )
    assert shipped["sha256"] == current["sha256"]
    for file in [*LARGE.glob("*.csv"), REFERRALS]:
        assert (
            hashlib.sha256(file.read_bytes()).hexdigest()
            == shipped["sha256"][file.name]
        )
    again = subprocess.run(args, cwd=tmp_path, capture_output=True)
    assert again.returncode != 0 and _manifest(tmp_path / "large-ledger") == current


def test_accounting_checked_independently_from_source_rows():
    ledger = load_ledger(LARGE)
    report = audit_report(ledger_dir=LARGE)
    assert len(ledger.jobs) == 2748 and len(ledger.postings) == 2746
    assert len(ledger.expenses) == 35 and len(ledger.rates) == 4
    assert len(ledger.pending) == 8 and len(report["findings"]) == 6
    assert len({f["title"] for f in report["findings"]}) == 6
    assert (
        len({ledger.jobs[key]["drive"] for key in ledger.postings})
        == report["completed"]
        == 2650
    )
    assert sum(bool(job["approval"]) for job in ledger.jobs.values()) == 96
    assert ledger.jobs.keys() - ledger.postings.keys() == {"JC-7590", "JC-7629"}
    total = 0
    for key, posting in ledger.postings.items():
        job = ledger.jobs[key]
        rate = ledger.rate(job["date"])
        amount = job["kits"] * rate["kit_fen"]
        for item in ("labor", "equipment"):
            amount += int(
                (
                    Decimal(rate[f"{item}_hour_fen"]) * job[f"{item}_minutes"] / 60
                ).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
            )
        assert amount == posting["amount_fen"]
        total += amount
    assert total / 100 == report["booked"] == 105061.29
    assert report["headroom"] == -512.73 and report["balance"] == 13887.27
    assert audit_report(40.27, ledger_dir=LARGE)["headroom"] == 1000.87


def test_api_agent_and_excel_for_large_ledger(monkeypatch, tmp_path):
    monkeypatch.setenv("DRIVEWATCH_LEDGER_DIR", str(LARGE))
    monkeypatch.setenv("DRIVEWATCH_REFERRALS", str(REFERRALS))
    for key in ("DRIVEWATCH_MONITOR_DIR", "PROCESS_MODEL", "PROCESS_WATCH_SECONDS"):
        monkeypatch.delenv(key, raising=False)
    with TestClient(create_app(tmp_path / "large.sqlite3")) as client:
        dashboard = client.get("/api/dashboard").raise_for_status().json()
        report = dashboard["report"]
        assert len(report["daily"]) == 59 and report["daily"][-1]["spent"] == 142112.73
        assert {
            (r["job"], r["drive"], r["ref"], r["amount"]) for r in report["links"]
        } == {
            ("JC-7588", "HD-3588", "GL-7588", 37.84),
            ("JC-7627", "HD-3627", "GL-7627", 36.54),
        }
        excel = client.get(report["xlsx_url"]).raise_for_status()
        with zipfile.ZipFile(io.BytesIO(excel.content)) as archive:
            assert archive.testzip() is None
            assert (
                len(
                    [
                        n
                        for n in archive.namelist()
                        if n.startswith("xl/worksheets/sheet")
                    ]
                )
                >= 6
            )
            body = b"".join(
                archive.read(n) for n in archive.namelist() if n.endswith(".xml")
            )
            assert b"GL-7588" in body and b"GL-7627" in body and b"142112.73" in body
        answer = (
            client.post(
                "/api/agent",
                json={
                    "role": "audit",
                    "question": "请比较 HD-3588 和 HD-3627 的费用和审计凭证",
                },
            )
            .raise_for_status()
            .json()
        )
        assert all(
            k in answer["answer"] for k in ("37.84", "36.54", "IMP-871", "MAT-872")
        )
        assert answer["mode"] == "offline"
