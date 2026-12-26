"""Exercise live WAL, cold restores, damaged copies and CLI errors in temp dirs."""

from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3

from fastapi.testclient import TestClient
import pytest

from processlab.backup import create_backup, main, restore_backup, verify_backup
from processlab.mail_delivery import deliver_once


@pytest.fixture
def app_factory(tmp_path, monkeypatch):
    for name in (
        "DRIVEWATCH_MONITOR_DIR",
        "DRIVEWATCH_LEDGER_DIR",
        "DRIVEWATCH_REFERRALS",
        "DRIVEWATCH_ENV",
        "DRIVEWATCH_AUTH_FILE",
        "PROCESS_WATCH_SECONDS",
        "PROCESS_MODEL",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PROCESS_DB", str(tmp_path / "live.sqlite3"))
    from processlab.server import create_app

    return create_app


@pytest.fixture
def live(tmp_path, app_factory):
    db = tmp_path / "live.sqlite3"
    with TestClient(app_factory(db)) as client:
        client.get("/api/dashboard").raise_for_status()
    return db


def digest_path(file):
    return Path(str(file) + ".sha256")


def test_online_wal_backup_then_restore_after_source_reset(tmp_path, app_factory):
    live = tmp_path / "在线 #1?.sqlite3"
    archive = tmp_path / "保留" / "快照.sqlite3"
    target = tmp_path / "恢复.sqlite3"
    with closing(sqlite3.connect(live)) as writer, TestClient(app_factory(live)) as c:
        assert writer.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        first = c.get("/api/dashboard").raise_for_status().json()["report"]
        uri = "/api/reports/" + first["id"]
        original = c.get(uri).raise_for_status().json()
        old_csv = c.get(first["csv_url"]).raise_for_status().content
        item = first["reviews"][-1]["id"]
        for version, state, note in [
            (0, "follow_up", "查原单"),
            (1, "closed", "已复核"),
        ]:
            c.post(
                "/api/review",
                json=dict(id=item, tick=0, version=version, state=state, note=note),
            ).raise_for_status()
        decisions = c.get("/api/review/" + item).raise_for_status().json()
        assert [d["version"] for d in decisions] == [1, 2]
        assert all(d["request_id"] for d in decisions)
        c.post("/api/advance").raise_for_status()
        current = c.post("/api/advance").raise_for_status().json()
        assert current["tick"] == 2 and len(current["mail"]) == 5
        trace = (
            c.post(
                "/api/agent",
                json={"role": "audit", "question": "查 HD-0640", "tick": 2},
            )
            .raise_for_status()
            .json()
        )
        mail_folder = tmp_path / "mail"
        assert deliver_once(live, mail_folder)["written"] == 5
        assert Path(str(live) + "-wal").stat().st_size > 0
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("DELETE FROM mail")
        status = create_backup(live, archive)
        assert writer.execute("SELECT COUNT(*) FROM mail").fetchone() == (0,)
        writer.rollback()
        assert status == verify_backup(archive)
        assert status["integrity"] == "ok" and status["usable"]
        assert status["tick"] == 2
        assert status["counts"]["mail"] == status["counts"]["mail_delivery"] == 5
        assert status["counts"]["decisions"] == status["counts"]["review_authors"] == 2
        assert status["counts"]["investigations"] == 1
        assert status["counts"]["statements"] >= 3
        assert (
            c.get("/api/dashboard").raise_for_status().json()["mail"] == current["mail"]
        )
        assert c.post("/api/reset").raise_for_status().json()["tick"] == 0
    assert not Path(str(archive) + "-wal").exists()
    for file in (archive, digest_path(archive)):
        assert file.stat().st_mode & 0o077 == 0
    new = restore_backup(archive, target)
    assert new == verify_backup(target) == {**status, "file": str(target)}
    assert not archive.samefile(target)
    with TestClient(app_factory(target)) as c:
        restored = c.get("/api/dashboard").raise_for_status().json()
        assert restored["tick"] == 2 and restored["mail"] == current["mail"]
        assert c.get(uri).raise_for_status().json() == original
        assert c.get(first["csv_url"]).raise_for_status().content == old_csv
        assert c.get("/api/review/" + item).raise_for_status().json() == decisions
        assert (
            c.get("/api/investigations/" + trace["run_id"]).raise_for_status().json()
            == trace
        )
        assert deliver_once(target, mail_folder)["skipped"] == 5
        assert c.post("/api/advance").raise_for_status().json()["tick"] == 3
    assert verify_backup(archive) == status
    with TestClient(app_factory(live)) as c:
        assert c.get("/api/dashboard").raise_for_status().json()["tick"] == 0


def test_corruption_and_invalid_digest_never_publish(live, tmp_path):
    archive, target = tmp_path / "a.db", tmp_path / "b.db"
    create_backup(live, archive)
    altered = bytearray(archive.read_bytes())
    altered[0] ^= 255
    archive.write_bytes(altered)
    with pytest.raises(ValueError, match="SHA-256"):
        restore_backup(archive, target)
    digest_path(archive).write_text(hashlib.sha256(altered).hexdigest())
    with pytest.raises((ValueError, sqlite3.DatabaseError)):
        restore_backup(archive, target)
    digest_path(archive).write_text("bad-digest")
    with pytest.raises(ValueError, match="摘要格式"):
        verify_backup(archive)
    digest_path(archive).unlink()
    with pytest.raises(ValueError, match="摘要"):
        restore_backup(archive, target)
    assert not target.exists() and not digest_path(target).exists()


def test_refuse_to_overwrite_db_digest_or_sidecars(live, tmp_path):
    archive = tmp_path / "archive.db"
    create_backup(live, archive)
    original = live.read_bytes()
    with pytest.raises(FileExistsError):
        create_backup(live, live)
    with pytest.raises(FileExistsError):
        restore_backup(archive, live)
    for i, suffix in enumerate(("", ".sha256", "-wal", "-shm", "-journal")):
        target = tmp_path / f"restore{i}.db"
        sentinel = Path(str(target) + suffix)
        sentinel.write_bytes(b"preserve")
        for operation in (create_backup, restore_backup):
            with pytest.raises((ValueError, FileExistsError)):
                operation(live if operation == create_backup else archive, target)
        assert sentinel.read_bytes() == b"preserve"
        if suffix:
            assert not target.exists()
        if suffix != ".sha256":
            assert not digest_path(target).exists()
    assert live.read_bytes() == original


def test_reject_invalid_state_even_when_sqlite_is_healthy(live, tmp_path):
    archive = tmp_path / "archive.db"
    with closing(sqlite3.connect(live)) as db, db:
        db.execute("UPDATE statements SET payload='broken'")
    with pytest.raises(ValueError, match="JSON"):
        create_backup(live, archive)
    unrelated = tmp_path / "other.db"
    with closing(sqlite3.connect(unrelated)) as db, db:
        db.execute("CREATE TABLE other(value)")
    with pytest.raises(ValueError, match="DriveWatch"):
        create_backup(unrelated, archive)
    missing = tmp_path / "missing.db"
    with pytest.raises(ValueError):
        create_backup(missing, archive)
    assert not any(p.exists() for p in (archive, digest_path(archive), missing))


def test_cli_returns_failure_status_and_no_row_data(live, tmp_path, capsys):
    archive, target = tmp_path / "archive.db", tmp_path / "new.db"
    assert main(["create", "--out", str(archive)]) == 0
    output = capsys.readouterr().out
    status = json.loads(output.splitlines()[-1])
    assert "HD-0640" not in output and "body" not in output
    assert status["integrity"] == "ok"
    assert main(["verify", str(archive)]) == 0
    assert main(["restore", str(archive), "--out", str(target)]) == 0
    assert main(["restore", str(archive), "--out", str(target)]) == 1
    assert "已存在" in capsys.readouterr().err
    archive.write_bytes(b"damaged")
    assert main(["verify", str(archive)]) == 1
    assert "SHA-256" in capsys.readouterr().err
