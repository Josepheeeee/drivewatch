"""Synthetic process monitor contract and replay tests."""

import json

import pytest

from processlab.monitor import monitor_report, window_records


def test_dashboard_replays_without_clock_or_mutation():
    report = monitor_report()
    assert report["as_of"] == "2026-05-29 08:00"
    assert report["line"] == "ALL"
    assert [m["id"] for m in report["metrics"]] == [
        "progress",
        "process",
        "quality",
        "resource",
        "cost",
    ]
    assert len(report["alerts"]) == 3
    for metric in report["metrics"]:
        history = metric["history"]
        assert len(history) == 12
        assert history[0]["time"] == "06:10"
        assert history[-1] == {
            "time": "08:00",
            "value": metric["value"],
            "warn": metric["status"] == "warn",
        }
        assert all(isinstance(h["warn"], bool) for h in history)
    assert report["counts"] == {"completed": 64, "defects": 7, "plan": 64}
    assert json.loads(json.dumps(report)) == monitor_report()
    report["alerts"].clear()
    assert len(monitor_report()["alerts"]) == 3
    assert monitor_report(48)["as_of"] == "2026-05-29 16:00"


def test_alarm_lifecycle_and_local_drilldown():
    def active(t):
        return {a["metric"]: (a["id"], a["time"]) for a in monitor_report(t)["alerts"]}

    assert active(0) == active(1)
    assert set(active(2)) == {"quality", "resource"}
    assert set(active(3)) == {"resource"}
    assert not active(4)
    assert active(39)["quality"] != active(0)["quality"]
    for line in ("L01", "L02"):
        assert monitor_report(0, line)["alerts"] == [
            a for a in monitor_report()["alerts"] if a["line"] == line
        ]
    assert (
        monitor_report(0, "L01")["metrics"][2]["history"][1:]
        == (monitor_report(1, "L01")["metrics"][2]["history"][:-1])
    )


@pytest.mark.parametrize("tick", [0, 5, 11, 19, 23, 36, 48])
@pytest.mark.parametrize("line", ["ALL", "L01", "L02"])
def test_source_rows_reconcile(tick, line):
    report = monitor_report(tick, line)
    lines = ("L01", "L02") if line == "ALL" else (line,)
    data = [window_records(tick, selected) for selected in lines]
    units = [u for w in data for u in w["units"]]
    devices = [d for w in data for d in w["devices"]]
    sample = [sum(u["sample_cents"].values()) for u in units if u["sample_cents"]]
    expected = [
        100 * len(units) / sum(w["plan"] for w in data),
        sum(o["wait_minutes"] > 30 for w in data for o in w["open_orders"]),
        100 * sum(bool(u["fault"]) for u in units) / len(units),
        100 * sum(d["busy_seconds"] for d in devices) / (600 * len(devices)),
        sum(sample) / (100 * len(sample)),
    ]
    for m, value in zip(report["metrics"], expected, strict=True):
        assert m["value"] == round(value, 2)
        alarm = (
            value > m["target"] if m["direction"] == "above" else value < m["target"]
        )
        assert m["status"] == ("warn" if alarm else "normal")
    for alert in report["alerts"]:
        current = window_records(tick, alert["line"])
        assert current["id"] in alert["evidence"][0]
        if alert["metric"] == "quality":
            assert {u["id"] for u in current["units"] if u["fault"]} == {
                s.split()[0] for s in alert["evidence"][1:]
            }


@pytest.mark.parametrize(
    ("tick", "line"),
    [(-1, "ALL"), (49, "L01"), (0, "L03"), (0.1, "ALL"), (True, "ALL")],
)
def test_invalid_window_or_line(tick, line):
    with pytest.raises(ValueError):
        monitor_report(tick, line)
