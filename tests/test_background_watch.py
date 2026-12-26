"""One writer, no open UI, no external mail transport."""

import sqlite3
from contextlib import closing
from time import monotonic, sleep
from fastapi.testclient import TestClient
from processlab.server import create_app, watch_window


def test_scheduled_without_browser_persists_statements_and_resumes(
    tmp_path, monkeypatch
):
    path = tmp_path / "watch.sqlite3"
    monkeypatch.setenv("PROCESS_WATCH_SECONDS", "1")
    with TestClient(create_app(path)) as client:
        assert len(list((tmp_path / "mail").glob("*.eml"))) == 4
        deadline = monotonic() + 6
        while (
            monotonic() < deadline and len(list((tmp_path / "mail").glob("*.eml"))) < 5
        ):
            sleep(0.05)
        assert len(list((tmp_path / "mail").glob("*.eml"))) >= 5
        with closing(sqlite3.connect(path)) as db:
            tick = db.execute("select tick from clock").fetchone()[0]
            assert tick >= 2
            assert (
                db.execute("select count(*) from statements").fetchone()[0] == tick + 1
            )
        assert client.post("/api/reset").status_code == 409
        assert client.post("/api/advance").status_code == 409
        view = client.get("/api/dashboard").json()
        assert view["tick"] >= 2 and view["watch_seconds"] == 1
    with closing(sqlite3.connect(path)) as db:
        paused = db.execute("select tick from clock").fetchone()[0]
    assert watch_window(path, True) == paused
    assert watch_window(path) == paused + 1
