"""Verify and publish a complete local CSV shift as an immutable version."""

import argparse
import csv
import fcntl
import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
from contextlib import closing, contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from processlab.audit import audit_report, default_price  # noqa: E402
from processlab.ledger import load_ledger  # noqa: E402
from processlab.monitor import monitor_report  # noqa: E402
from processlab.monitor_input import load_monitor_csv  # noqa: E402
from processlab.report import dataset_id, make_report, tables  # noqa: E402

MONITOR = ("plans.csv", "units.csv", "orders.csv", "devices.csv")
LEDGER = tuple(f"ledger/{table}.csv" for table in (
    "budget", "expenses", "rates", "jobs", "postings", "pending"
))
OPTIONAL = "referrals.csv"
HEX = re.compile(r"[0-9a-f]{64}")


def inventory(folder):
    if not folder.is_dir() or folder.is_symlink() or (folder / "ledger").is_symlink():
        raise ValueError("交接目录和账本目录须为独立的本地目录")
    checksums = {}
    for name in (*MONITOR, *LEDGER, OPTIONAL):
        path = folder / name
        if path.is_symlink():
            raise ValueError(f"{name} 不接受符号链接")
        if name == OPTIONAL and not path.exists():
            continue
        if not path.is_file():
            raise ValueError(f"{name} 缺失或不是普通文件")
        with path.open("rb") as handle:
            checksums[name] = hashlib.file_digest(handle, "sha256").hexdigest()
    raw = json.dumps(checksums, sort_keys=True, separators=(",", ":")).encode()
    return {"sha256": hashlib.sha256(raw).hexdigest(), "files": checksums}


def environment(folder):
    return {
        "DRIVEWATCH_MONITOR_DIR": str(folder),
        "DRIVEWATCH_LEDGER_DIR": str(folder / "ledger"),
        "DRIVEWATCH_REFERRALS": str(folder / OPTIONAL) if (folder / OPTIONAL).exists() else "",
    }


@contextmanager
def _inputs(folder):
    # Only this standalone validation process sees the staging directory.
    values = environment(folder)
    prior = {k: os.environ.get(k) for k in values}
    try:
        os.environ.update(values)
        yield
    finally:
        for key, value in prior.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def validate(folder):
    with _inputs(folder):
        windows = load_monitor_csv(folder)
        required = {(t, line) for t in range(-11, 49) for line in ("L01", "L02")}
        missing = required - windows.keys()
        if missing:
            t, line = min(missing)
            raise ValueError(f"缺少完整回放所需的 {line} 第 {t} 窗口")
        ledger = load_ledger(folder / "ledger")
        date = ledger.budget["as_of"].isoformat()
        if any(w["as_of"][:10] != date for w in windows.values()):
            raise ValueError("监控业务日与账本截至日不同")
        source = dataset_id()
        audit = audit_report(default_price())
        total = defects = 0
        for tick in range(49):
            view = monitor_report(tick, "ALL")
            frames = [windows[tick, line] for line in ("L01", "L02")]
            actual = {
                "completed": sum(len(w["units"]) for w in frames),
                "defects": sum(bool(u["fault"]) for w in frames for u in w["units"]),
                "plan": sum(w["plan"] for w in frames),
            }
            if (view["as_of"] != frames[0]["as_of"] or view["counts"] != actual
                    or len(view["metrics"]) != 5
                    or any(len(m["history"]) != 12 for m in view["metrics"])):
                raise ValueError(f"第 {tick} 窗口回放结果不一致")
            total += actual["completed"]
            defects += actual["defects"]
        # End-of-shift validation also resolves referrals that become visible after tick 0.
        with closing(sqlite3.connect(":memory:")) as db:
            tables(db)
            first = make_report(db, 0, audit, source)
            last = make_report(db, 48, audit, source)
        if source != dataset_id():
            raise ValueError("校验期间数据发生变化")
        return {
            "dataset_id": source, "date": date, "line_windows": len(windows),
            "replay_frames": 49, "replay_completed": total, "replay_defects": defects,
            "jobs": len(ledger.jobs), "postings": len(ledger.postings),
            "referrals": len(last["links"]), "review_items_at_start": len(first["reviews"]),
            "first_report": first["id"], "last_report": last["id"],
        }


def _target(path):
    if path.is_symlink():
        raise ValueError("发布目标不能为符号链接")
    target = path.resolve()
    if (target == ROOT or target in ROOT.parents
            or any(target.is_relative_to(ROOT / name) for name in ("data", "demo-data"))):
        raise ValueError("请指定独立发布目录，不可写入内置数据目录")
    for name in ("versions", "CURRENT"):
        if (target / name).is_symlink():
            raise ValueError("发布指针和版本目录不接受符号链接")
    return target


