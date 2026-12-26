"""End-to-end role and operational checks against disposable in-process apps."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from fastapi.testclient import TestClient
import pytest

from processlab.access import ROLES, create_credentials

ROOT = Path(__file__).resolve().parents[1]
BASE = "https://plant.example.invalid"


@pytest.fixture
def factory(tmp_path, monkeypatch):
    for name in (
        "DRIVEWATCH_MONITOR_DIR",
        "DRIVEWATCH_LEDGER_DIR",
        "DRIVEWATCH_REFERRALS",
        "DRIVEWATCH_ENV",
        "DRIVEWATCH_AUTH_FILE",
        "PROCESS_MODEL",
        "PROCESS_WATCH_SECONDS",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PROCESS_DB", str(tmp_path / "local.db"))
    from processlab.server import create_app

    return create_app


@pytest.fixture
def controlled(tmp_path, factory, monkeypatch):
    file = tmp_path / "private" / "users.json"
    passwords = create_credentials(file)
    monkeypatch.setenv("DRIVEWATCH_ENV", "controlled")
    monkeypatch.setenv("DRIVEWATCH_AUTH_FILE", str(file))
    db = tmp_path / "controlled.db"
    auth = {name: (name, secret) for name, secret in passwords.items()}
    with TestClient(factory(db), base_url=BASE) as c:
        yield c, auth, db


def _dashboard(client, auth):
    return client.get("/api/dashboard", auth=auth).raise_for_status().json()


def _decision(first):
    item = first["report"]["reviews"][-1]
    return dict(
        id=item["id"],
        tick=first["tick"],
        version=item["version"],
        state="follow_up",
        note="请核对原始签批",
    )


def test_setup_fails_closed_and_does_not_store_plaintext(
    factory, tmp_path, monkeypatch
):
    file = tmp_path / "creds.json"
    credentials = create_credentials(file)
    assert not file.stat().st_mode & 0o077
    assert set(credentials) == set(ROLES) and len(set(credentials.values())) == 3
    assert not any(secret in file.read_text() for secret in credentials.values())
    with pytest.raises(FileExistsError):
        create_credentials(file)
    monkeypatch.setenv("DRIVEWATCH_ENV", "controlled")
    with pytest.raises(RuntimeError):
        factory()
    monkeypatch.setenv("DRIVEWATCH_AUTH_FILE", str(file))
    assert factory().state.controlled
    monkeypatch.setenv("DRIVEWATCH_ENV", "local")
    with pytest.raises(RuntimeError):
        factory()
    monkeypatch.setenv("DRIVEWATCH_ENV", "typo")
    with pytest.raises(RuntimeError):
        factory()
    monkeypatch.setenv("DRIVEWATCH_ENV", "controlled")
    file.chmod(0o644)
    with pytest.raises(RuntimeError):
        factory()
    file.chmod(0o600)
    for invalid in (
        "{}",
        "invalid",
        json.dumps({"user": {"role": "unknown", "sha256": "1" * 64}}),
        json.dumps({"user": {"role": "viewer", "sha256": "bad"}}),
    ):
        file.write_text(invalid)
        with pytest.raises(RuntimeError):
            factory()
    file.unlink()
    with pytest.raises((RuntimeError, OSError)):
        factory()


def test_local_only_loopback_and_host(factory):
    app = factory()
    with TestClient(app) as local:
        assert local.get("/api/session").json() == {
            "role": "operator",
            "user": "local",
            "controlled": False,
        }
        assert (
            local.get(
                "/api/session", headers={"Host": "unknown.example.invalid"}
            ).status_code
            == 400
        )
    with TestClient(app, client=("192.0.2.20", 3000)) as other:
        assert other.get("/api/session").status_code == 403


def test_https_and_login_required_except_for_health(controlled):
    c, auth, db = controlled
    for path in (
        "/",
        "/api/dashboard",
        "/api/reports",
        "/api/session",
        "/api/ops",
        "/metrics",
    ):
        result = c.get(path)
        assert result.status_code == 401
        assert result.headers["WWW-Authenticate"].startswith("Basic ")
        assert result.headers["Cache-Control"] == "no-store"
        assert result.headers["X-Request-ID"]
    assert c.get("/api/session", auth=("viewer", "invalid")).status_code == 401
    assert (
        c.get("/api/session", headers={"Authorization": "Basic invalid!"}).status_code
        == 401
    )
    assert c.post("/api/advance").status_code == 401
    assert (
        c.get(
            "http://plant.example.invalid/api/session", auth=auth["operator"]
        ).status_code
        == 403
    )
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT count(*) FROM statements").fetchone() == (0,)
    for kind in ("live", "ready"):
        assert c.get("/health/" + kind).raise_for_status().json() == {"status": kind}


def test_roles_and_cross_site_guards_with_audit_trail(controlled):
    c, auth, db = controlled
    for name, credentials in auth.items():
        info = c.get("/api/session", auth=credentials).raise_for_status()
        assert info.json() == {"user": name, "role": name, "controlled": True}
        assert info.headers["Cache-Control"] == "no-store"
        assert info.headers["X-Frame-Options"] == "DENY"
        assert info.headers["X-Content-Type-Options"] == "nosniff"
        first = _dashboard(c, credentials)
        assert first["tick"] == 0
        assert c.get(first["report"]["csv_url"], auth=credentials).status_code == 200
    viewer, reviewer, operator = auth["viewer"], auth["reviewer"], auth["operator"]
    payload = _decision(first)
    uri = "/api/review/" + payload["id"]
    assert c.post("/api/review", json=payload, auth=viewer).status_code == 403
    for role in (viewer, reviewer):
        for path in ("/api/advance", "/api/reset"):
            assert c.post(path, auth=role).status_code == 403
        for path in ("/api/ops", "/metrics"):
            assert c.get(path, auth=role).status_code == 403
    for headers in (
        {"Origin": "https://other.example.invalid"},
        {"Sec-Fetch-Site": "cross-site"},
    ):
        assert (
            c.post(
                "/api/review", headers=headers, json=payload, auth=reviewer
            ).status_code
            == 403
        )
        assert c.post("/api/advance", headers=headers, auth=operator).status_code == 403
    assert c.get(uri, auth=viewer).json() == []
    first_update = c.post(
        "/api/review", json=payload, auth=reviewer, headers={"Origin": BASE}
    ).raise_for_status()
    next_update = c.post(
        "/api/review",
        json={**payload, "version": 1, "state": "closed", "note": "已经确认"},
        auth=operator,
    ).raise_for_status()
    history = c.get(uri, auth=viewer).raise_for_status().json()
    assert [(item["actor"], item["request_id"]) for item in history] == [
        ("reviewer", first_update.headers["X-Request-ID"]),
        ("operator", next_update.headers["X-Request-ID"]),
    ]
    assert c.post("/api/advance", auth=operator).raise_for_status().json()["tick"] == 1
    assert c.post("/api/reset", auth=operator).raise_for_status().json()["tick"] == 0
    assert c.get(uri, auth=reviewer).json() == history


def test_concurrent_followups_one_winner_and_stale_window_cannot_overwrite(controlled):
    c, auth, db = controlled
    operator = auth["operator"]
    payload = _decision(_dashboard(c, operator))
    uri = "/api/review/" + payload["id"]

    def submit(role):
        return c.post(
            "/api/review", auth=auth[role], json={**payload, "note": "先核对 " + role}
        )

    roles = ("operator", "reviewer")
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(submit, roles))
    assert sorted(r.status_code for r in results) == [200, 409]
    index = next(i for i, r in enumerate(results) if r.status_code == 200)
    history = c.get(uri, auth=operator).raise_for_status().json()
    assert len(history) == 1
    assert history[0]["actor"] == roles[index]
    assert history[0]["note"] == "先核对 " + roles[index]
    assert history[0]["request_id"] == results[index].headers["X-Request-ID"]
    c.post("/api/advance", auth=operator).raise_for_status()
    assert (
        c.post(
            "/api/review",
            auth=operator,
            json={**payload, "version": 1, "state": "closed"},
        ).status_code
        == 409
    )
    assert c.get(uri, auth=operator).json() == history


def test_rollback_if_author_write_fails(controlled):
    c, auth, db = controlled
    reviewer = auth["reviewer"]
    payload = _decision(_dashboard(c, reviewer))
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("""CREATE TRIGGER fail_author BEFORE INSERT ON review_authors
            BEGIN SELECT RAISE(ABORT, 'simulated write failure'); END""")
    with TestClient(c.app, base_url=BASE, raise_server_exceptions=False) as client:
        assert (
            client.post("/api/review", auth=reviewer, json=payload).status_code == 500
        )
    with closing(sqlite3.connect(db)) as conn, conn:
        for name in ("decisions", "review_authors"):
            assert conn.execute("SELECT count(*) FROM " + name).fetchone() == (0,)
        conn.execute("DROP TRIGGER fail_author")
    assert (
        c.post("/api/review", auth=reviewer, json=payload)
        .raise_for_status()
        .json()["version"]
        == 1
    )


def test_controlled_switch_isolates_reports_reviews_and_investigations(
    controlled, monkeypatch
):
    c, auth, db = controlled
    viewer, reviewer = auth["viewer"], auth["reviewer"]
    first = _dashboard(c, viewer)
    payload = _decision(first)
    c.post("/api/review", json=payload, auth=reviewer).raise_for_status()
    history_url = "/api/review/" + payload["id"]
    history = c.get(history_url, auth=viewer).raise_for_status().json()
    assert len(history) == 1
    result = (
        c.post(
            "/api/agent",
            auth=viewer,
            json={"role": "audit", "question": "核对 HD-0640"},
        )
        .raise_for_status()
        .json()
    )
    assert result["actor"] == "viewer"
    report_url = "/api/reports/" + first["report"]["id"]
    links = [
        report_url,
        report_url + ".csv",
        report_url + ".xlsx",
        "/api/investigations/" + result["run_id"],
    ]
    for link in links:
        c.get(link, auth=viewer).raise_for_status()
    monkeypatch.setenv("DRIVEWATCH_LEDGER_DIR", str(ROOT / "data/ledger"))
    assert c.get("/api/reports", auth=viewer).json() == []
    for link in links:
        assert c.get(link, auth=viewer).status_code == 404
    assert c.get(history_url, auth=viewer).json() == []
    other = _dashboard(c, viewer)
    assert other["report"]["dataset_id"] != first["report"]["dataset_id"]
    assert not any(row["note"] for row in other["report"]["reviews"])
    assert c.post("/api/review", auth=reviewer, json=payload).status_code == 409
    monkeypatch.delenv("DRIVEWATCH_LEDGER_DIR")
    assert c.get(history_url, auth=viewer).json() == history
    for link in links:
        c.get(link, auth=viewer).raise_for_status()


def test_ops_and_metrics_are_bounded_and_ready_checks_fail_closed(
    controlled, monkeypatch, tmp_path
):
    c, auth, db = controlled
    operator = auth["operator"]
    first = _dashboard(c, operator)
    _dashboard(c, operator)
    _dashboard(c, operator)
    old = first["report"]["id"]
    c.get("/api/reports/" + old, auth=operator).raise_for_status()
    ops = c.get("/api/ops", auth=operator).raise_for_status().json()
    assert ops["statements"] == 1 and ops["journal_mode"] == "wal"
    assert ops["cache_hits"] >= 1 and ops["cache_misses"] >= 1
    metrics = c.get("/metrics", auth=operator).raise_for_status()
    assert "drivewatch_http_requests_total" in metrics.text
    assert "drivewatch_http_duration_seconds_bucket" in metrics.text
    assert "/api/reports/{key}" in metrics.text
    assert old not in metrics.text and operator[1] not in metrics.text
    monkeypatch.setenv("DRIVEWATCH_LEDGER_DIR", str(tmp_path / "missing"))
    assert c.get("/health/live").raise_for_status().json() == {"status": "live"}
    ready = c.get("/health/ready")
    assert ready.status_code == 503 and ready.json() == {"status": "unavailable"}
    failed = c.get("/api/dashboard", auth=operator)
    assert (
        failed.status_code == 422
        and "budget.csv" not in failed.text
        and str(tmp_path) not in failed.text
    )
    monkeypatch.delenv("DRIVEWATCH_LEDGER_DIR")
    assert c.get("/health/ready").raise_for_status().json() == {"status": "ready"}


def test_named_accounts_hot_rotation_and_revocation(
    factory, tmp_path, monkeypatch, capsys
):
    from processlab.access import main

    file = tmp_path / "accounts.json"
    assert (
        main(
            [
                "--out",
                str(file),
                "--account",
                "mei.01:reviewer",
                "--account",
                "peng_02:reviewer",
                "--account",
                "yan-03:operator",
                "--account",
                "yan-04:viewer",
            ]
        )
        == 0
    )
    lines = capsys.readouterr().out.splitlines()
    assert "仅供本地联调" not in lines[0]
    passwords = dict(line.split() for line in lines[1:])
    assert set(passwords) == {"mei.01", "peng_02", "yan-03", "yan-04"}
    auth = {name: (name, secret) for name, secret in passwords.items()}
    assert not any(pw in file.read_text() for pw in passwords.values())
    monkeypatch.setenv("DRIVEWATCH_ENV", "controlled")
    monkeypatch.setenv("DRIVEWATCH_AUTH_FILE", str(file))
    with TestClient(factory(), base_url=BASE) as c:
        # Requests are bound to the path and mode selected at startup.
        monkeypatch.delenv("DRIVEWATCH_ENV")
        monkeypatch.delenv("DRIVEWATCH_AUTH_FILE")
        assert c.get("/api/session", auth=auth["mei.01"]).json() == dict(
            user="mei.01", role="reviewer", controlled=True
        )
        current = _dashboard(c, auth["yan-04"])
        payload = _decision(current)
        c.post("/api/review", json=payload, auth=auth["mei.01"]).raise_for_status()
        uri = "/api/review/" + payload["id"]
        initial = c.get(uri, auth=auth["peng_02"]).raise_for_status().json()
        assert initial[0]["actor"] == "mei.01"
        staged = tmp_path / "next.json"
        assert (
            main(
                [
                    "--out",
                    str(staged),
                    "--from-file",
                    str(file),
                    "--account",
                    "mei.01:viewer",
                    "--revoke",
                    "yan-04",
                ]
            )
            == 0
        )
        issued = capsys.readouterr().out.strip().splitlines()
        assert len(issued) == 2
        user, new_secret = issued[-1].split()
        assert user == "mei.01" and new_secret != passwords[user]
        assert c.get("/api/session", auth=auth["yan-04"]).status_code == 200
        staged.replace(file)
        for name in ("mei.01", "yan-04"):
            assert c.get("/api/session", auth=auth[name]).status_code == 401
        assert c.get("/api/session", auth=(user, new_secret)).json()["role"] == "viewer"
        update = {**payload, "version": 1, "state": "closed", "note": "补证齐备"}
        assert (
            c.post("/api/review", json=update, auth=(user, new_secret)).status_code
            == 403
        )
        c.post("/api/review", json=update, auth=auth["peng_02"]).raise_for_status()
        records = c.get(uri, auth=auth["yan-03"]).raise_for_status().json()
        assert [r["actor"] for r in records] == ["mei.01", "peng_02"]
        assert records[:1] == initial
        assert (
            main(
                ["--out", str(staged), "--from-file", str(file), "--revoke", "peng_02"]
            )
            == 0
        )
        assert "密码" not in capsys.readouterr().out
        staged.replace(file)
        assert c.get("/api/session", auth=auth["peng_02"]).status_code == 401
        assert c.get(uri, auth=auth["yan-03"]).json() == records


def test_bad_runtime_config_never_falls_back_to_local_or_stale_accounts(
    controlled, tmp_path
):
    c, auth, db = controlled
    file = tmp_path / "private" / "users.json"
    keep = tmp_path / "valid.json"
    file.replace(keep)
    valid = keep.read_text()
    record = json.dumps(json.loads(valid)["operator"])
    duplicate = '{"operator":' + record + ',"operator":' + record + "}"

    def denied():
        with pytest.raises(RuntimeError):
            c.app.state.check_credentials()
        for result in (
            c.get("/api/dashboard", auth=auth["operator"]),
            c.post("/api/advance", auth=auth["operator"]),
            c.get("/api/session"),
        ):
            assert result.status_code == 503
            assert str(tmp_path) not in result.text and "operator" not in result.text
        assert c.get("/health/live").status_code == 200

    denied()
    file.symlink_to(keep)
    denied()
    file.unlink()
    for content, mode in [
        (valid, 0o644),
        (duplicate, 0o400),
        ("", 0o400),
        (valid + " " * 65536, 0o400),
        ("invalid", 0o400),
        ("{}", 0o400),
    ]:
        file.write_text(content)
        file.chmod(mode)
        denied()
        file.unlink()
    keep.replace(file)
    assert c.app.state.check_credentials() is None
    assert _dashboard(c, auth["operator"])["tick"] == 0


def test_personal_cli_rejects_ambiguous_accounts_without_publishing(tmp_path, capsys):
    from processlab.access import main

    old = tmp_path / "original.json"
    new = tmp_path / "staged.json"
    assert main(["--out", str(old)]) == 0
    assert "仅供本地联调" in capsys.readouterr().out
    initial = old.read_bytes()
    for args in (
        ["--account", "bad role:reviewer"],
        ["--account", "person:unknown"],
        ["--account", "legacy:reviewer"],
        ["--account", "local:reviewer"],
        ["--account", "a:viewer", "--account", "a:operator"],
        ["--revoke", "viewer"],
        ["--from-file", str(old), "--revoke", "absent"],
        ["--from-file", str(old), "--revoke", "viewer", "--account", "viewer:operator"],
        [
            "--from-file",
            str(old),
            "--revoke",
            "viewer",
            "--revoke",
            "operator",
            "--revoke",
            "reviewer",
        ],
    ):
        with pytest.raises(SystemExit) as exc:
            main(["--out", str(new), *args])
        assert exc.value.code == 2
        assert not new.exists() and old.read_bytes() == initial
        assert not capsys.readouterr().out
    with pytest.raises(ValueError):
        create_credentials(new, [f"u{i}:viewer" for i in range(257)])
    assert not new.exists()
