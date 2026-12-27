"""Opt-in HTTPS Basic at a trusted TLS proxy. Local UI is strictly loopback only."""

import argparse
import base64
import binascii
import hashlib
import hmac
import json
import os
import re
import secrets
import stat
import tempfile
import time
from collections import Counter
from pathlib import Path
from threading import Lock
from uuid import uuid4

from fastapi import Request
from fastapi.responses import JSONResponse, PlainTextResponse
from starlette.concurrency import run_in_threadpool
from starlette.middleware.gzip import GZipMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

ROLES = ("viewer", "reviewer", "operator")
# Dedicated API credentials are issued explicitly. They must not inherit access
# to combined reports, stored investigations or any write-capable UI operation.
SCOPED_ROUTES = {
    "monitor": {"/api/session", "/api/mcp", "/api/agent", "/api/images/trace"},
    "audit": {"/api/session", "/api/mcp", "/api/agent"},
}
ACCOUNT_ROLES = (*ROLES, *SCOPED_ROUTES)
MUTATIONS = {
    "/api/review": {"reviewer", "operator"},
    "/api/advance": {"operator"},
    "/api/reset": {"operator"},
    "/api/agent": set(ACCOUNT_ROLES),
    "/api/mcp": set(ACCOUNT_ROLES),
}
HEALTH = {"/health/live", "/health/ready"}


_MAX_FILE_BYTES = 65536
_MAX_ACCOUNTS = 256
_NAME = re.compile(r"[a-zA-Z0-9_.-]{1,48}")
_DIGEST = re.compile(r"[a-f0-9]{64}")


def _unique_dict(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("账号或字段重复")
    return result


def _valid_name(name):
    return (
        isinstance(name, str)
        and _NAME.fullmatch(name)
        and name not in {"local", "legacy"}
    )


def _validate_users(users):
    if not isinstance(users, dict) or not 1 <= len(users) <= _MAX_ACCOUNTS:
        raise ValueError("账号数量须为 1 至 256")
    for name, user in users.items():
        if not (
            _valid_name(name)
            and isinstance(user, dict)
            and set(user) == {"role", "sha256"}
            and user["role"] in ACCOUNT_ROLES
            and isinstance(user["sha256"], str)
            and _DIGEST.fullmatch(user["sha256"])
        ):
            raise ValueError("账号、角色或摘要格式无效")
    return users


def _read_credentials(path):
    """Open one local snapshot per request. Never reuse stale records on errors."""
    try:
        # Check and read the same descriptor. O_NONBLOCK avoids waiting on a FIFO.
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(path, flags), "rb") as stream:
            info = os.fstat(stream.fileno())
            if not (
                stat.S_ISREG(info.st_mode)
                and info.st_uid == os.geteuid()
                and stat.S_IMODE(info.st_mode) in (0o400, 0o600)
                and 0 < info.st_size <= _MAX_FILE_BYTES
            ):
                raise ValueError
            raw = stream.read(_MAX_FILE_BYTES + 1)
            if len(raw) != info.st_size:
                raise ValueError
        users = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_dict)
        return _validate_users(users)
    except (OSError, TypeError, ValueError, RecursionError) as exc:
        raise RuntimeError("账号文件不可用，请核对内容、所有者与权限") from exc


def _auth_file():
    env = os.getenv("DRIVEWATCH_ENV", "local")
    auth_path = os.getenv("DRIVEWATCH_AUTH_FILE")
    if env not in {"local", "controlled"} or (env == "controlled") != bool(auth_path):
        raise RuntimeError(
            "受控模式须同时指定 DRIVEWATCH_ENV=controlled 和 DRIVEWATCH_AUTH_FILE"
        )
    return Path(auth_path).absolute() if auth_path else None


def settings():
    file = _auth_file()
    return _read_credentials(file) if file else {}


