"""Offline and loopback-only acceptance checks for the replay mail task."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from email import policy
from email.parser import BytesParser
from socketserver import StreamRequestHandler, TCPServer
from threading import Thread

import pytest
from fastapi.testclient import TestClient

from processlab import mail_delivery as task
from processlab.server import create_app


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "sample.sqlite"
    with closing(sqlite3.connect(path)) as con, con:
        con.execute("CREATE TABLE inputs(key TEXT PRIMARY KEY)")
        con.execute("INSERT INTO inputs VALUES('pilot-a')")
        con.execute(
            "CREATE TABLE mail(id TEXT PRIMARY KEY,time TEXT,subject TEXT,body TEXT,kind TEXT)"
        )
        con.execute(
            "INSERT INTO mail VALUES(?,?,?,?,?)",
            ("F-1", "2026-11-20 08:00", "质量告警", "请检查工单 W-12。", "alert"),
        )
    return path


def test_local_eml_with_real_dashboard_replay_and_recovery(tmp_path, monkeypatch):
    for k in (
        "DRIVEWATCH_LEDGER_DIR",
        "DRIVEWATCH_MONITOR_DIR",
        "DRIVEWATCH_REFERRALS",
    ):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(
        task.smtplib, "SMTP", lambda *a, **k: pytest.fail("unexpected network")
    )
    path, folder = tmp_path / "pilot.db", tmp_path / "mail"
    with TestClient(create_app(path)) as client:
        events = client.get("/api/dashboard").json()["mail"]
        assert len(events) == 4
        assert task.deliver_once(path, folder) == {
            "written": 4,
            "sent": 0,
            "failed": 0,
            "skipped": 0,
        }
        original = {p.name: p.read_bytes() for p in folder.glob("*.eml")}
        assert len(original) == 4
        subjects = set()
        for filename, raw in original.items():
            msg = BytesParser(policy=policy.default).parsebytes(raw)
            assert not msg.defects and b"\r\n\r\n" in raw
            assert msg["From"] == task.FROM and msg["To"] == task.TO
            assert msg["Message-ID"] == "<" + filename[:-4] + "@example.invalid>"
            assert msg["Date"].datetime.utcoffset().total_seconds() == 8 * 3600
            assert "仅供本机测试" in msg.get_content()
            subjects.add(str(msg["Subject"]))
        assert subjects == {"[DriveWatch 本机演示] " + e["subject"] for e in events}
        for _ in range(2):
            client.post("/api/advance").raise_for_status()
        assert task.deliver_once(path, folder)["written"] == 1
        client.post("/api/reset").raise_for_status()
        assert task.deliver_once(path, folder)["skipped"] == 4
        assert {p: (folder / p).read_bytes() for p in original} == original
        assert len(list(folder.glob("*.eml"))) == 5


class Sink(StreamRequestHandler):
    """Tiny loopback sink: record envelopes in RAM, optionally reject one delivery."""

    def handle(self):
        self.connection.settimeout(3)
        self.wfile.write(b"220 local test\r\n")
        while command := self.rfile.readline():
            verb = command.split(b" ", 1)[0].strip().lower()
            if verb == b"quit":
                self.wfile.write(b"221 bye\r\n")
                return
            if verb in (b"mail", b"rcpt"):
                self.server.envelopes.append(command.strip().lower())
            if verb == b"data":
                self.wfile.write(b"354 begin\r\n")
                lines = []
                while (line := self.rfile.readline()) and line != b".\r\n":
                    lines.append(line)
                self.server.messages.append(b"".join(lines))
                if len(self.server.messages) == 1:
                    self.wfile.write(b"451 temporarily unavailable\r\n")
                    continue
            self.wfile.write(b"250 ok\r\n")


def test_loopback_failure_retry_same_id_and_single_success(db, tmp_path):
    folder = tmp_path / "out"
    assert task.deliver_once(db, folder)["written"] == 1
    with TCPServer(("127.0.0.1", 0), Sink) as sink:
        sink.messages, sink.envelopes = [], []
        server = Thread(target=sink.serve_forever, args=(0.02,), daemon=True)
        server.start()
        try:
            port = sink.server_address[1]
            assert task.deliver_once(db, folder, smtp_port=port)["failed"] == 1
            with closing(sqlite3.connect(db)) as con:
                assert con.execute(
                    "SELECT status,attempts,last_error FROM mail_delivery WHERE destination LIKE 'smtp:%'"
                ).fetchone() == ("failed", 1, "SMTPDataError (451)")
            assert task.deliver_once(db, folder, smtp_port=port)["sent"] == 1
            assert task.deliver_once(db, folder, smtp_port=port)["skipped"] == 1
        finally:
            sink.shutdown()
            server.join(timeout=2)
        assert sink.messages == [next(folder.glob("*.eml")).read_bytes()] * 2
        assert (
            sink.envelopes
            == [
                b"mail from:<alerts@example.invalid>",
                b"rcpt to:<review@example.invalid>",
            ]
            * 2
        )
    with closing(sqlite3.connect(db)) as con:
        assert con.execute(
            "SELECT status,attempts,last_error FROM mail_delivery WHERE destination LIKE 'smtp:%'"
        ).fetchone() == ("done", 2, None)


def test_simultaneous_workers_and_changed_inputs(db, tmp_path, monkeypatch):
    out = tmp_path / "out"
    messages = []
    monkeypatch.setattr(task, "_send_local", lambda port, data: messages.append(data))
    with ThreadPoolExecutor(4) as pool:
        results = list(
            pool.map(lambda _: task.deliver_once(db, out, smtp_port=1025), range(4))
        )
    assert sum(item["written"] for item in results) == 1
    assert sum(item["sent"] for item in results) == len(messages) == 1
    with closing(sqlite3.connect(db)) as con, con:
        con.execute("UPDATE inputs SET key='pilot-b'")
    assert task.deliver_once(db, out, smtp_port=1025)["sent"] == 1
    assert len(set(messages)) == len(list(out.glob("*.eml"))) == 2


def test_no_overwriting_local_file_and_retry_when_resolved(db, tmp_path):
    out = tmp_path / "out"
    source = tmp_path / "source"
    task.deliver_once(db, source)
    eml = next(source.glob("*.eml"))
    out.mkdir()
    existing = out / eml.name
    existing.write_bytes(b"unrelated file")
    assert task.deliver_once(db, out)["failed"] == 1
    assert existing.read_bytes() == b"unrelated file"
    existing.rename(tmp_path / "preserved")
    assert task.deliver_once(db, out)["written"] == 1
    assert existing.read_bytes() == eml.read_bytes()


def test_watch_and_refusal_of_remote_host(db, tmp_path, monkeypatch):
    out = tmp_path / "out"
    args = ["--db", str(db), "--out", str(out)]
    for invalid in (
        ["--smtp-host", "remote.example.invalid"],
        ["--smtp-port", "25"],
        ["--smtp-port", "127.0.0.1:1025"],
        ["--watch", "0"],
    ):
        with pytest.raises(SystemExit):
            task.main([*args, *invalid])
    assert not out.exists()
    with pytest.raises(ValueError):
        task.deliver_once(db, out, smtp_port="remote.example.invalid")
    delays = []

    def sleep(seconds):
        delays.append(seconds)
        if len(delays) == 2:
            raise KeyboardInterrupt

    monkeypatch.setattr(task.time, "sleep", sleep)
    assert task.main([*args, "--watch", "2"]) == 0
    assert delays == [2, 2]
    assert len(list(out.glob("*.eml"))) == 1


def test_no_creation_or_delivery_before_initialization(tmp_path, db):
    missing = tmp_path / "missing.sqlite"
    assert task.main(["--db", str(missing)]) == 2
    assert not missing.exists()
    with closing(sqlite3.connect(db)) as con, con:
        con.execute("UPDATE mail SET subject=?", ("bad\r\nCc: x@example.invalid",))
    assert task.deliver_once(db, tmp_path / "out")["failed"] == 1
    assert not list(tmp_path.rglob("*.eml"))
