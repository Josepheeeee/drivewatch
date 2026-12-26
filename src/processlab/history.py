"""Read-only synthetic shift history, isolated from live replay and financial data."""

import hashlib
import json
import re
from collections import OrderedDict
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path
from threading import Lock

import duckdb

_FOLDER = Path(__file__).resolve().parents[2] / "data/history"
_FIRST = date(2026, 4, 1)
_LAST = date(2026, 5, 28)
_DAYS = (_LAST - _FIRST).days + 1
_STATS = """
    count(*) AS completed, count(defect) AS defects,
    round(100.0 * count(defect) / count(*), 2) AS defect_rate
"""


# Serialized payloads prevent mutation by callers. Limit bytes as well as key count.
_CACHE = OrderedDict()
_CACHE_BYTES = 1024 * 1024
_CACHE_ENTRIES = 24
_CACHE_LOCK = Lock()
# A bounded number of load locks prevents duplicate cold SQL work without growing
# a lock registry for every batch ID. The global LRU lock never covers disk or SQL.
_LOAD_LOCKS = tuple(Lock() for _ in range(8))


def _verified(folder):
    file = folder / "units.parquet"
    try:
        manifest = folder / "manifest.json"
        if not file.is_file() or not manifest.is_file() or file.is_symlink() or manifest.is_symlink():
            raise ValueError
        meta = json.loads(manifest.read_text(encoding="utf-8"))
        if not isinstance(meta, dict):
            raise ValueError
        keys = ("workers", "worker_count", "unit_count", "device_count", "batch_count",
                "defect_count", "file_size", "operation_count", "seed", "day_count")
        if any(type(meta.get(k)) is not int for k in keys):
            raise ValueError
        if (meta.get("version") != 1 or meta.get("synthetic") is not True
                or meta["day_count"] != _DAYS or meta["start_date"] != _FIRST.isoformat()
                or meta["end_date"] != _LAST.isoformat() or meta["workers"] != meta["worker_count"]
                or not 1 <= meta["workers"] <= 8 or meta["unit_count"] < 150000
                or meta["unit_count"] != meta["distinct_drives"] or meta["device_count"] != 7
                or meta["window_count"] != 2 * 48 * _DAYS or meta["invalid_windows"] != 0
                or meta["batch_count"] != 7 * 4 * _DAYS or meta["operation_count"] != 5
                or not 0 <= meta["defect_count"] <= meta["unit_count"]
                or meta["defect_rate"] != round(100 * meta["defect_count"] / meta["unit_count"], 2)
                or sum(meta["line_counts"].values()) != meta["unit_count"]
                or sum(meta["defect_counts"].values()) != meta["defect_count"]):
            raise ValueError
        with file.open("rb") as stream:
            if (file.stat().st_size != meta["file_size"] or
                    hashlib.file_digest(stream, "sha256").hexdigest() != meta["sha256"]):
                raise ValueError
    except (KeyError, ValueError, TypeError, AttributeError, OSError, OverflowError) as exc:
        raise ValueError("工艺历史文件或清单校验失败，请核对 manifest.json 与 units.parquet") from exc
    return meta


@contextmanager
def _snapshot(folder, meta):
    path = str(folder / "units.parquet")
    config = {"threads": "1", "temp_directory": "", "autoinstall_known_extensions": "false",
              "autoload_known_extensions": "false"}
    try:
        with duckdb.connect(":memory:", config=config) as db:
            db.execute("SET allowed_paths = ?", [[path]])
            db.execute("SET enable_external_access = false")
            db.read_parquet(path).create_view("history")
            lines = dict(db.execute(
                "SELECT line, count(*) FROM history GROUP BY line"
            ).fetchall())
            faults = dict(db.execute(
                "SELECT defect, count(*) FROM history WHERE defect IS NOT NULL GROUP BY defect"
            ).fetchall())
            if lines != meta["line_counts"] or faults != meta["defect_counts"]:
                raise ValueError("工艺历史完检或缺陷数量与清单不一致")
            yield db, meta
    except duckdb.Error as exc:
        raise ValueError("工艺历史 Parquet 读取失败，请检查文件格式和字段") from exc


