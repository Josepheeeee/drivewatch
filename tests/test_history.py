"""Real compressed artifact, independent recomputation and failure paths."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import duckdb
import pytest

from processlab import history

ROOT = Path(__file__).resolve().parents[1]


def test_generated_history_independent_counts_and_shift_grid():
    data = history.history_overview(58)
    meta = data["manifest"]
    assert meta["workers"] == meta["worker_count"] == 4
    assert meta["day_count"] == 58 and meta["window_count"] == 58 * 2 * 48
    assert meta["unit_count"] == meta["distinct_drives"] >= 150000
    assert meta["defect_count"] == sum(row["count"] for row in data["pareto"])
    assert meta["line_counts"] == {r["line"]: r["completed"] for r in data["lines"]}
    assert meta["defect_counts"] == {r["code"]: r["count"] for r in data["pareto"]}
    assert data["daily"][0]["date"] == "2026-04-01"
    assert data["daily"][-1]["date"] == "2026-05-28"
    assert data == json.loads(json.dumps(data, allow_nan=False))
    with duckdb.connect(":memory:") as db:
        db.read_parquet(str(history._FOLDER / "units.parquet")).create_view("units")
        assert db.sql("""
            SELECT count(DISTINCT drive), count(DISTINCT (device, completed_at)),
                   count(DISTINCT batch), count(DISTINCT operation), count(defect)
            FROM units
        """).fetchone() == (meta["unit_count"], meta["unit_count"], 1624, 5, meta["defect_count"])
        assert db.sql("""
            SELECT count(*) FROM (
                SELECT work_date, line FROM units
                GROUP BY work_date, line
                HAVING count(DISTINCT window_end) = 48
                   AND min(window_end)::TIME = TIME '08:10' AND max(window_end)::TIME = TIME '16:00'
                   AND bool_and(completed_at >= window_end - INTERVAL '10 minutes'
                                AND completed_at < window_end)
            )
        """).fetchone()[0] == 58 * 2
        assert db.sql("""
            SELECT count(*) FROM (
                SELECT batch FROM units GROUP BY batch
                HAVING count(DISTINCT (work_date,line,device)) <> 1 OR count(DISTINCT window_end) <> 12
            )
        """).fetchone()[0] == 0


def test_scope_rollups_rates_and_concurrent_queries():
    with ThreadPoolExecutor(3) as pool:
        all_rows, l1, l2 = pool.map(lambda line: history.history_overview(14, line),
                                    ("ALL", "L01", "L02"))
    assert all_rows["daily"][0]["date"] == "2026-05-15"
    assert len(l2["daily"]) == 14 and len(history.history_overview(1)["daily"]) == 1
    assert l1["lines"] == [all_rows["lines"][0]]
    assert l2["lines"] == [all_rows["lines"][1]]
    for result in (l1, l2, all_rows):
        assert result["summary"]["defects"] == sum(s["count"] for s in result["pareto"])
        for group in ("daily", "devices", "operations", "lines"):
            for key in ("completed", "defects"):
                assert sum(row[key] for row in result[group]) == result["summary"][key]
    for a, b, c in zip(all_rows["daily"], l1["daily"], l2["daily"], strict=True):
        assert a["date"] == b["date"] == c["date"]
        for k in ("defects", "completed"):
            assert a[k] == b[k] + c[k]
        assert abs(a["defect_rate"] - 100 * a["defects"] / a["completed"]) <= 0.00501
    assert max(l2["daily"], key=lambda x: x["defect_rate"])["date"] in ("2026-05-21", "2026-05-22")


def test_batch_drilldown_includes_accepted_and_rejected_units_in_order():
    data = history.history_overview()
    top = data["top_batches"][0]
    assert len(data["top_batches"]) == 10
    batch = history.history_batch(top["batch"])
    rows = batch.pop("units")
    assert batch == top
    assert len(rows) == len({r["drive"] for r in rows}) == top["completed"]
    assert sum(bool(r["defect"]) for r in rows) == top["defects"] < len(rows)
    assert [r["time"] for r in rows] == sorted(r["time"] for r in rows)
    assert all(r["time"].startswith(batch["date"]) and r["window_end"] > r["time"] for r in rows)
    assert all(r["operation"] and "defect" in r for r in rows)


def test_reject_out_of_scope_and_unknown_inputs():
    for days in (None, 0, 59, True, 1.0, "7"):
        with pytest.raises(ValueError, match="天数"):
            history.history_overview(days)
    with pytest.raises(ValueError, match="产线"):
        history.history_overview(line="L03")
    for batch in ("", "B261201-L02-12", "unknown", None):
        with pytest.raises(ValueError, match="批次"):
            history.history_batch(batch)


@pytest.fixture
def copy_history(tmp_path, monkeypatch):
    folder = tmp_path / "history"
    shutil.copytree(history._FOLDER, folder)
    monkeypatch.setattr(history, "_FOLDER", folder)
    return folder


def test_recheck_same_size_same_mtime_and_corrupt_parquet(copy_history):
    top = history.history_overview()["top_batches"][0]["batch"]
    path = copy_history / "units.parquet"
    attr = path.stat()
    raw = path.read_bytes()
    path.write_bytes(b"XXXX" + raw[4:-4] + b"XXXX")
    os.utime(path, ns=(attr.st_atime_ns, attr.st_mtime_ns))
    for fun in (history.history_overview, lambda: history.history_batch(top)):
        with pytest.raises(ValueError, match="校验失败"):
            fun()
    # Even if someone recalculated the checksum, an invalid Parquet must not pass.
    manifest_path = copy_history / "manifest.json"
    meta = json.loads(manifest_path.read_text())
    meta["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    manifest_path.write_text(json.dumps(meta))
    with pytest.raises(ValueError, match="Parquet"):
        history.history_batch(top)


def test_missing_inputs_bad_manifest_and_change_during_query(copy_history, monkeypatch):
    file = copy_history / "manifest.json"
    original = file.read_text()
    for payload in ("{}", "{", "[]"):
        file.write_text(payload)
        with pytest.raises(ValueError, match="校验失败"):
            history.history_overview()
    file.unlink()
    with pytest.raises(ValueError, match="校验失败"):
        history.history_overview()
    file.write_text(original)
    rows = history._rows

    def change_during_query(*args):
        result = rows(*args)
        file.write_text(json.dumps({**json.loads(original), "seed": 0}))
        return result

    monkeypatch.setattr(history, "_rows", change_during_query)
    with pytest.raises(ValueError, match="文件已变更"):
        history.history_overview()


def test_real_spawn_matches_four_worker_artifact_with_two_children(tmp_path):
    run = subprocess.run(
        [sys.executable, "-B", str(ROOT / "scripts/generate_history.py"), "--out", str(tmp_path),
         "--workers", "2"], capture_output=True, text=True, check=True, timeout=90,
    )
    result = json.loads(run.stdout)
    original = history.history_overview()["manifest"]
    assert result["workers"] == result["worker_count"] == 2
    assert result["sha256"] == original["sha256"]
    assert (tmp_path / "units.parquet").read_bytes() == (history._FOLDER / "units.parquet").read_bytes()


def test_warm_content_cache_rechecks_manifest_and_isolates_mutations(copy_history, monkeypatch):
    called = []
    orig = history._snapshot

    def observed(*args):
        called.append(1)
        return orig(*args)

    monkeypatch.setattr(history, "_snapshot", observed)
    with ThreadPoolExecutor(8) as pool:
        views = list(pool.map(lambda _: history.history_overview(), range(8)))
    assert len(called) == 1  # one actual DB load even with concurrent cold requests
    assert all(v == views[0] for v in views)
    views[0]["daily"][0]["completed"] = 0
    assert views[1]["daily"][0]["completed"] > 0 and history.history_overview() == views[1]
    top = views[1]["top_batches"][0]["batch"]
    detail = history.history_batch(top)
    detail["units"][0]["drive"] = "changed"
    assert history.history_batch(top)["units"][0]["drive"] != "changed"
    assert len(called) == 2
    meta = copy_history / "manifest.json"
    payload = json.loads(meta.read_text())
    payload["seed"] += 1
    meta.write_text(json.dumps(payload))
    assert history.history_overview()["manifest"]["seed"] == payload["seed"]
    assert len(called) == 3
    payload["defect_count"] += 1
    meta.write_text(json.dumps(payload))
    with pytest.raises(ValueError, match="校验失败"):
        history.history_overview()


def test_bounded_lru_and_oversized_payload_not_stored(copy_history, monkeypatch):
    from collections import OrderedDict
    monkeypatch.setattr(history, "_CACHE", OrderedDict())
    monkeypatch.setattr(history, "_CACHE_ENTRIES", 2)
    for days in (3, 4, 3, 5):
        history.history_overview(days)
    assert [k[-1] for k in history._CACHE] == [("overview", 3, "ALL"), ("overview", 5, "ALL")]
    assert sum(map(len, history._CACHE.values())) <= history._CACHE_BYTES
    history._CACHE.clear()
    monkeypatch.setattr(history, "_CACHE_BYTES", 10)
    assert history.history_overview(2)["summary"]["completed"] > 0
    assert not history._CACHE
