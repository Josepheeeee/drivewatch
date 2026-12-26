"""Local SQLite online snapshot, standalone integrity check and non-destructive restore."""

import argparse
from contextlib import closing
from hashlib import file_digest
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
from tempfile import TemporaryDirectory
from time import monotonic

_DEFAULT = Path(__file__).resolve().parents[2] / ".runtime" / "demo.sqlite3"
_TABLES = {
    "clock": "tick",
    "inputs": "key",
    "mail": "id time subject body kind",
    "decisions": "id version state note updated_at item_json",
    "statements": "id payload created_at",
    "investigations": "id payload created_at",
}
_OPTIONAL = {
    "review_authors": "id version actor request_id scope",
    "mail_delivery": "message_id destination dataset event_id status attempts last_error updated_at",
}
_SIDECARS = ("-wal", "-shm", "-journal")


def _digest_file(path):
    return path.with_name(path.name + ".sha256")


def _digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def _exists(path):
    return path.is_symlink() or path.exists()


def _standalone(path):
    if any(_exists(path.with_name(path.name + suffix)) for suffix in _SIDECARS):
        raise ValueError("发现 SQLite 日志或共享内存文件，请使用独立的离线备份")


def _new_target(path):
    if _exists(path) or _exists(_digest_file(path)):
        raise FileExistsError("目标文件或摘要已存在，请指定新的文件名")
    _standalone(path)


def _read_only(path, *, immutable=False):
    if not path.is_file() or path.is_symlink():
        raise ValueError("请选择已存在的本地数据库文件")
    uri = path.absolute().as_uri() + "?mode=ro" + ("&immutable=1" if immutable else "")
    db = sqlite3.connect(uri, uri=True, timeout=5)
    db.execute("PRAGMA query_only = ON")
    db.execute("PRAGMA trusted_schema = OFF")
    return db


def _health(path):
    _standalone(path)
    counts = {}
    with closing(_read_only(path, immutable=True)) as db:
        if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("SQLite 完整性检查失败")
        if db.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("SQLite 外键检查失败")
        names = {
            n
            for (n,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        for table, expected in (_TABLES | _OPTIONAL).items():
            if table not in names:
                if table in _OPTIONAL:
                    continue
                raise ValueError(f"缺少 DriveWatch 表 {table}")
            fields = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
            if not set(expected.split()) <= fields:
                raise ValueError(f"DriveWatch 表 {table} 字段不完整")
            counts[table] = db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        if counts["inputs"] != 1 or counts["clock"] != 1 or not counts["statements"]:
            raise ValueError("回放状态不完整，请先成功打开一次看板")
        tick = db.execute("SELECT tick FROM clock").fetchone()[0]
        if type(tick) is not int or not 0 <= tick <= 48:
            raise ValueError("回放窗口编号无效")
        for table, field in (
            ("statements", "payload"),
            ("investigations", "payload"),
            ("decisions", "item_json"),
        ):
            for (value,) in db.execute(f"SELECT {field} FROM {table}"):
                try:
                    if not isinstance(json.loads(value), dict):
                        raise ValueError
                except (TypeError, ValueError) as exc:
                    raise ValueError(f"{table} 存在无效的 JSON 快照") from exc
    return {"integrity": "ok", "usable": True, "tick": tick, "counts": counts}


def _expected(path):
    checksum = _digest_file(path)
    if not checksum.is_file() or checksum.is_symlink() or checksum.stat().st_size > 128:
        raise ValueError("缺少有效的 .sha256 摘要文件")
    value = checksum.read_text(encoding="ascii").strip()
    if not re.fullmatch("[0-9a-f]{64}", value):
        raise ValueError("摘要格式不正确")
    return value


def verify_backup(archive: str | Path) -> dict:
    """Verify an offline copy without opening it for writes or following WAL files."""
    path = Path(archive)
    if not path.is_file() or path.is_symlink():
        raise ValueError("备份文件不存在或不是普通文件")
    _standalone(path)
    expected = _expected(path)
    if _digest(path) != expected:
        raise ValueError("SHA-256 校验不一致，禁止恢复")
    status = _health(path)
    if _digest(path) != expected:
        raise ValueError("文件在校验期间发生变化")
    return {
        **status,
        "file": str(path),
        "bytes": path.stat().st_size,
        "sha256": expected,
    }


def _publish(temp, target):
    # Use same-filesystem hard links for exclusive, atomic publication of each file.
    # A failed race can never replace an existing database.
    status = verify_backup(temp)
    _new_target(target)
    sidecar = _digest_file(target)
    os.link(_digest_file(temp), sidecar)
    try:
        os.link(temp, target)
    except OSError:
        if sidecar.samefile(_digest_file(temp)):
            sidecar.unlink()
        raise
    status["file"] = str(target)
    return status


def _snapshot(source, target, *, restore):
    source, target = Path(source), Path(target)
    _new_target(target)
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".dw-snapshot-", dir=target.parent) as folder:
        temp = Path(folder) / "snapshot.sqlite3"
        temp.touch(mode=0o600, exist_ok=False)
        if restore:
            # Verify the archive before copying, then verify the copied bytes again.
            checksum = verify_backup(source)["sha256"]
            shutil.copyfile(source, temp)
        else:
            deadline = monotonic() + 30

            def progress(_status, _remaining, _total):
                if monotonic() > deadline:
                    raise TimeoutError("在线备份超过 30 秒，请稍后重试")

            with (
                closing(_read_only(source)) as src,
                closing(sqlite3.connect(temp)) as dest,
            ):
                src.backup(dest, pages=128, progress=progress, sleep=0.05)
                # A WAL-mode source must yield a standalone, journal-free copy.
                dest.execute("PRAGMA journal_mode=DELETE").fetchone()
            checksum = _digest(temp)
        with temp.open("rb") as stream:
            os.fsync(stream.fileno())
        with _digest_file(temp).open("x", encoding="ascii") as f:
            os.chmod(f.fileno(), 0o600)
            f.write(checksum + "\n")
            f.flush()
            os.fsync(f.fileno())
        return _publish(temp, target)


def create_backup(source: str | Path, target: str | Path) -> dict:
    """Copy committed data through SQLite's backup API, including uncheckpointed WAL."""
    return _snapshot(source, target, restore=False)


def restore_backup(archive: str | Path, target: str | Path) -> dict:
    """Create a new working copy. Never patch the active database in place."""
    return _snapshot(archive, target, restore=True)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="DriveWatch 本机数据库备份、校验与恢复"
    )
    sub = parser.add_subparsers(dest="action", required=True)
    create = sub.add_parser("create", help="为已初始化的 SQLite 数据库创建在线备份")
    create.add_argument("--db", type=Path, default=os.getenv("PROCESS_DB", _DEFAULT))
    create.add_argument("--out", type=Path, required=True)
    sub.add_parser("verify", help="检查独立备份和同名摘要").add_argument(
        "archive", type=Path
    )
    restore = sub.add_parser("restore", help="恢复到尚不存在的新文件")
    restore.add_argument("archive", type=Path)
    restore.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.action == "create":
            status = create_backup(args.db, args.out)
        elif args.action == "restore":
            status = restore_backup(args.archive, args.out)
        else:
            status = verify_backup(args.archive)
    except (ValueError, OSError, sqlite3.Error) as exc:
        print(f"操作失败，未确认文件可用。{exc}", file=sys.stderr)
        return 1
    print("SQLite 完整性、应用表和 SHA-256 校验通过，文件健康可用。")
    print(json.dumps(status, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
