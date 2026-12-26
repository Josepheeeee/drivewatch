"""Accept a previously unseen shift and quarterly ledger through the real FastAPI routes."""

import csv
import io
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from processlab.server import create_app

ROOT = Path(__file__).resolve().parents[1]
QUERY = {"price": 43, "remaining": 3}


def _write_inputs(folder):
    # Kept separate from the shipped data and from the API under test.
    ledger, shift = folder / "accounts", folder / "shift"
    ledger.mkdir()
    shift.mkdir()
    rows = {
        "budget": "Pilot,2026-11-20,26000,20,10,1,1,1,1,1",
        "expenses": "EXP-P,2026-11-19,11000",
        "rates": "P4,2026-10-01,2027-01-01,6000,3000,1500",
        "jobs": "NEW-1,HD-9571,2026-11-20,L01,20,10,1,,",
        "postings": "LED-901,NEW-1,2026-11-20,4000",
        "pending": "DUP-901,NEW-1,HD-9571,2026-11-20,charge,4000",
    }
    for name, body in rows.items():
        header = (
            (ROOT / "data/ledger" / f"{name}.csv")
            .read_text(encoding="utf-8-sig")
            .splitlines()[0]
        )
        (ledger / f"{name}.csv").write_text(f"{header}\n{body}\n", encoding="utf-8-sig")
    tables = {
        "plans": ["plan"],
        "units": ["id,fault,labor_cents,material_cents,equipment_cents"],
        "devices": ["id,busy_seconds"],
        "orders": ["id,wait_minutes"],
    }
    for tick in range(-11, 2):
        clock = datetime(2026, 11, 20, 8) + timedelta(minutes=10 * tick)
        for line, busy in (("L01", 500), ("L02", 520)):
            prefix = f"P-{tick}-{line},{tick},{line},{clock:%Y-%m-%d %H:%M}"
            tables["plans"].append(f"{prefix},4")
            tables["devices"].append(f"{prefix},EQ-{line},{busy}")
            tables["orders"].append(f"{prefix},W-{line},20")
            for i in range(4):
                fault = "F-HEAD" if (tick, line, i) == (0, "L01", 2) else ""
                sample = "3300,2100,700" if i == 0 else ",,"
                tables["units"].append(f"{prefix},D-{tick}-{line}-{i},{fault},{sample}")
    for name, content in tables.items():
        (shift / f"{name}.csv").write_text(
            "window_id,tick,line,as_of," + "\n".join(content) + "\n", encoding="utf-8"
        )
    links = folder / "join.csv"
    links.write_text(
        "tick,line,metric,source_id,job,drive\n0,L01,quality,D-0-L01-2,NEW-1,HD-9571\n",
        encoding="utf-8",
    )
    return {
        "DRIVEWATCH_LEDGER_DIR": ledger,
        "DRIVEWATCH_MONITOR_DIR": shift,
        "DRIVEWATCH_REFERRALS": links,
    }


@pytest.fixture
def installed(tmp_path, monkeypatch):
    monkeypatch.delenv("PROCESS_MODEL", raising=False)
    inputs = _write_inputs(tmp_path)
    for name, path in inputs.items():
        monkeypatch.setenv(name, str(path))
    return inputs


def _read(client):
    result = client.get("/api/dashboard", params=QUERY)
    assert result.status_code == 200, result.text[:500]
    return result.json()


def test_custom_inputs_to_review_and_immutable_export(tmp_path, installed, monkeypatch):
    db = tmp_path / "pilot.sqlite3"
    with TestClient(create_app(db)) as client:
        snapshot = _read(client)
        audit, report = snapshot["audit"], snapshot["report"]
        assert snapshot["monitor"]["as_of"] == "2026-11-20 08:00"
        assert [m["value"] for m in snapshot["monitor"]["metrics"]] == [
            100,
            0,
            12.5,
            85,
            61,
        ]
        assert audit["quarter"] == "2026 Q4"
        assert [
            audit[k]
            for k in ("budget", "booked", "spent", "balance", "forecast", "headroom")
        ] == [260, 40, 150, 110, 279, -19]
        assert [
            (r["source_id"], r["job"], r["drive"], r["ref"], r["amount"])
            for r in report["links"]
        ] == [("D-0-L01-2", "NEW-1", "HD-9571", "LED-901", 40)]
        stored = client.get("/api/reports/" + report["id"]).json()
        assert stored["audit"]["spent"] == 150
        before = client.get(report["csv_url"]).content
        item = next(i for i in report["reviews"] if i["ref"] == "DUP-901")
        assert item["state"] == "open"
        decision = {
            "id": item["id"],
            "version": item["version"],
            "tick": 0,
            "state": "follow_up",
            "note": "复核 NEW-1 签批件",
        }
        assert client.post("/api/review", json=decision).status_code == 200
        assert client.post("/api/review", json=decision).status_code == 409

    # A fresh application instance must read both prior and reviewed snapshots.
    with TestClient(create_app(db)) as client:
        checked = _read(client)
        assert checked["audit"]["spent"] == 150
        assert checked["report"]["id"] != report["id"]
        assert client.get(report["csv_url"]).content == before
        history = client.get("/api/review/" + item["id"]).json()
        assert [(i["version"], i["state"]) for i in history] == [(1, "follow_up")]
        export = client.get(checked["report"]["csv_url"])
        assert export.status_code == 200
        rows = list(csv.reader(io.StringIO(export.content.decode("utf-8-sig"))))
        budget = next(row for row in rows if row[0] == "2026 Q4")
        assert [float(n) for n in budget[2:9]] == [260, 150, 110, 3, 43, 279, -19]
        assert any("D-0-L01-2" in r and "LED-901" in r for r in rows)
        assert any(
            "DUP-901" in r and "待补证" in r and decision["note"] in r for r in rows
        )
        next_tick = client.post("/api/advance", params=QUERY).json()
        assert next_tick["tick"] == 1 and not next_tick["monitor"]["alerts"]
        for key in installed:
            monkeypatch.delenv(key)
        default = client.get("/api/dashboard").json()
        assert default["tick"] == 0
        assert default["audit"]["booked"] == 25600
        assert default["audit"]["forecast"] == 101000
        assert all(x["ref"] != "DUP-901" for x in default["report"]["reviews"])


