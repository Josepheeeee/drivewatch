"""Benchmark methodology checks, including a disposable loopback server."""

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("bench_reads", ROOT / "scripts/bench_reads.py")
bench = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bench)


def test_isolated_environment_and_real_http_end_to_end(tmp_path, monkeypatch):
    forbidden = {
        "DRIVEWATCH_AUTH_FILE", "DRIVEWATCH_ENV", "DRIVEWATCH_MONITOR_DIR",
        "PROCESS_WATCH_SECONDS", "PROCESS_MODEL", "HTTP_PROXY", "ALL_PROXY", "NO_PROXY",
    }
    for key in forbidden:
        monkeypatch.setenv(key, "invalid")
    monkeypatch.setenv("DRIVEWATCH_LEDGER_DIR", str(tmp_path / "absent"))
    monkeypatch.setenv("DRIVEWATCH_REFERRALS", str(tmp_path / "absent.csv"))
    db = tmp_path / "untouched.sqlite3"
    monkeypatch.setenv("PROCESS_DB", str(db))
    env = bench._env(tmp_path)
    assert not (forbidden & set(env))
    assert Path(env["PROCESS_DB"]).parent == tmp_path
    assert env["DRIVEWATCH_LEDGER_DIR"] == str(ROOT / "data/large-ledger")
    assert env["DRIVEWATCH_REFERRALS"] == str(ROOT / "data/large-referrals.csv")
    result = bench.run()
    assert not db.exists()
    assert result["synthetic"] is True
    assert result["requests"] == 80 and result["clients"] == 8 and result["errors"] == 0
    assert result["server_workers"] == 1
    assert 0 < result["p50_ms"] <= result["p95_ms"]
    assert result["requests_per_second"] > 0
    assert {k: v["requests"] for k, v in result["routes"].items()} == {
        "dashboard": 16, "history": 24, "reports": 16, "report": 16, "batch": 8,
    }


def test_nearest_rank_and_failures_remain_in_denominator():
    rows = [("history", i, "") for i in range(1, 20)] + [("history", 500, "HTTP 503")]
    stats = bench._stats(rows)
    assert stats["requests"] == 20 and stats["errors"] == 1
    assert stats["p50_ms"] == 10 and stats["p95_ms"] == 19
    assert stats["error_types"] == {"HTTP 503": 1}
    assert bench._stats(rows[:8])["p95_ms"] == 8


def test_malformed_or_wrong_http_200_is_counted_as_failure():
    class WrongResponse:
        status_code = 200

        def json(self):
            return {}

    class BrokenClient:
        def get(self, path):
            return WrongResponse()

    results = bench._measure(
        [BrokenClient() for _ in range(8)],
        {key: "/" for key in bench.PLAN},
        {},
    )
    assert results["errors"] == results["requests"] == 80
    assert results["error_types"] == {"invalid_payload": 80}
    # The numeric count can be correct even though the row IDs are all duplicated.
    bad = {
        "batch": "B260522-L02-23", "device": "SIM-L02-EQ2", "completed": 98, "defects": 19,
        "units": [{"drive": "duplicated", "defect": "接口异常" if i < 19 else None} for i in range(98)],
    }
    with pytest.raises(ValueError, match="业务校验"):
        bench._validate("batch", bad, {})


def test_benchmark_refuses_non_synthetic_sources(tmp_path, monkeypatch):
    monkeypatch.setattr(bench, "LEDGER", tmp_path)
    (tmp_path / "manifest.json").write_text('{"synthetic":false}', encoding="utf-8")
    with pytest.raises(ValueError, match="业务校验"):
        bench._inputs()
