"""Replay synthetic or local CSV ten-minute windows, with no access to budget ledgers."""

from datetime import datetime, timedelta
import os
from random import Random

from processlab.monitor_input import MonitorInputError, load_monitor_csv

_ORIGIN = datetime(2026, 5, 29, 8)
_LINES = ("L01", "L02")
# id, label, unit, alarm boundary, bad direction, severity, suggested follow-up
_RULES = (
    (
        "progress",
        "完成率",
        "%",
        90,
        "below",
        "medium",
        "核对排产与待检工单，确认是否需要调整工位。",
    ),
    (
        "process",
        "超时工单数",
        "单",
        2,
        "above",
        "high",
        "按工单编号核对工序停留时间，优先处理最早超时的工单。",
    ),
    (
        "quality",
        "不良盘率",
        "%",
        5,
        "above",
        "high",
        "按盘号复核缺陷代码与测试记录，再决定是否复检同批次。",
    ),
    (
        "resource",
        "设备利用率",
        "%",
        75,
        "below",
        "medium",
        "核对设备运行记录，区分计划停机和异常停机。",
    ),
    (
        "cost",
        "拆检单盘均价",
        "元",
        120,
        "above",
        "medium",
        "复核抽检样本的人工、材料及设备费，再与正式账单对照。",
    ),
)


def _time(tick):
    return _ORIGIN + timedelta(minutes=10 * tick)


def _stamp(tick):
    return _time(tick).strftime("%Y-%m-%d %H:%M")


def _input_windows():
    folder = os.getenv("DRIVEWATCH_MONITOR_DIR")
    return load_monitor_csv(folder) if folder is not None else None


def window_records(tick: int, line: str) -> dict:
    """Return source rows. Negative ticks provide pre-08:00 history."""
    return _records(tick, line, _input_windows())


def _records(tick, line, windows):
    if line not in _LINES or type(tick) is not int or not -11 <= tick <= 48:
        raise ValueError("需要 L01 或 L02 及 -11 到 48 的整数窗口编号")
    if windows is not None:
        if (tick, line) not in windows:
            raise MonitorInputError(
                f"缺少 {line} 第 {tick} 窗口，无法复核历史或告警状态"
            )
        return windows[tick, line]
    first = line == "L01"
    rng = Random(f"processlab:{line}:{tick}")
    key = f"SIM-{line}-{_time(tick):%m%d%H%M}"
    plan = 36 if first else 28
    delayed = 5 <= tick <= 9 if first else 29 <= tick <= 33
    completed = plan - (rng.randint(9, 12) if delayed else rng.randint(0, 2))
    defects = rng.randint(0, 1)
    if first and -2 <= tick <= 2:
        defects = (3, 4, 6, 5, 3)[tick + 2]
    elif not first and 18 <= tick <= 21:
        defects = (2, 4, 5, 3)[tick - 18]
    elif first and 39 <= tick <= 41:
        defects = 4
    failed = set(rng.sample(range(completed), defects))
    # Systematic sample, one in six completed drives. Fees are integer cents.
    expensive = (11 <= tick <= 15) if first else (32 <= tick <= 36)
    units = []
    for i in range(completed):
        row = {"id": f"{key}-D{i + 1:02}", "fault": None, "sample_cents": None}
        if i in failed:
            row["fault"] = rng.choice(("E01 读取异常", "E02 表面划痕", "E03 接口异常"))
        if i % 6 == 0:
            row["sample_cents"] = {
                "labor": rng.randint(5200, 6400),
                "material": rng.randint(2000, 3000) + (3500 if expensive else 0),
                "equipment": rng.randint(1400, 2000),
            }
        units.append(row)

    # Open orders are a snapshot at window end, independent of the completed cohort.
    backlog = (7 <= tick <= 10) if first else (-1 <= tick <= 1 or 44 <= tick <= 48)
    orders = []
    for i in range(5):
        overdue = i < (rng.randint(3, 4) if backlog else 1)
        wait = rng.randint(31, 49) if overdue else rng.randint(5, 30)
        orders.append({"id": f"{key}-WO{i + 1}", "wait_minutes": wait})

    idle = (23 <= tick <= 25) if first else (-3 <= tick <= 3)
    devices = [
        {
            "id": f"SIM-{line}-EQ{i + 1}",
            "busy_seconds": rng.randint(295, 365) if idle else rng.randint(480, 585),
        }
        for i in range(4 if first else 3)
    ]
    return {
        "id": key,
        "as_of": _stamp(tick),
        "line": line,
        "plan": plan,
        "units": units,
        "open_orders": orders,
        "devices": devices,
    }