@pytest.mark.parametrize(
    "bad_file,old,new",
    [
        ("postings.csv", ",4000", ",4001"),
        ("rates.csv", "2027-01-01", "2026-11-20"),
    ],
)
def test_bad_source_blocks_report_instead_of_publishing_wrong_totals(
    tmp_path, installed, bad_file, old, new
):
    with TestClient(create_app(tmp_path / "pilot.sqlite3")) as client:
        snapshot = _read(client)
        link = snapshot["report"]["csv_url"]
        saved = client.get(link).content
        path = installed["DRIVEWATCH_LEDGER_DIR"] / bad_file
        good = path.read_text(encoding="utf-8-sig")
        path.write_text(good.replace(old, new), encoding="utf-8-sig")
        for response in (
            client.get("/api/dashboard", params=QUERY),
            client.post("/api/advance", params=QUERY),
        ):
            assert response.status_code == 422
            assert set(response.json()) == {"detail"}
        assert client.get(link).content == saved
        path.write_text(good, encoding="utf-8-sig")
        assert _read(client)["audit"]["spent"] == 150


def test_identical_receipt_in_another_department_needs_its_own_review(
    tmp_path, installed
):
    budget = installed["DRIVEWATCH_LEDGER_DIR"] / "budget.csv"
    with TestClient(create_app(tmp_path / "shared.sqlite3")) as client:
        initial = _read(client)
        receipt = next(x for x in initial["report"]["reviews"] if x["ref"] == "DUP-901")
        result = client.post(
            "/api/review",
            json={
                "id": receipt["id"],
                "version": receipt["version"],
                "tick": initial["tick"],
                "state": "closed",
                "note": "Pilot 原部门已核对",
            },
        )
        assert result.status_code == 200
        assert (
            next(
                x for x in _read(client)["report"]["reviews"] if x["ref"] == "DUP-901"
            )["state"]
            == "closed"
        )
        data = budget.read_text(encoding="utf-8-sig")
        budget.write_text(data.replace("Pilot,", "Another,"), encoding="utf-8-sig")
        other = _read(client)
        current = next(x for x in other["report"]["reviews"] if x["ref"] == "DUP-901")
        assert current["id"] != receipt["id"]
        assert (current["state"], current["version"], current["note"]) == (
            "open",
            0,
            "",
        )
        assert client.get("/api/review/" + current["id"]).json() == []


def test_valid_custom_price_above_default_covers_review_and_dashboard(
    tmp_path, installed
):
    budget = installed["DRIVEWATCH_LEDGER_DIR"] / "budget.csv"
    raw = budget.read_text(encoding="utf-8-sig")
    # Standard labor + machine costs 42 + 5 yuan. A 45 yuan unit price cannot cover it.
    budget.write_text(raw.replace("26000,20,10,", "26000,42,10,"), encoding="utf-8-sig")
    query = {"price": 60, "remaining": 3}
    with TestClient(create_app(tmp_path / "higher-cost.sqlite3")) as client:
        response = client.get("/api/dashboard", params=query)
        assert response.status_code == 200, response.text[:500]
        snapshot = response.json()
        audit = snapshot["audit"]
        assert (audit["old_price"], audit["material_price"], audit["forecast"]) == (
            62,
            13,
            330,
        )
        item = next(x for x in snapshot["report"]["reviews"] if x["ref"] == "DUP-901")
        decision = client.post(
            "/api/review",
            json={
                "id": item["id"],
                "version": item["version"],
                "tick": snapshot["tick"],
                "state": "follow_up",
                "note": "请核对新增工时",
            },
        )
        assert decision.status_code == 200, decision.text[:500]
        updated = client.get("/api/dashboard", params=query).json()
        assert (
            next(x for x in updated["report"]["reviews"] if x["id"] == item["id"])[
                "state"
            ]
            == "follow_up"
        )
        assert updated["audit"]["spent"] == 150
