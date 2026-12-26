"""Verify the statement ↔ evidence boundary with isolated databases."""

from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import sqlite3
import csv
import io
import json

import pytest
from fastapi.testclient import TestClient

from processlab.server import create_app

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.delenv("PROCESS_MODEL", raising=False)
    with TestClient(create_app(tmp_path / "report.sqlite3")) as c:
        yield c


def test_link_and_freeze_previous_budget_even_after_new_review(client):
    first = client.get("/api/dashboard?line=L02").json()["report"]
    link = first["csv_url"]
    csv0 = client.get(link).content
    uri = "/api/reports/" + first["id"]
    old = client.get(uri).json()
    assert [x["line"] for x in old["lines"]] == ["L01", "L02"]
    assert [len(entry["metrics"]) for entry in old["lines"]] == [5, 5]
    assert {entry["alert_id"] for entry in old["links"]} <= {
        a["id"] for line in old["lines"] for a in line["alerts"]
    }
    assert [
        (entry["job"], entry["ref"], entry["amount"]) for entry in old["links"]
    ] == [
        ("JC-0639", "GL-0639", 36.40),
        ("JC-0640", "GL-0640", 38.80),
    ]
    assert old["audit"]["spent"] == 86600
    assert old["audit"]["forecast"] == 101000
    item = first["reviews"][-1]
    decision = dict(id=item["id"], version=0, tick=0, state="follow_up", note="   =1+1")
    assert client.post("/api/review", json=decision).status_code == 200
    second = client.get("/api/dashboard?price=40").json()
    assert second["report"]["id"] != first["id"]
    assert second["audit"]["spent"] == 86600
    assert second["audit"]["headroom"] == 600
    rows = list(
        csv.reader(
            io.StringIO(
                client.get(second["report"]["csv_url"]).content.decode("utf-8-sig")
            )
        )
    )
    assert any("'=1+1" in r for r in rows)
    assert client.get(link).content == csv0
    assert client.get(uri).json() == old
    assert client.get("/api/reports/absent.csv").status_code == 404


def test_race_then_stale_window_then_history(client):
    doc = client.get("/api/dashboard").json()["report"]
    ref = doc["reviews"][-1]["id"]
    payload = dict(id=ref, version=0, state="follow_up", tick=0, note="查原单")
    assert client.post("/api/review", json={**payload, "note": " "}).status_code == 422
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(
            pool.map(
                lambda _: client.post("/api/review", json=payload).status_code, range(2)
            )
        )
    assert sorted(statuses) == [200, 409]
    payload.update(version=1, state="closed", note="已核对")
    client.post("/api/advance")
    assert client.post("/api/review", json=payload).status_code == 409
    assert client.post("/api/review", json={**payload, "tick": 1}).status_code == 200
    history = client.get("/api/review/" + ref).json()
    assert [(x["version"], x["note"]) for x in history] == [
        (1, "查原单"),
        (2, "已核对"),
    ]
    assert (
        client.post("/api/reset").json()["report"]["reviews"][-1]["state"] == "closed"
    )


def test_external_ledger_without_mapping_never_assumes_demo_links(client, monkeypatch):
    monkeypatch.setenv("DRIVEWATCH_LEDGER_DIR", str(ROOT / "data/ledger"))
    result = client.get("/api/dashboard").json()
    assert result["report"]["links"] == []
    assert all(x["kind"] != "audit" for x in result["mail"])


def test_invalid_source_link_rolls_back_clock_and_statement(
    client, tmp_path, monkeypatch
):
    original = client.post("/api/advance").json()
    path = tmp_path / "links.csv"
    path.write_text(
        (ROOT / "data/referrals.csv").read_text().replace("HD-0640", "HD-0300")
    )
    monkeypatch.setenv("DRIVEWATCH_REFERRALS", str(path))
    assert client.post("/api/advance").status_code == 422
    with sqlite3.connect(tmp_path / "report.sqlite3") as db:
        assert db.execute("select count(*) from statements").fetchone() == (1,)
    monkeypatch.delenv("DRIVEWATCH_REFERRALS")
    assert client.get("/api/dashboard").json() == original


def test_trace_retrieval_keeps_source_and_omits_question(client):
    question = "核实 HD-0640 的成本，请核对单号"
    doc = client.get("/api/dashboard").json()["report"]
    res = client.post("/api/agent", json={"question": question, "role": "audit"}).json()
    stored = client.get("/api/investigations/" + res["run_id"]).json()
    assert stored == res and res["dataset_id"] == doc["dataset_id"]
    assert res["attempts"] and res["trace"]
    assert question not in json.dumps(stored, ensure_ascii=False)
    assert client.get("/api/investigations/unknown").status_code == 404


@pytest.mark.parametrize(
    "price,units,left,cap",
    [
        (45, 297, -1000, 41.87),
        (40, 335, 600, 41.87),
        (41.87, 320, 1.60, 41.87),
        (41.88, 319, -1.60, 41.87),
    ],
)
def test_budget_caps_are_consistent_across_report_and_dashboard(
    client, price, units, left, cap
):
    view = client.get("/api/dashboard", params={"price": price}).json()
    doc = client.get("/api/reports/" + view["report"]["id"]).json()
    for a in (view["audit"], doc["audit"]):
        assert (a["capacity"], a["headroom"], a["price_ceiling"]) == (units, left, cap)
        assert sum(x["amount"] for x in a["breakdown"]) == 25600


def test_browse_and_download_scoped_statement_versions(client, monkeypatch):
    first = client.get("/api/dashboard").json()["report"]["id"]
    second = client.post("/api/advance?price=40").json()["report"]["id"]
    rows = client.get("/api/reports").json()
    assert [(x["id"], x["price"]) for x in rows] == [(second, 40), (first, 45)]
    before = client.get("/api/reports/" + first + ".xlsx")
    assert before.status_code == 200 and before.content[:2] == b"PK"
    assert before.headers["content-disposition"].endswith(first + '.xlsx"')
    monkeypatch.setenv("DRIVEWATCH_LEDGER_DIR", str(ROOT / "data/ledger"))
    assert client.get("/api/reports").json() == []