def _stats(windows):
    """Aggregate counts and durations before division, including for ALL."""
    units = [u for w in windows for u in w["units"]]
    failed = [u for u in units if u["fault"]]
    orders = [o for w in windows for o in w["open_orders"] if o["wait_minutes"] > 30]
    devices = [d for w in windows for d in w["devices"]]
    samples = [u for u in units if u["sample_cents"] is not None]
    plan = sum(w["plan"] for w in windows)
    busy = sum(d["busy_seconds"] for d in devices)
    available = len(devices) * 600
    cost = sum(sum(s["sample_cents"].values()) for s in samples)
    return {
        "progress": (
            100 * len(units) / plan,
            f"本窗口完成 {len(units)} 块，计划 {plan} 块",
            [f"{w['id']} 完成 {len(w['units'])} / {w['plan']} 块" for w in windows],
        ),
        "process": (
            len(orders),
            f"窗口末有 {len(orders)} 单在当前工序停留超过 30 分钟",
            [f"{o['id']} 已停留 {o['wait_minutes']} 分钟" for o in orders],
        ),
        "quality": (
            100 * len(failed) / len(units),
            f"本窗口不良 {len(failed)} 块，完检 {len(units)} 块",
            [f"{u['id']} {u['fault']}" for u in failed],
        ),
        "resource": (
            100 * busy / available,
            f"运行 {busy} 秒，可用 {available} 设备秒",
            [f"{d['id']} 运行 {d['busy_seconds']} / 600 秒" for d in devices],
        ),
        "cost": (
            cost / (len(samples) * 100),
            f"本窗口抽检 {len(samples)} 块，共 {cost / 100:.2f} 元，仅供估算，不计入部门账",
            [
                f"{s['id']} 抽检费用 {sum(s['sample_cents'].values()) / 100:.2f} 元"
                for s in samples
            ],
        ),
    }


def monitor_report(tick: int = 0, line: str = "ALL") -> dict:
    """Produce the current dashboard and active incidents for selected lines."""
    if type(tick) is not int or not 0 <= tick <= 48 or line not in ("ALL", *_LINES):
        raise ValueError("需要 0 到 48 的整数窗口编号及 ALL、L01 或 L02")
    lines = _LINES if line == "ALL" else (line,)
    snapshot = _input_windows()
    history = {r[0]: [] for r in _RULES}
    active = {}
    metrics = []
    # Replaying from a fixed baseline preserves incident IDs after a chart scroll.
    for t in range(-11, tick + 1):
        windows = [_records(t, selected, snapshot) for selected in lines]
        for w in windows:
            stats = _stats([w])
            for mid, name, unit, target, direction, severity, action in _RULES:
                value, detail, evidence = stats[mid]
                key = (w["line"], mid)
                bad = value > target if direction == "above" else value < target
                if not bad:
                    active.pop(key, None)
                    continue
                if key not in active:
                    active[key] = {
                        "id": f"{w['id']}-{mid}",
                        "metric": mid,
                        "line": w["line"],
                        "time": w["as_of"],
                        "severity": severity,
                        "action": action,
                        "title": f"{w['line']} {name}偏{'高' if direction == 'above' else '低'}",
                    }
                comparison = "高于" if direction == "above" else "低于"
                active[key].update(
                    reason=f"{detail}，当前 {round(value, 2)}{unit}，{comparison}阈值 {target}{unit}",
                    evidence=[f"{w['id']} {w['as_of']} {detail}", *evidence],
                )
        if t < tick - 11:
            continue
        aggregate = _stats(windows)
        for mid, name, unit, target, direction, _, _ in _RULES:
            value, detail, _ = aggregate[mid]
            history[mid].append(
                {
                    "time": windows[0]["as_of"][-5:],
                    "value": round(value, 2),
                    "warn": value > target if direction == "above" else value < target,
                }
            )
            if t == tick:
                bad = value > target if direction == "above" else value < target
                metrics.append(
                    {
                        "id": mid,
                        "name": name,
                        "value": round(value, 2),
                        "unit": unit,
                        "target": target,
                        "direction": direction,
                        "status": "warn" if bad else "normal",
                        "history": history[mid],
                        "detail": detail,
                    }
                )
    alerts = sorted(active.values(), key=lambda a: (a["severity"] != "high", a["id"]))
    counts = {
        "plan": sum(w["plan"] for w in windows),
        "completed": sum(len(w["units"]) for w in windows),
        "defects": sum(bool(u["fault"]) for w in windows for u in w["units"]),
    }
    return {
        "counts": counts,
        "as_of": windows[0]["as_of"],
        "line": line,
        "metrics": metrics,
        "alerts": alerts,
    }
