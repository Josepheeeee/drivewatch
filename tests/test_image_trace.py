"""Defect-photo matching, audit fidelity and read-only monitor integration."""

import asyncio
import csv
from io import StringIO
import json

import pytest
from fastapi.testclient import TestClient

from processlab.image_trace import audit_csv, audit_json, generate_archive, trace_images
from processlab.monitor import window_records
from processlab.server import create_app
from react_agent.context import Context
from react_agent.graph import investigate


def test_synthetic_archive_and_exact_pair_are_reproducible(monkeypatch):
    monkeypatch.setenv("DRIVEWATCH_MONITOR_DIR", "must-not-read")
    archive = generate_archive()
    assert archive == generate_archive() and all(r["synthetic"] for r in archive)
    assert trace_images() == trace_images(archive=list(reversed(archive)))
    assert trace_images(archive=[])["still_missing"] == trace_images()["total_pairs"]
    sample = next(r for r in archive if r["drive_id"] == "SIM-L01-05290800-D03")
    query = [(sample["drive_id"], sample["date"])]
    result = trace_images(pairs=query)
    assert result["synthetic"] is True
    assert result["total_pairs"] == result["exact_hits"] == 1
    (row,) = result["records"]
    assert row["match_stage"] == "exact" and row["confidence"] == 1.0
    assert row["filename"] == sample["filename"] and row["fault_code"] == "E03"
    assert row["evidence_reason"]


def test_date_window_both_directions_and_exact_priority():
    pairs = [("HD-0002", "2026-04-01"), ("HD-0640", "2026-05-29")]
    assert trace_images(pairs=pairs, date_window_days=0)["still_missing"] == 2
    result = trace_images(pairs=pairs)
    assert result["fuzzy_recovered"] == 2
    first, last = result["records"]
    assert first["matched_date"] == "2026-04-02" and "+1" in first["evidence_reason"]
    assert last["matched_date"] == "2026-05-28" and "-1" in last["evidence_reason"]
    assert all(
        r["match_stage"] == "fuzzy" and 0 < r["confidence"] < 1 for r in (first, last)
    )
    two_days = [("HD-0002", "2026-03-31")]
    assert trace_images(pairs=two_days)["still_missing"] == 1
    assert trace_images(pairs=two_days, date_window_days=2)["fuzzy_recovered"] == 1
    archive = generate_archive()
    earlier = {**archive[0], "date": "2026-03-31", "filename": "early.png"}
    for rows in ([earlier, *archive], [*archive, earlier]):
        (hit,) = trace_images(pairs=[("HD-0001", "2026-04-01")], archive=rows)["records"]
        assert hit["match_stage"] == "exact" and hit["filename"] != "early.png"


def test_all_synthetic_fail_samples_are_traceable_across_the_shift(monkeypatch):
    monkeypatch.delenv("DRIVEWATCH_MONITOR_DIR", raising=False)
    expected = {
        unit["id"]: unit["fault"].split()[0]
        for tick in range(-11, 49)
        for line in ("L01", "L02")
        for unit in window_records(tick, line)["units"]
        if unit["fault"]
    }
    audit = trace_images()
    assert audit_json(audit["records"]) == audit
    assert {
        r["drive_id"]: r["fault_code"]
        for r in audit["records"] if r["drive_id"].startswith("SIM-")
    } == expected


@pytest.mark.parametrize("serial", ["hd-0001", "HD1", "HDD-00001", "SN-HD-01", "SN-1"])
def test_sn_recovery_preserves_requested_and_archived_keys(serial):
    (row,) = trace_images(serial)["records"]
    assert row["drive_id"] == serial and row["matched_drive_id"] == "HD-0001"
    assert row["match_stage"] == "fuzzy" and "盘号" in row["evidence_reason"]


def test_scanner_variant_keeps_line_and_timestamp_distinct():
    (row,) = trace_images("siml0105290800d3")["records"]
    assert row["matched_drive_id"] == "SIM-L01-05290800-D03"
    assert trace_images("SIM-L10-5290800-D03")["still_missing"] == 1


