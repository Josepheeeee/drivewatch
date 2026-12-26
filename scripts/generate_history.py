"""Generate independent synthetic drive completions offline in separate processes."""

import argparse
import csv
import hashlib
import json
import multiprocessing as mp
from datetime import date, datetime, timedelta
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
FIRST = date(2026, 4, 1)
LAST = date(2026, 5, 28)
DAYS = (LAST - FIRST).days + 1
SEED = 20260529
# Final inspection that disposed the unit, and its primary defect when rejected.
CHECKS = (
    ("读写检测", "读取异常", 0.022),
    ("外观检查", "表面划痕", 0.017),
    ("接口测试", "接口异常", 0.019),
    ("定位校准", "定位偏差", 0.013),
    ("振动测试", "振动超限", 0.010),
)
# Controlled disturbances only for certain stations, hours and inspection types.
# Dates are inclusive, session numbers are 1..4 (two hours each).
EVENTS = (
    ("2026-04-16", "2026-04-17", "L01", 3, (2, 3), 0, 0.32),
    ("2026-05-07", "2026-05-07", "L02", 1, (1, 2), 1, 0.43),
    ("2026-05-21", "2026-05-22", "L02", 2, (2, 3, 4), 2, 0.61),
    ("2026-05-26", "2026-05-26", "L01", 4, (3, 4), 0, 0.40),
)
COLUMNS = {
    "work_date": "DATE",
    "window_end": "TIMESTAMP",
    "completed_at": "TIMESTAMP",
    "line": "VARCHAR",
    "device": "VARCHAR",
    "batch": "VARCHAR",
    "drive": "VARCHAR",
    "operation": "VARCHAR",
    "defect": "VARCHAR",
}


def _write_part(path, start, stop, seed):
    with path.open("w", encoding="utf-8", newline="") as stream:
        write = csv.writer(stream, lineterminator="\n").writerow
        write(COLUMNS)
        for offset in range(start, stop):
            day = FIRST + timedelta(days=offset)
            iso = day.isoformat()
            morning = datetime(day.year, day.month, day.day, 8)
            for line, devices in (("L01", 4), ("L02", 3)):
                # A seed per shift ensures that changing process count has no effect.
                rng = Random(f"drivewatch-v1:{seed}:{iso}:{line}")
                pace = rng.uniform(-0.36, 0.28) - (0.40 if day.weekday() >= 5 else 0)
                quality = rng.uniform(0.81, 1.15)
                for station in range(1, devices + 1):
                    device = f"SIM-{line}-EQ{station}"
                    speed = pace + rng.uniform(-0.24, 0.24)
                    for session in range(1, 5):
                        batch = f"B{day:%y%m%d}-{line}-{station}{session}"
                        mix = rng.uniform(0.78, 1.25) * quality
                        risk = {
                            i: chance
                            for d1, d2, target, eq, slots, i, chance in EVENTS
                            if d1 <= iso <= d2 and line == target
                            and station == eq and session in slots
                        }
                        seq = 0
                        for minute in range(12):
                            slot = (session - 1) * 12 + minute
                            start_at = morning + timedelta(minutes=10 * slot)
                            end_at = start_at + timedelta(minutes=10)
                            # Startup, staggered breaks and late shifts affect throughput.
                            load = (8.95 if line == "L01" else 9.20) + speed
                            if slot in (0, 1, 22 + station, 23 + station, 47):
                                load -= 1.9
                            if risk:
                                load -= 0.65
                            count = min(11, max(5, round(rng.gauss(load, 0.87))))
                            drift = 1 + 0.18 * slot / 47 + (0.17 if slot < 2 else 0)
                            for k in range(count):
                                seq += 1
                                # One completion per station time slice, no duplicate times.
                                seconds = int((k + rng.uniform(0.15, 0.90)) * 600 / count)
                                completed = start_at + timedelta(seconds=seconds)
                                check = rng.choices(range(5), (34, 24, 21, 13, 8))[0]
                                operation, fault, base = CHECKS[check]
                                probability = base * drift * mix + risk.get(check, 0)
                                write((
                                    iso, end_at, completed, line, device, batch,
                                    f"H{batch[1:]}-{seq:03}", operation,
                                    fault if rng.random() < probability else "",
                                ))


