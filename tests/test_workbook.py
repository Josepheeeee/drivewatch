"""Check the actual OOXML package using only standard-library readers."""

import io
import json
import sqlite3
from contextlib import closing
from datetime import date
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest

from processlab.audit import audit_report
from processlab.report import dataset_id, make_report, tables
from processlab.workbook import render_xlsx


@pytest.fixture
def snapshot(monkeypatch):
    for key in (
        "DRIVEWATCH_MONITOR_DIR",
        "DRIVEWATCH_LEDGER_DIR",
        "DRIVEWATCH_REFERRALS",
    ):
        monkeypatch.delenv(key, raising=False)
    with closing(sqlite3.connect(":memory:")) as db:
        tables(db)
        rid = make_report(db, 0, audit_report(), dataset_id())["id"]
        payload = db.execute(
            "SELECT payload FROM statements WHERE id=?", (rid,)
        ).fetchone()[0]
    return rid, json.loads(payload)


def _unpack(raw):
    with ZipFile(io.BytesIO(raw)) as book:
        assert book.testzip() is None
        return {
            part: ET.fromstring(book.read(part))
            for part in book.namelist()
            if part.endswith((".xml", ".rels"))
        }


def _strings(files):
    return ["".join(s.itertext()) for s in files["xl/sharedStrings.xml"]]


def _sheets(files):
    names = [
        node.get("name") for node in files["xl/workbook.xml"].findall(".//{*}sheet")
    ]
    return {
        name: files[f"xl/worksheets/sheet{i}.xml"] for i, name in enumerate(names, 1)
    }


def _cell(sheet, ref):
    node = sheet.find(f".//{{*}}c[@r='{ref}']")
    assert node is not None, ref
    return node


def _value(sheet, ref):
    c = _cell(sheet, ref)
    assert c.get("t") in (None, "n")
    return float(c.findtext("{*}v"))


def test_budget_uses_archived_amounts_and_traceable_numeric_cells(
    snapshot, monkeypatch
):
    rid, report = snapshot
    assert "records" not in report["audit"]
    # The XLSX must remain available even if the live input folders later disappear.
    monkeypatch.setenv("DRIVEWATCH_LEDGER_DIR", "/absent")
    monkeypatch.setenv("DRIVEWATCH_MONITOR_DIR", "/absent")
    raw = render_xlsx(rid, report)
    assert raw == render_xlsx(rid, report)
    files = _unpack(raw)
    sheets = _sheets(files)
    assert list(sheets) == [
        "季度预算",
        "生产趋势",
        "逐日入账",
        "转检关联",
        "人工复核",
        "工艺证据",
    ]
    strings = _strings(files)
    assert all(
        any(value in cell for cell in strings)
        for value in [
            rid,
            report["dataset_id"],
            report["ledger_fingerprint"],
            "合成样本",
            "JC-0639",
            "GL-0640",
            "IMP-071",
            "MAT-028",
            "HD-0640",
            report["reviews"][0]["id"],
        ]
    )
    for sheet in sheets.values():
        pane = sheet.find(".//{*}pane")
        assert pane.get("state") == "frozen" and int(pane.get("ySplit")) >= 6
        assert sheet.find("{*}cols") is not None
        assert not sheet.findall(".//{*}c[@t='e']")
    summary = sheets["季度预算"]
    for ref, expected in {
        "B7": 100000,
        "C7": 25600,
        "D7": 61000,
        "E7": 86600,
        "F7": 13400,
        "F11": 99400,
        "G11": 600,
        "F12": 101000,
        "G12": -1000,
        "I12": 297,
        "F32": 1600,
        "G32": 41.87,
    }.items():
        assert _value(summary, ref) == expected
    assert _cell(summary, "G12").findtext("{*}f") == "ROUND($B$7-F12,2)"
    styles = files["xl/styles.xml"]
    style_idx = int(_cell(summary, "G12").get("s"))
    format_id = styles.find("{*}cellXfs")[style_idx].get("numFmtId")
    fmt = styles.find(f".//{{*}}numFmt[@numFmtId='{format_id}']").get("formatCode")
    assert "¥" in fmt and "#,##0.00" in fmt
    assert _value(sheets["生产趋势"], "B18") == pytest.approx(8 / 24)
    assert _value(sheets["生产趋势"], "C18") == pytest.approx(0.1667)
    assert (
        _value(sheets["逐日入账"], "B7") == (date(2026, 4, 1) - date(1899, 12, 30)).days
    )
    assert _value(sheets["逐日入账"], "G65") == 86600


def test_chart_values_reference_the_entire_period_and_avoid_overlaps(snapshot):
    files = _unpack(render_xlsx(*snapshot))
    charts = [node for key, node in files.items() if key.startswith("xl/charts/chart")]
    assert len(charts) == 6
    ranges = set()
    for chart in charts:
        series = chart.findall(".//{*}lineChart/{*}ser")
        assert series
        for item in series:
            cells = item.findtext("{*}val/{*}numRef/{*}f")
            ranges.add(cells)
            end = 65 if cells.startswith("逐日入账!") else 18
            assert (
                item.findtext("{*}cat/{*}numRef/{*}f")
                == cells.split("!")[0] + f"!$B$7:$B${end}"
            )
            assert cells.endswith(f"${end}")
            cache = item.find("{*}val/{*}numRef/{*}numCache")
            assert len(cache.findall("{*}pt")) == end - 6
    assert {
        "逐日入账!$G$7:$G$65",
        "生产趋势!$C$7:$C$18",
        "生产趋势!$D$7:$D$18",
    } <= ranges
    for key, root in files.items():
        if not key.startswith("xl/drawings/drawing"):
            continue
        occupied = []
        for anchor in root:
            box = [
                int(anchor.findtext(f"{{*}}{edge}/{{*}}{axis}"))
                for edge in ("from", "to")
                for axis in ("col", "row")
            ]
            x1, y1, x2, y2 = box
            for left, top, right, bottom in occupied:
                assert x2 < left or y2 < top or x1 > right or y1 > bottom
            occupied.append(box)


@pytest.mark.parametrize(
    "note",
    [
        '=HYPERLINK("https://invalid","查看")',
        "+1+2",
        "-1+3",
        "@SUM(1,2)",
        "  =2+2",
        "{=1+2}",
        "https://example.invalid/note",
    ],
)
def test_review_notes_remain_exact_literal_text(snapshot, note):
    rid, report = snapshot
    report["reviews"][0].update(note=note, state="follow_up", version=1)
    files = _unpack(render_xlsx(rid, report))
    review_sheet = _sheets(files)["人工复核"]
    note_cell = _cell(review_sheet, "I7")
    assert note_cell.get("t") == "s"
    assert _strings(files)[int(note_cell.findtext("{*}v"))] == note
    assert not review_sheet.findall(".//{*}f")
    assert not any(
        link.get("TargetMode") == "External"
        for key, rels in files.items()
        if key.endswith(".rels")
        for link in rels
    )


def test_empty_review_lists_and_missing_values_are_not_fabricated(snapshot):
    rid, report = snapshot
    report["reviews"] = []
    report["links"][0].update(amount=None, status="待入账", ref="待入账")
    report["audit"]["price_ceiling"] = None
    files = _unpack(render_xlsx(rid, report))
    sheets = _sheets(files)
    assert _cell(sheets["转检关联"], "H7").find("{*}v") is None
    assert _cell(sheets["季度预算"], "G32").find("{*}v") is None
    assert "此快照无相关记录" in _strings(files)