def test_keyword_search_and_fuzzy_tokens_never_cross_drive_ids():
    exact = trace_images(keyword="划痕")
    assert exact["total_pairs"] == exact["exact_hits"] > 0
    for query in ("scrtch", "E-02"):
        recovered = trace_images(keyword=query)
        assert recovered["fuzzy_recovered"] == exact["total_pairs"]
        assert all(r["fault_code"] == "E02" for r in recovered["records"])
    assert trace_images(keyword="E99")["total_pairs"] == 0
    assert trace_images("HD-0001", keyword="E02")["still_missing"] == 1
    missing = trace_images(pairs=[("JC-0002", "2026-04-02")], keyword="scratch")
    (row,) = missing["records"]
    assert row["match_stage"] == "missing" and row["confidence"] == 0.0
    assert row["filename"] is row["matched_drive_id"] is None
    assert trace_images("HD-9999")["records"][0]["date"] is None


def test_json_and_csv_include_reconcilable_totals_and_per_pair_evidence():
    pairs = [(f"HD-{n:04d}", "2026-04-01") for n in range(1, 5)]
    report = json.loads(json.dumps(trace_images(pairs=pairs)))
    totals = {"total_pairs": 4, "exact_hits": 1, "fuzzy_recovered": 2, "still_missing": 1}
    assert totals.items() <= report.items()
    rows = list(csv.DictReader(StringIO(audit_csv(report))))
    assert [(r["drive_id"], r["date"]) for r in rows] == pairs
    for exported, original in zip(rows, report["records"], strict=True):
        assert all(int(exported[k]) == n for k, n in totals.items())
        assert exported["evidence_reason"] == original["evidence_reason"]
        assert exported["match_stage"] == original["match_stage"]
        assert float(exported["confidence"]) == original["confidence"]
    empty = audit_csv(trace_images(keyword="=1+2"))
    (summary,) = csv.DictReader(StringIO(empty))
    assert summary["total_pairs"] == "0" and summary["keyword"] == "'=1+2"


@pytest.mark.parametrize("days", [-1, 32, True, 1.2])
def test_reject_invalid_window(days):
    with pytest.raises(ValueError):
        trace_images(date_window_days=days)


@pytest.mark.parametrize(
    "question,evidence",
    [
        ("查图 HD-0001", "match_stage=exact"),
        ("补回 HD-0002 的截图", "match_stage=fuzzy"),
        ("HD-0002 影像前后0天", "match_stage=missing"),
        ("trace images for HD-0001", "HD-0001"),
        ("查询 E02 缺陷图像", "_E02_"),
        ("按故障码E02查图", "_E02_"),
        ("按关键词划痕查询图像", "_E02_"),
        ("查图 E-02", "match_stage=fuzzy"),
        ("查图 hd-0001", "match_stage=fuzzy"),
        ("trace image HD-0001_20260401_E01_raed.png", "match_stage=fuzzy"),
        ("查图 siml0105290800d3", "SIM-L01-05290800-D03"),
        ("查图 SIM-L01-05290800-D03", "SIM-L01-05290800-D03"),
    ],
)
def test_offline_agent_routes_only_image_queries(question, evidence):
    result = asyncio.run(investigate("monitor", question, Context(model="")))
    assert result["status"] == "answered" and result["mode"] == "offline"
    (step,) = result["trace"]
    assert step["tool"] == "trace_drive_images" and step["label"] == "图像追溯补回"
    assert "synthetic=true" in step["result"] and evidence in result["answer"]
    if "E02" in question:
        assert "_E01_" not in result["answer"] and "_E03_" not in result["answer"]


@pytest.mark.parametrize("part", ["前后32天", "前后2.5天", "±1天或±2天"])
def test_invalid_or_ambiguous_image_window_clarifies_before_tools(part):
    result = asyncio.run(investigate("monitor", f"查图 HD-0002 {part}", Context()))
    assert result["status"] == "clarify" and not result["attempts"]


def test_trace_api_json_csv_and_validation(tmp_path):
    with TestClient(create_app(tmp_path / "images.sqlite")) as client:
        path = "/api/images/trace"
        result = client.get(path, params={"drive_id": "HD-0002", "format": "json"})
        assert result.status_code == 200 and result.json() == trace_images("HD-0002")
        keyword = client.get(path, params={"keyword": "E02"})
        assert keyword.json() == trace_images(keyword="E02")
        csv_resp = client.get(
            path, params={"format": "csv", "drive_id": "HD-0002", "date_window_days": 0}
        )
        assert csv_resp.headers["content-type"].startswith("text/csv")
        assert csv_resp.text == audit_csv(trace_images("HD-0002", 0))
        for params in (
            {"format": "xml"}, {"date_window_days": -1},
            {"keyword": "x\ny"}, {"drive_id": "a" * 65},
        ):
            assert client.get(path, params=params).status_code == 422
