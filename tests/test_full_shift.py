"""One complete synthetic shift without a browser or a production mail service."""

import sqlite3
from contextlib import closing
from fastapi.testclient import TestClient
from processlab.server import create_app, watch_window


def test_shift_continuity_and_deliveries(tmp_path):
    path = tmp_path / "shift.sqlite3"
    receipts = tmp_path / "mail"
    for tick in range(49):
        assert watch_window(path, first=(tick == 0)) == tick
    with TestClient(create_app(path)) as c:
        end = c.get("/api/dashboard").json()
        statements = c.get("/api/reports").json()
        assert len(statements) == 49
        assert statements[0]["as_of"].endswith("16:00")
        assert statements[-1]["as_of"].endswith("08:00")
        assert end["tick"] == 48
        # At handover the 15:20 order queue is still delayed. Time alone cannot clear it.
        active = {a["id"] for a in end["monitor"]["alerts"]}
        assert active == {"SIM-L02-05291520-process"}
        assert active <= {
            i["ref"] for i in end["report"]["reviews"] if i["state"] == "open"
        }
        sent = end["mail"]
        opened = {m["id"] for m in sent if m["kind"] == "alert"}
        resolved = {
            m["id"].removeprefix("ok-") for m in sent if m["kind"] == "recovery"
        }
        assert (len(opened), len(resolved)) == (13, 12)
        assert opened == resolved | active
        assert not resolved.intersection(active)
        assert (
            len(sent)
            == len(opened) + len(resolved) + 1
            == len(list(receipts.glob("*.eml")))
        )
        assert watch_window(path) == 48
        assert c.post("/api/advance").json() == end
        assert c.get("/api/reports").json() == statements
        assert c.post("/api/reset").json()["report"]["id"] == statements[-1]["id"]
    with closing(sqlite3.connect(path)) as db:
        assert db.execute(
            "select count(*) from mail_delivery where status='done' and attempts=1"
        ).fetchone()[0] == len(sent)