def _pack(parts, output, workers, worker_count, seed):
    import duckdb

    # Static CSV schema, serial write order and fixed row groups for reproducibility.
    opts = {"threads": "1", "autoinstall_known_extensions": "false",
            "autoload_known_extensions": "false"}
    with duckdb.connect(":memory:", config=opts) as db:
        db.read_csv([str(part) for part in parts], header=True, columns=COLUMNS,
                    parallel=False).create_view("raw")
        db.sql("SELECT * FROM raw ORDER BY work_date, line, window_end, device, drive").write_parquet(
            str(output), compression="zstd", row_group_size=8192
        )
        db.read_parquet(str(output)).create_view("units")
        result = db.execute("""
            SELECT count(*) AS unit_count, count(DISTINCT drive) AS distinct_drives,
                   count(DISTINCT work_date) AS day_count,
                   min(work_date)::VARCHAR AS start_date, max(work_date)::VARCHAR AS end_date,
                   count(DISTINCT (line, window_end)) AS window_count,
                   count(DISTINCT device) AS device_count,
                   count(DISTINCT batch) AS batch_count, count(defect) AS defect_count,
                   count(DISTINCT operation) AS operation_count,
                   count(*) FILTER (WHERE completed_at >= window_end OR
                       completed_at < window_end - INTERVAL '10 minutes'
                       OR work_date <> window_end::DATE
                       OR window_end::TIME NOT BETWEEN TIME '08:10' AND TIME '16:00'
                       OR minute(window_end) % 10 <> 0 OR second(window_end) <> 0
                       OR line NOT IN ('L01','L02')) AS invalid_windows
            FROM units
        """)
        info = dict(zip([col[0] for col in result.description], result.fetchone()))
        if (info["unit_count"] < 150000 or info["unit_count"] != info["distinct_drives"]
                or info["day_count"] != DAYS or info["window_count"] != DAYS * 2 * 48
                or info["batch_count"] != DAYS * 7 * 4 or info["device_count"] != 7
                or info["invalid_windows"] or info["start_date"] != FIRST.isoformat()
                or info["end_date"] != LAST.isoformat()):
            raise ValueError(f"历史文件校验失败 {info}")
        info["line_counts"] = dict(db.sql(
            "SELECT line, count(*) FROM units GROUP BY line ORDER BY line"
        ).fetchall())
        info["defect_counts"] = dict(db.sql("""
            SELECT defect, count(*) FROM units WHERE defect IS NOT NULL
            GROUP BY defect ORDER BY count(*) DESC, defect
        """).fetchall())
        info["duckdb_version"] = duckdb.__version__
    return dict(
        synthetic=True, version=1, workers=workers, worker_count=worker_count,
        seed=seed, **info, defect_rate=round(100 * info["defect_count"] / info["unit_count"], 2),
        shift="08:00-16:00", window_minutes=10, compression="zstd",
        sha256=hashlib.sha256(output.read_bytes()).hexdigest(),
        file_size=output.stat().st_size,
    )


def generate(folder, workers=4, seed=SEED):
    if type(workers) is not int or not 1 <= workers <= 8:
        raise ValueError("进程数须为 1 至 8 的整数")
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    ctx = mp.get_context("spawn")
    with TemporaryDirectory(dir=folder) as tmp:
        root = Path(tmp)
        parts = [root / f"part-{i}.csv" for i in range(workers)]
        children = []
        try:
            for i, part in enumerate(parts):
                task = ctx.Process(target=_write_part, args=(
                    part, DAYS * i // workers, DAYS * (i + 1) // workers, seed
                ))
                task.start()
                children.append(task)
            for task in children:
                task.join()
                if task.exitcode != 0:
                    raise RuntimeError(f"合成子进程异常退出，退出码 {task.exitcode}")
        finally:
            for task in children:
                if task.is_alive():
                    task.terminate()
                    task.join()
        distinct = len({task.pid for task in children})
        if distinct != workers:
            raise RuntimeError("实际子进程数不符")
        output = root / "units.parquet"
        meta = _pack(parts, output, workers, distinct, seed)
        manifest = root / "manifest.json"
        manifest.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        output.replace(folder / output.name)
        manifest.replace(folder / manifest.name)
        return meta


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="离线生成两条产线白班的历史完检记录")
    parser.add_argument("--out", type=Path, default=ROOT / "data/history")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--seed", type=int, default=SEED)
    args = parser.parse_args()
    print(json.dumps(generate(args.out, args.workers, args.seed), ensure_ascii=False, indent=2))
