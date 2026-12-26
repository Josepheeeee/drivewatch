from fastapi.testclient import TestClient
from processlab.access import create_credentials
from processlab.server import create_app


def test_ready_canary_checks_reports_and_credentials_without_writing(
    tmp_path, monkeypatch
):
    creds = tmp_path / "users.json"
    users = create_credentials(creds)
    monkeypatch.setenv("DRIVEWATCH_AUTH_FILE", str(creds))
    monkeypatch.setenv("DRIVEWATCH_ENV", "controlled")
    with TestClient(
        create_app(tmp_path / "canary.db"),
        base_url="https://testserver",
    ) as c:
        c.auth = ("operator", users["operator"])
        assert c.get("/health/ready").status_code == 200
        assert c.get("/api/reports").json() == []
        source = tmp_path / "links.csv"
        source.write_text("broken,columns\n")
        monkeypatch.setenv("DRIVEWATCH_REFERRALS", str(source))
        assert c.get("/health/ready").status_code == 503
        assert c.get("/api/dashboard").status_code == 422
        monkeypatch.delenv("DRIVEWATCH_REFERRALS")
        assert c.get("/health/ready").status_code == 200
        assert c.get("/api/reports").json() == []
        creds.unlink()
        assert c.get("/health/ready").status_code == 503
        assert c.get("/health/live").status_code == 200


def test_cache_rechecks_clock_and_review_across_app_instances(tmp_path):
    db = tmp_path / "shared.db"
    with TestClient(create_app(db)) as a, TestClient(create_app(db)) as b:
        view = a.get("/api/dashboard").json()
        for _ in range(2):
            assert a.get("/api/dashboard").json() == view
        assert a.get("/api/ops").json()["cache_hits"] >= 1
        item = view["report"]["reviews"][-1]
        assert (
            b.post(
                "/api/review",
                json=dict(
                    id=item["id"], version=0, note="已检查", tick=0, state="closed"
                ),
            ).status_code
            == 200
        )
        now = a.get("/api/dashboard").json()
        assert now["report"]["reviews"][-1]["state"] == "closed"
        assert now["report"]["id"] != view["report"]["id"]
        assert a.get("/api/dashboard?price=40").json()["audit"]["headroom"] == 600
        b.post("/api/advance").raise_for_status()
        assert a.get("/api/dashboard").json()["tick"] == 1


def test_line_drilldown_keeps_aggregated_overview_and_pilot_mail(tmp_path, monkeypatch):
    from processlab.server import ROOT

    monkeypatch.setenv("DRIVEWATCH_LEDGER_DIR", str(ROOT / "data/large-ledger"))
    monkeypatch.setenv("DRIVEWATCH_REFERRALS", str(ROOT / "data/large-referrals.csv"))
    with TestClient(create_app(tmp_path / "pilot.db")) as client:
        view = client.get("/api/dashboard").json()
        assert view["overview_history"]["quality"][-1] == 10.94
        assert len(view["mail"]) == 4
        assert any("512.73" in m["body"] and m["kind"] == "audit" for m in view["mail"])
        for line in ("L01", "L02"):
            single = client.get(f"/api/dashboard?line={line}&price=40.27").json()
            assert single["monitor"]["line"] == line
            assert single["overview_history"] == view["overview_history"]
            assert single["mail"] == view["mail"]
        assert len(client.post("/api/advance").json()["mail"]) == 4
        assert len(client.post("/api/advance").json()["mail"]) == 5


def test_incremental_unposted_scenario_is_separate_and_exported(tmp_path, monkeypatch):
    from io import BytesIO
    from zipfile import ZipFile

    from processlab.server import ROOT

    monkeypatch.setenv("DRIVEWATCH_LEDGER_DIR", str(ROOT / "data/large-ledger"))
    monkeypatch.setenv("DRIVEWATCH_REFERRALS", str(ROOT / "data/large-referrals.csv"))
    with TestClient(create_app(tmp_path / "reserve.db")) as client:
        view = client.get("/api/dashboard").json()
        audit = view["audit"]
        risk = audit["unposted"]
        assert risk == {
            "amount": 108.91,
            "headroom": -621.64,
            "capacity": 306,
            "price_ceiling": 43.05,
            "items": [
                {"job": "JC-7590", "drive": "HD-3590", "estimate": 51.75},
                {"job": "JC-7629", "drive": "HD-3629", "estimate": 57.16},
            ],
        }
        assert audit["headroom"] == -512.73 and audit["spent"] == 142112.73
        assert view["report"]["source"] == "合成样本"
        assert (
            client.get("/api/dashboard?remaining=0").json()["audit"]["unposted"][
                "price_ceiling"
            ]
            is None
        )
        for price, headroom in ((43.05, 2.36), (43.06, -0.84)):
            item = client.get(f"/api/dashboard?price={price}").json()["audit"]
            assert item["spent"] == audit["spent"]
            assert item["unposted"]["headroom"] == headroom
        historical = client.get("/api/reports/" + view["report"]["id"]).json()
        assert historical["audit"]["unposted"] == risk
        csv = client.get(view["report"]["csv_url"]).text
        assert all(x in csv for x in ("-621.64", "108.91", "JC-7590", "JC-7629"))
        with ZipFile(BytesIO(client.get(view["report"]["xlsx_url"]).content)) as z:
            xml = b"".join(
                z.read(name) for name in z.namelist() if name.endswith(".xml")
            )
        assert all(n in xml for n in (b"-621.64", b"108.91", b"43.05"))
        response = client.post(
            "/api/agent",
            json={"role": "audit", "question": "预算按45元试算能拆多少块？"},
        ).json()
        assert all(n in response["answer"] for n in ("621.64", "108.91", "43.05"))