def _cached(key, loader):
    folder = _FOLDER
    with _LOAD_LOCKS[hash(key) % len(_LOAD_LOCKS)]:
        # Rehash even on cache hits, including same-size replacements with old mtimes.
        meta = _verified(folder)
        signature = hashlib.sha256(json.dumps(meta, sort_keys=True).encode()).digest()
        cache_key = (folder, signature, key)
        with _CACHE_LOCK:
            raw = _CACHE.get(cache_key)
            if raw is not None:
                _CACHE.move_to_end(cache_key)
        if raw is None:
            with _snapshot(folder, meta) as (db, manifest):
                value = loader(db, manifest)
                raw = json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
            hit = False
        else:
            value = json.loads(raw)
            hit = True
        if _verified(folder) != meta:
            raise ValueError("工艺历史查询期间文件已变更，请重新查询")
        if not hit and len(raw) <= _CACHE_BYTES:
            with _CACHE_LOCK:
                _CACHE[cache_key] = raw
                while len(_CACHE) > _CACHE_ENTRIES or sum(map(len, _CACHE.values())) > _CACHE_BYTES:
                    _CACHE.popitem(last=False)
        return value


def _rows(db, statement, params=()):
    result = db.execute(statement, params)
    fields = [c[0] for c in result.description]
    return [dict(zip(fields, row, strict=True)) for row in result.fetchall()]


def history_overview(days=14, line="ALL"):
    """Latest N calendar days ending May 28 inclusive. Rates are percentages."""
    if type(days) is not int or not 1 <= days <= _DAYS:
        raise ValueError(f"历史天数须为 1 至 {_DAYS} 的整数")
    if line not in ("ALL", "L01", "L02"):
        raise ValueError("历史产线须为 ALL、L01 或 L02")
    start = _LAST - timedelta(days=days - 1)

    def load(db, manifest):
        db.execute("""
            CREATE TEMP TABLE selected AS
            SELECT work_date, line, device, batch, defect, operation
            FROM history WHERE work_date BETWEEN ? AND ? AND (? = 'ALL' OR line = ?)
        """, [start, _LAST, line, line])
        daily = _rows(db, f"""
            SELECT work_date::VARCHAR AS date, {_STATS}
            FROM selected GROUP BY work_date ORDER BY work_date
        """)
        if len(daily) != days:
            raise ValueError("工艺历史缺少所选产线的完整日期")
        return {
            "manifest": manifest, "days": days, "line": line,
            "start_date": start.isoformat(), "end_date": _LAST.isoformat(),
            "summary": _rows(db, f"SELECT {_STATS} FROM selected")[0],
            "daily": daily,
            "pareto": _rows(db, """
                SELECT defect AS code, count(*) AS count FROM selected
                WHERE defect IS NOT NULL GROUP BY defect ORDER BY count DESC, defect
            """),
            "lines": _rows(db, f"""
                SELECT line, {_STATS} FROM selected GROUP BY line ORDER BY line
            """),
            "devices": _rows(db, f"""
                SELECT line, device, {_STATS} FROM selected
                GROUP BY line, device ORDER BY line, device
            """),
            "operations": _rows(db, f"""
                SELECT operation, {_STATS} FROM selected
                GROUP BY operation ORDER BY defects DESC, operation
            """),
            "top_batches": _rows(db, f"""
                SELECT batch, work_date::VARCHAR AS date, line, device, {_STATS}
                FROM selected GROUP BY batch, work_date, line, device
                ORDER BY count(defect)::DOUBLE / count(*) DESC, defects DESC, batch LIMIT 10
            """),
        }

    return _cached(("overview", days, line), load)


def history_batch(batch: str):
    """One device's two-hour batch, with every completion ordered by actual time."""
    if not isinstance(batch, str) or not re.fullmatch(r"B[0-9]{6}-L0[12]-[1-4][1-4]", batch):
        raise ValueError("工艺历史批次编号无效")

    def load(db, _):
        result = _rows(db, f"""
            SELECT batch, work_date::VARCHAR AS date, line, device, {_STATS}
            FROM history WHERE batch = ? GROUP BY batch, work_date, line, device
        """, [batch])
        if not result:
            raise ValueError("未找到所选工艺历史批次")
        if len(result) != 1:
            raise ValueError("工艺历史批次对应多个生产日期或设备")
        units = _rows(db, """
            SELECT drive, completed_at::VARCHAR AS time, window_end::VARCHAR AS window_end,
                   operation, defect
            FROM history WHERE batch = ? ORDER BY completed_at, drive
        """, [batch])
        return {**result[0], "units": units}

    return _cached(("batch", batch), load)
