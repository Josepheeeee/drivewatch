"""Exercise both graphs, not just the math helpers."""

import pytest
from fastapi.testclient import TestClient
from processlab.server import create_app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.delenv("PROCESS_MODEL", raising=False)
    with TestClient(create_app(tmp_path / "example.sqlite")) as test_client:
        yield test_client


def test_persistence_and_no_duplicate_alerts(client):
    base = client.get("/api/dashboard").json()
    assert len(base["mail"]) == 4
    assert len(base["monitor"]["alerts"]) == 3
    assert client.post("/api/advance").json()["mail"] == base["mail"]
    two = client.post("/api/advance?line=L01").json()
    assert two["mail"][0]["kind"] == "recovery" and two["tick"] == 2
    assert client.get("/api/dashboard?line=L01").json() == two
    assert client.post("/api/reset").json() == base


def test_price_is_a_preview(client):
    new = client.get("/api/dashboard?price=40&remaining=320").json()
    orig = client.get("/api/dashboard").json()
    assert orig["mail"] == new["mail"]
    assert new["audit"]["headroom"] == 600
    assert orig["audit"]["headroom"] == -1000
    assert orig["audit"]["records"] == new["audit"]["records"]


@pytest.mark.parametrize(
    "param", ["price=29", "remaining=1.2", "price=nan", "line=Z", "price=91"]
)
def test_bad_query(client, param):
    assert client.get("/api/dashboard?" + param).status_code == 422


def test_monitor_graph_changes_strategy_on_evidence(client):
    q = {"role": "monitor", "question": "质量有什么变化", "line": "L01"}
    data = client.post("/api/agent", json=q).json()
    assert [t["tool"] for t in data["trace"]] == [
        "line_summary",
        "metric_history",
        "inspect_alerts",
    ]
    assert "L01" in data["answer"]
    after = client.post("/api/agent", json={**q, "tick": 4}).json()
    assert len(after["trace"]) == 2


def test_audit_graph(client):
    out = client.post(
        "/api/agent", json={"role": "audit", "question": "审计预算和凭证"}
    ).json()
    assert [t["tool"] for t in out["trace"]] == [
        "budget_status",
        "reprice_plan",
        "budget_capacity",
        "audit_exceptions",
    ]
    assert "1,000.00" in out["answer"] and "HD-0640" in out["answer"]
    out = client.post(
        "/api/agent", json={"role": "audit", "question": "查HD-0640"}
    ).json()
    assert out["trace"][0]["tool"] == "drive_cost" and "38.80" in out["answer"]


def test_nonlocal_model_blocked_with_fallback(client, monkeypatch):
    monkeypatch.setenv("PROCESS_MODEL", "dummy")
    monkeypatch.setenv("PROCESS_MODEL_URL", "https://example.org")
    out = client.post(
        "/api/agent", json={"role": "audit", "question": "本季预测", "price": 40}
    ).json()
    assert (
        out["mode"] == "offline"
        and "600.00" in out["answer"]
        and "已改用" in out["answer"]
    )


@pytest.mark.parametrize(
    "quantity,price,expected",
    [
        (320, 45, ["297 块", "41.87 元", "23 块"]),
        (0, 45, ["297 块", "没有剩余计划"]),
        (320, 41.87, ["320 块", "计划在可承担数量内"]),
        (320, 41.88, ["319 块", "超过可承担数量 1 块"]),
    ],
)
def test_whole_drives_and_whole_cents(client, quantity, price, expected):
    out = client.post(
        "/api/agent",
        json={
            "role": "audit",
            "question": "额度和单价上限",
            "remaining": quantity,
            "price": price,
        },
    ).json()
    assert all(x in out["answer"] for x in expected)


def test_unknown_drive(client):
    out = client.post(
        "/api/agent", json={"role": "audit", "question": "查 HD-2000"}
    ).json()
    assert "没有此硬盘记录" in out["answer"]


def test_drilldown_by_business_id(client):
    out = client.post(
        "/api/agent",
        json={"role": "audit", "question": "请复核 HD-0639 的单盘费用与对应凭证"},
    ).json()
    assert "MAT-028" in out["answer"] and "IMP-071" not in out["answer"]
    out = client.post(
        "/api/agent", json={"role": "monitor", "question": "核实L01质量波动"}
    ).json()
    assert "L01" in out["answer"] and "L02" not in out["answer"]
