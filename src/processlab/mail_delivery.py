"""Materialize replay mail locally. Only an explicit loopback SMTP sink is supported."""

import argparse
import hashlib
import json
import os
import smtplib
import sqlite3
import sys
import tempfile
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import format_datetime
from pathlib import Path

RUNTIME = Path(__file__).resolve().parents[2] / ".runtime"
FROM = "alerts@example.invalid"
TO = "review@example.invalid"
_ZONE = timezone(timedelta(hours=8))
_LEASE_SECONDS = 60
_SCHEMA = """CREATE TABLE IF NOT EXISTS mail_delivery (
    message_id TEXT NOT NULL, destination TEXT NOT NULL, dataset TEXT NOT NULL,
    event_id TEXT NOT NULL, status TEXT NOT NULL, attempts INTEGER NOT NULL,
    last_error TEXT, updated_at INTEGER NOT NULL,
    PRIMARY KEY (message_id, destination)
)"""


def _key(row):
    data = json.dumps(tuple(row), ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _render(row, key):
    """Produce identical SMTP wire bytes across retries and playback resets."""
    msg = EmailMessage(policy=SMTP)
    msg["From"] = FROM
    msg["To"] = TO
    msg["Message-ID"] = f"<{key}@example.invalid>"
    when = datetime.strptime(row["time"], "%Y-%m-%d %H:%M").replace(tzinfo=_ZONE)
    msg["Date"] = format_datetime(when)
    msg["Subject"] = f"[DriveWatch 本机演示] {row['subject']}"
    msg.set_content(
        f"{row['body']}\n\n事件编号 {row['id']}\n数据快照 {row['dataset']}\n"
        "仅供本机测试。未提交任何财务或生产操作。\n",
        charset="utf-8",
        cte="base64",
    )
    return msg.as_bytes()


def _materialize(path: Path, data: bytes):
    """Publish a finished message without replacing a conflicting local file."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".mail-") as tmp:
        tmp.write(data)
        tmp.flush()
        os.fsync(tmp.fileno())
        try:
            os.link(tmp.name, path)
        except FileExistsError:
            if path.is_symlink() or not path.is_file() or path.read_bytes() != data:
                raise FileExistsError(
                    f"已有不同内容的同名文件 {path.name}，未覆盖"
                ) from None
            return False
    return True


def _send_local(port, data):
    # Numeric IPv4 and a fixed EHLO identity avoid remote hostname discovery.
    with smtplib.SMTP(
        "127.0.0.1", port, local_hostname="[127.0.0.1]", timeout=3
    ) as smtp:
        smtp.sendmail(FROM, [TO], data)


def _claim(db, row, key, destination):
    """Claim a current event in a short transaction, not across SMTP I/O."""
    now = int(time.time())
    with db:
        db.execute("BEGIN IMMEDIATE")
        # A dataset switch or rewind can remove an event after the first SELECT.
        current = db.execute(
            "SELECT inputs.key AS dataset, m.id, m.time, m.subject, m.body, m.kind "
            "FROM inputs CROSS JOIN mail AS m WHERE inputs.key=? AND m.id=?",
            (row["dataset"], row["id"]),
        ).fetchone()
        if not current or _key(current) != key:
            return None
        saved = db.execute(
            """INSERT INTO mail_delivery VALUES(?,?,?,?,'sending',1,NULL,?)
               ON CONFLICT(message_id,destination) DO UPDATE SET
                 status='sending', attempts=attempts+1, updated_at=excluded.updated_at
               WHERE status='failed' OR (status='sending' AND updated_at<=?)
               RETURNING attempts""",
            (key, destination, row["dataset"], row["id"], now, now - _LEASE_SECONDS),
        ).fetchone()
        return saved[0] if saved else None


def _finish(db, key, destination, attempt, error=None):
    with db:
        db.execute(
            "UPDATE mail_delivery SET status=?, last_error=?, updated_at=? "
            "WHERE message_id=? AND destination=? AND attempts=?",
            (
                "failed" if error else "done",
                error,
                int(time.time()),
                key,
                destination,
                attempt,
            ),
        )


def _events(db):
    with db:
        db.execute("BEGIN")
        tables = {
            row[0]
            for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        if not {"inputs", "mail"} <= tables:
            raise ValueError("尚未初始化回放，请先打开看板")
        if db.execute("SELECT count(*) FROM inputs").fetchone()[0] != 1:
            raise ValueError("需要一个有效的数据快照")
        rows = db.execute(
            "SELECT inputs.key AS dataset, m.id, m.time, m.subject, m.body, m.kind "
            "FROM inputs CROSS JOIN mail AS m ORDER BY m.rowid"
        ).fetchall()
    db.execute(_SCHEMA)
    return rows


def deliver_once(
    db_path: str | Path, out: str | Path = RUNTIME / "mail", *, smtp_port=None
):
    """Write .eml files and, only if requested, submit to one local test port."""
    if smtp_port is not None and (
        type(smtp_port) is not int or not 1024 <= smtp_port <= 65535
    ):
        raise ValueError("本机测试 SMTP 端口应为 1024 至 65535 的整数")
    path = Path(db_path).resolve()
    if not path.is_file():
        raise ValueError("尚无事件数据库，请先打开看板或使用 --db 指定现有数据库")
    folder = Path(out).resolve()
    result = dict(written=0, sent=0, failed=0, skipped=0)
    with closing(
        sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=8)
    ) as db:
        db.row_factory = sqlite3.Row
        for row in _events(db):
            key = _key(row)
            file = folder / f"{key}.eml"
            targets = [("eml:" + str(folder), False)]
            if smtp_port is not None:
                targets.append((f"smtp:127.0.0.1:{smtp_port}", True))
            changed = False
            for destination, is_smtp in targets:
                attempt = _claim(db, row, key, destination)
                if attempt is None:
                    continue
                changed = True
                try:
                    data = _render(row, key)
                    if is_smtp:
                        _send_local(smtp_port, data)
                        result["sent"] += 1
                    elif _materialize(file, data):
                        result["written"] += 1
                except (OSError, ValueError, TypeError) as exc:
                    # Do not persist the SMTP server's response text or the message body.
                    reason = type(exc).__name__
                    if isinstance(exc, smtplib.SMTPResponseException):
                        reason += f" ({exc.smtp_code})"
                    _finish(db, key, destination, attempt, reason)
                    result["failed"] += 1
                    break
                _finish(db, key, destination, attempt)
            if not changed:
                result["skipped"] += 1
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description="将当前回放的通知保存为本机邮件文件")
    parser.add_argument(
        "--db", type=Path, default=os.getenv("PROCESS_DB", RUNTIME / "demo.sqlite3")
    )
    parser.add_argument("--out", type=Path, default=RUNTIME / "mail")
    parser.add_argument(
        "--smtp-port", type=int, help="仅限 127.0.0.1 上的本机测试接收器"
    )
    parser.add_argument(
        "--watch", type=int, metavar="秒", help="按指定秒数重复处理，默认仅执行一次"
    )
    args = parser.parse_args(argv)
    if args.watch is not None and args.watch < 1:
        parser.error("轮询间隔至少为 1 秒")
    if args.smtp_port is not None and not 1024 <= args.smtp_port <= 65535:
        parser.error("测试端口须在 1024 至 65535 之间")
    try:
        while True:
            try:
                result = deliver_once(args.db, args.out, smtp_port=args.smtp_port)
                print(json.dumps(result), flush=True)
                code = int(bool(result["failed"]))
            except (ValueError, OSError, sqlite3.Error) as exc:
                print(f"未完成本机邮件任务，{exc}", file=sys.stderr, flush=True)
                code = 2
            if args.watch is None:
                return code
            time.sleep(args.watch)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
