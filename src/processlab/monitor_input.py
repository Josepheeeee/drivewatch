"""Strict local CSV ingestion for the four monitoring snapshot tables."""

import csv
from datetime import datetime, timedelta
from pathlib import Path
import re

_BASE = ("window_id", "tick", "line", "as_of")
_FEES = ("labor_cents", "material_cents", "equipment_cents")
_SCHEMA = {
    "plans": (*_BASE, "plan"),
    "units": (*_BASE, "id", "fault", *_FEES),
    "orders": (*_BASE, "id", "wait_minutes"),
    "devices": (*_BASE, "id", "busy_seconds"),
}


class MonitorInputError(ValueError):
    """Incomplete or conflicting snapshots must not look like a healthy line."""


def _rows(path: Path, expected: tuple):
    try:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream, strict=True)
            header = reader.fieldnames or []
            if len(header) != len(expected) or set(header) != set(expected):
                raise MonitorInputError(f"{path.name} 表头应包含 {','.join(expected)}，且列名唯一")
            for row in reader:
                source = f"{path.name} 第 {reader.line_num} 行"
                if None in row or any(value is None for value in row.values()):
                    raise MonitorInputError(f"{source} 列数错误")
                yield source, {key: value.strip() for key, value in row.items()}
    except (OSError, UnicodeError, csv.Error) as exc:
        raise MonitorInputError(f"{path.name} 读取失败，请检查文件及 UTF-8 编码") from exc


def _integer(value: str, source: str, name: str, minimum=0, maximum=10**12):
    if not re.fullmatch(r"-?[0-9]{1,13}", value) or not minimum <= int(value) <= maximum:
        raise MonitorInputError(f"{source} {name} 应为 {minimum} 至 {maximum} 的整数")
    return int(value)


def _key(value, source):
    if not re.fullmatch(r"[\w][\w.:-]{0,95}", value):
        raise MonitorInputError(f"{source} 编号缺失或格式无效")
    return value


def _details(table, row, source):
    if table == "orders":
        return {"wait_minutes": _integer(row["wait_minutes"], source, "wait_minutes")}
    if table == "devices":
        return {"busy_seconds": _integer(row["busy_seconds"], source, "busy_seconds", 0, 600)}
    fault = row["fault"]
    if len(fault) > 160 or not fault.isprintable() and fault:
        raise MonitorInputError(f"{source} 故障描述过长或含控制字符")
    # An explicit zero is a valid sample. Three blank cells mean not sampled.
    fees = {
        key.removesuffix("_cents"): _integer(row[key], source, key)
        for key in _FEES if row[key]
    }
    if len(fees) not in (0, 3):
        raise MonitorInputError(f"{source} 抽检人工、材料、设备费必须同时填写或同时留空")
    return {"fault": fault or None, "sample_cents": fees or None}


def _files(folder):
    metadata = []
    for table in _SCHEMA:
        path = folder / (table + ".csv")
        try:
            if not path.is_file():
                raise MonitorInputError(f"{path.name} 缺失或不是普通文件")
            stat = path.stat()
            metadata.append((stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns))
        except OSError as exc:
            raise MonitorInputError(f"{path.name} 无法读取") from exc
    return metadata


def load_monitor_csv(folder: str | Path) -> dict[tuple[int, str], dict]:
    """Read a coherent snapshot. No cross-request mutable data or implicit fallback."""
    if not str(folder).strip():
        raise MonitorInputError("未指定监控数据目录")
    folder = Path(folder)
    before = _files(folder)
    windows, ids = {}, set()
    day = None
    for table, header in _SCHEMA.items():
        seen = {}
        for source, row in _rows(folder / (table + ".csv"), header):
            tick = _integer(row["tick"], source, "tick", -11, 48)
            line = row["line"]
            if line not in ("L01", "L02"):
                raise MonitorInputError(f"{source} 产线须为 L01 或 L02")
            window_id = _key(row["window_id"], source)
            key = (tick, line)
            if table == "plans":
                if day is None:
                    try:
                        day = datetime.strptime(row["as_of"][:10], "%Y-%m-%d").replace(hour=8)
                    except ValueError as exc:
                        raise MonitorInputError(f"{source} 日期无效") from exc
                expected = (day + timedelta(minutes=10 * tick)).strftime("%Y-%m-%d %H:%M")
                if row["as_of"] != expected:
                    raise MonitorInputError(f"{source} as_of 与当日 08:00 的 tick 偏移不一致")
                plan = _integer(row["plan"], source, "plan", minimum=1)
                if key in windows:
                    if windows[key]["id"] != window_id or windows[key]["plan"] != plan:
                        raise MonitorInputError(f"{source} 同产线同窗口的计划冲突")
                    continue
                if window_id in ids:
                    raise MonitorInputError(f"{source} window_id 跨产线或跨窗口重复")
                windows[key] = {
                    "id": window_id, "line": line, "as_of": expected, "plan": plan,
                    "units": [], "devices": [], "open_orders": [],
                }
                ids.add(window_id)
                continue
            window = windows.get(key)
            if not window or window["id"] != window_id or row["as_of"] != window["as_of"]:
                raise MonitorInputError(f"{source} 窗口、产线或时间与计划不匹配")
            entity = _key(row["id"], source)
            unique = (tick, line, entity)
            detail = {"id": entity, **_details(table, row, source)}
            if unique in seen:
                if seen[unique] != detail:
                    raise MonitorInputError(f"{source} 同产线同窗口编号重复且内容冲突")
                continue
            seen[unique] = detail
            window["open_orders" if table == "orders" else table].append(detail)
        if not windows:
            raise MonitorInputError("plans.csv 没有数据")
    if before != _files(folder):
        raise MonitorInputError("读取期间监控表已变更，请检查数据批次后重试")
    for (tick, line), window in windows.items():
        scope = f"{line} 第 {tick} 窗口"
        if not window["units"]:
            raise MonitorInputError(f"{scope} 无完检盘，不能计算不良率")
        if not window["devices"]:
            raise MonitorInputError(f"{scope} 无设备记录，不能计算利用率")
        if not any(unit["sample_cents"] is not None for unit in window["units"]):
            raise MonitorInputError(f"{scope} 无费用样本，不能估算抽检成本")
    return windows