def create_credentials(out, accounts=None, *, from_file=None, revoke=()):
    """Stage a new private file and return only newly issued, independent secrets."""
    if accounts is None:
        accounts = [] if from_file else [f"{role}:{role}" for role in ROLES]
    if isinstance(accounts, dict):
        accounts = [f"{name}:{role}" for name, role in accounts.items()]
    users = _read_credentials(from_file) if from_file else {}
    removed = set()
    for name in revoke:
        if name not in users:
            raise ValueError("待撤销账号不存在或重复")
        removed.add(name)
        del users[name]
    issued = {}
    for account in accounts:
        name, _, role = account.partition(":")
        if not _valid_name(name) or role not in ACCOUNT_ROLES:
            raise ValueError("请按 名称:角色 指定有效账号，local 和 legacy 为保留名称")
        if name in issued or name in removed:
            raise ValueError("同一账号只能指定一次")
        if name not in users and len(users) >= _MAX_ACCOUNTS:
            raise ValueError("账号数量最多为 256")
        secret = secrets.token_urlsafe(32)
        issued[name] = secret
        users[name] = {
            "role": role,
            "sha256": hashlib.sha256(secret.encode()).hexdigest(),
        }
    if not issued and not removed:
        raise ValueError("请至少指定一项账号变更")
    _validate_users(users)
    target = Path(out)
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=target.parent
    ) as stream:
        json.dump(users, stream)
        stream.flush()
        os.fchmod(stream.fileno(), 0o400)
        os.fsync(stream.fileno())
        # Exclusive publication. A failed issue never overwrites the live credential file.
        os.link(stream.name, target)
    return issued


def authenticate(header, users):
    try:
        scheme, value = header.split(" ", 1)
        if scheme.lower() != "basic" or len(value) > 512:
            return None
        name, secret = (
            base64.b64decode(value, validate=True).decode("utf-8").split(":", 1)
        )
        account = users.get(name)
        good = hmac.compare_digest(
            hashlib.sha256(secret.encode()).hexdigest(),
            account["sha256"] if account else "0" * 64,
        )
        if good and account:
            return name, account["role"]
    except (ValueError, binascii.Error):
        pass
    return None


class Metrics:
    def __init__(self):
        self.lock = Lock()
        self.n = Counter()
        self.t = Counter()
        self.buckets = Counter()
        self.started = time.monotonic()

    def record(self, route, code, elapsed):
        with self.lock:
            self.n[(route, code)] += 1
            self.t[route] += elapsed
            for limit in (0.01, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, float("inf")):
                if elapsed <= limit:
                    self.buckets[(route, limit)] += 1

    def render(self):
        with self.lock:
            rows = ["# TYPE drivewatch_http_requests_total counter"]
            for (route, code), n in sorted(self.n.items()):
                rows.append(
                    f'drivewatch_http_requests_total{{route="{route}",status="{code}"}} {n}'
                )
            rows.append("# TYPE drivewatch_http_duration_seconds histogram")
            for route, total in sorted(self.t.items()):
                for limit in (0.01, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, float("inf")):
                    le = "+Inf" if limit == float("inf") else str(limit)
                    rows.append(
                        f'drivewatch_http_duration_seconds_bucket{{route="{route}",le="{le}"}} {self.buckets[(route, limit)]}'
                    )
                rows.append(
                    f'drivewatch_http_duration_seconds_count{{route="{route}"}} {self.buckets[(route, float("inf"))]}'
                )
                rows.append(
                    f'drivewatch_http_duration_seconds_sum{{route="{route}"}} {total:.6f}'
                )
            return "\n".join(rows) + "\n"