def _check_version(version, expected):
    key = version.name
    if (not HEX.fullmatch(key) or version.is_symlink() or not version.is_dir()
            or (version / "manifest.json").is_symlink()):
        raise ValueError("发布版本目录无效")
    info = inventory(version)
    if info["sha256"] != key or (expected is not None and expected != key):
        raise ValueError("已发布文件与版本摘要不符")
    saved = json.loads((version / "manifest.json").read_text(encoding="utf-8"))
    if not isinstance(saved, dict) or any(saved.get(k) != v for k, v in info.items()):
        raise ValueError("已发布文件与清单不符")
    return saved


def _result(version, meta, reused):
    return {**meta, "path": str(version), "env": environment(version), "reused": reused}


def _replay_version(folder, expected):
    saved = _check_version(folder, expected)
    checks = validate(folder)
    if any(saved.get(k) != v for k, v in checks.items()) or _check_version(folder, expected) != saved:
        raise ValueError("已发布清单与实际回放结果不符")
    return saved


def verify(target, expected=None):
    target = _target(target)
    key = (target / "CURRENT").read_text(encoding="ascii").strip()
    if not HEX.fullmatch(key):
        raise ValueError("CURRENT 版本标识无效")
    folder = target / "versions" / key
    return _result(folder, _replay_version(folder, expected), True)


def _write(path, content):
    with path.open("x", encoding="utf-8") as stream:
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())


def publish(source, target, expected=None):
    target = _target(target)
    if source.is_symlink():
        raise ValueError("交接目录不能为符号链接")
    source = source.resolve()
    if target.is_relative_to(source) or source.is_relative_to(target):
        raise ValueError("输入目录与发布目标不可相同或嵌套")
    before = inventory(source)
    key = before["sha256"]
    if expected is not None and expected != key:
        raise ValueError("输入与交付方提供的摘要不符")
    target.mkdir(mode=0o700, parents=True, exist_ok=True)
    versions = target / "versions"
    versions.mkdir(mode=0o700, exist_ok=True)
    version = versions / key
    pointer = target / "CURRENT"
    # The staged directory and CURRENT live on the destination filesystem. Acquire a
    # file lock for cooperating publishers only, leaving pinned readers alone.
    flags = os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW
    with os.fdopen(os.open(target / ".publish.lock", flags, 0o600), "r+b") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        if pointer.exists() and not HEX.fullmatch(pointer.read_text(encoding="ascii").strip()):
            raise ValueError("目标已有非版本指针，拒绝覆盖")
        with tempfile.TemporaryDirectory(dir=target, prefix=".staging-") as work:
            stage = Path(work) / "batch"
            reused = version.exists() or version.is_symlink()
            if reused:
                meta = _replay_version(version, key)
            else:
                (stage / "ledger").mkdir(parents=True)
                for name in before["files"]:
                    with (source / name).open("rb") as src, (stage / name).open("xb") as dst:
                        shutil.copyfileobj(src, dst)
                        dst.flush()
                        os.fsync(dst.fileno())
                if inventory(stage) != before:
                    raise ValueError("交接文件复制期间发生变化")
                meta = {**before, **validate(stage)}
                _write(stage / "manifest.json", json.dumps(meta, ensure_ascii=False, indent=2) + "\n")
                if inventory(stage) != before:
                    raise ValueError("校验期间交接版本已变化")
            if inventory(source) != before:
                raise ValueError("发布期间交接源内容发生变化")
            if not reused:
                stage.rename(version)
            if _check_version(version, key) != meta:
                raise ValueError("发布版本与交接清单不一致")
            if not pointer.exists() or pointer.read_text(encoding="ascii").strip() != key:
                temp = Path(work) / "CURRENT"
                _write(temp, key + "\n")
                os.replace(temp, pointer)
    return _result(version, meta, reused)


def main():
    parser = argparse.ArgumentParser(description="校验并原子发布独立 CSV 班次")
    commands = parser.add_subparsers(dest="command", required=True)
    digest = commands.add_parser("digest")
    digest.add_argument("source", type=Path)
    release = commands.add_parser("publish")
    release.add_argument("source", type=Path)
    for command in (release, commands.add_parser("verify")):
        command.add_argument("target", type=Path)
        command.add_argument("--expected", help="由交付方另行提供的整批 SHA-256")
    args = parser.parse_args()
    try:
        if args.command == "digest":
            print(inventory(args.source)["sha256"])
            return
        if args.command == "verify":
            result = verify(args.target, args.expected)
        else:
            result = publish(args.source, args.target, args.expected)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (OSError, ValueError, sqlite3.Error, csv.Error) as exc:
        parser.exit(2, f"班次交接失败，{exc}\n")


if __name__ == "__main__":
    main()