def install(app):
    # Freeze the mode and path, never the user list. Losing this file must not
    # switch a running controlled service back to local operator permissions.
    auth_file = _auth_file()

    def check_credentials():
        if auth_file:
            _read_credentials(auth_file)

    check_credentials()
    app.state.check_credentials = check_credentials
    meter = Metrics()
    app.state.controlled = auth_file is not None
    app.add_middleware(GZipMiddleware, minimum_size=3000, compresslevel=2)
    if not auth_file:
        app.add_middleware(
            TrustedHostMiddleware,
            allowed_hosts=["localhost", "127.0.0.1", "testserver"],
        )

    @app.middleware("http")
    async def authorize(request: Request, call_next):
        start = time.perf_counter()
        path = request.url.path.rstrip("/") or "/"
        rid = uuid4().hex

        def deny(code, reason):
            meter.record("authorization", code, time.perf_counter() - start)
            headers = {"X-Request-ID": rid, "Cache-Control": "no-store"}
            if code == 401:
                headers["WWW-Authenticate"] = 'Basic realm="DriveWatch"'
            return JSONResponse({"detail": reason}, status_code=code, headers=headers)

        request.state.actor = "local"
        request.state.role = "operator"
        request.state.request_id = rid
        if (
            not auth_file
            and request.client
            and request.client.host not in ("127.0.0.1", "::1", "testclient")
        ):
            return deny(403, "本机模式不允许远程访问")
        if path not in HEALTH:
            if auth_file:
                if request.url.scheme != "https":
                    return deny(403, "受控模式需要可信 TLS 入口")
                try:
                    users = await run_in_threadpool(_read_credentials, auth_file)
                except RuntimeError:
                    return deny(503, "访问控制暂不可用")
                identity = authenticate(request.headers.get("authorization", ""), users)
                if not identity:
                    return deny(401, "请提供有效的访问凭据")
                request.state.actor, request.state.role = identity
            role = request.state.role
            if role in SCOPED_ROUTES and path not in SCOPED_ROUTES[role]:
                return deny(403, "当前账号仅能查询指定角色的工具")
            request.state.tool_scope = "all" if role in ROLES else role
            if request.method not in ("HEAD", "GET", "OPTIONS"):
                origin = request.headers.get("origin")
                if request.headers.get("sec-fetch-site") == "cross-site" or (
                    origin and origin != str(request.base_url).rstrip("/")
                ):
                    return deny(403, "拒绝跨站写入")
                if request.state.role not in MUTATIONS.get(path, set()):
                    return deny(403, "当前角色没有此操作权限")
            if path in ("/metrics", "/api/ops") and request.state.role != "operator":
                return deny(403, "仅运行管理员可查询")
        try:
            response = await call_next(request)
        except Exception:
            meter.record("application", 500, time.perf_counter() - start)
            raise
        route = getattr(request.scope.get("route"), "path", "static")
        meter.record(route, response.status_code, time.perf_counter() - start)
        response.headers.update(
            {
                "X-Request-ID": rid,
                "X-Content-Type-Options": "nosniff",
                "X-Frame-Options": "DENY",
                "Referrer-Policy": "no-referrer",
                "Cache-Control": "no-store"
                if path.startswith("/api") or path == "/metrics"
                else "no-cache",
            }
        )
        return response

    @app.get("/api/session")
    def session(request: Request):
        return dict(
            user=request.state.actor,
            role=request.state.role,
            controlled=app.state.controlled,
        )

    @app.get("/metrics")
    def metrics():
        return PlainTextResponse(meter.render(), media_type="text/plain; version=0.0.4")


def main(argv=None):
    parser = argparse.ArgumentParser(description="生成或轮换本机 HTTPS 账号摘要")
    parser.add_argument("--out", required=True, help="只写入尚不存在的新文件")
    parser.add_argument(
        "--account",
        action="append",
        metavar="NAME:ROLE",
        help="新增或轮换个人账号，可重复。可选角色为 " + "、".join(ACCOUNT_ROLES),
    )
    parser.add_argument("--from-file", help="保留该文件中未变更账号的摘要")
    parser.add_argument(
        "--revoke",
        action="append",
        default=[],
        metavar="NAME",
        help="撤销原文件中的指定账号，可重复",
    )
    args = parser.parse_args(argv)
    if args.revoke and not args.from_file:
        parser.error("--revoke 须与 --from-file 一起使用")
    try:
        accounts = create_credentials(
            args.out, args.account, from_file=args.from_file, revoke=args.revoke
        )
    except (ValueError, RuntimeError, OSError) as exc:
        parser.error(str(exc))
    if args.account is None and not args.from_file:
        print("默认角色账号仅供本地联调，试点请用 --account 为每人单独发放。")
    if accounts:
        print("以下随机密码只显示一次，请妥善保管并避免写入日志。")
        for username, password in accounts.items():
            print(username, password)
    else:
        print("已生成撤权后的账号文件。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
