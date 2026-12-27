"""Isolated loopback read benchmark and dashboard cache / review-write ablation."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, ExitStack
from datetime import datetime, timezone
import hashlib
import json
from math import ceil
import os
from pathlib import Path
import platform
import socket
import subprocess
import sys
import tempfile
import threading
import time

import httpx

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
LEDGER = DATA / "large-ledger"
CLIENTS = 8
PLAN = ("dashboard", "history", "reports", "report", "history",
        "batch", "dashboard", "reports", "history", "report")
DASHBOARD = "/api/dashboard?line=ALL&price=45&remaining=320"
HISTORY = "/api/history?days=14&line=ALL"
CHILD = """
import socket, sys
if sys.platform == "win32":
    listener = socket.fromshare(sys.stdin.buffer.read())
else:
    listener = socket.socket(fileno=int(sys.argv[1]))
if sys.argv[2] == "uncached":
    # Set the byte cap only in this child before server.create_app constructs its cache.
    from functools import partial
    from processlab import published
    published.Published = partial(published.Published, cap_bytes=0)
import uvicorn
config = uvicorn.Config("processlab.server:app", host="127.0.0.1", workers=1,
    access_log=False, log_level="error", proxy_headers=False)
uvicorn.Server(config).run(sockets=[listener])
"""


def _require(ok):
    if not ok:
        raise ValueError("业务校验未通过")


def _inputs():
    costs = json.loads((LEDGER / "manifest.json").read_text(encoding="utf-8"))
    history = json.loads((DATA / "history/manifest.json").read_text(encoding="utf-8"))
    _require(costs.get("synthetic") is True and history.get("synthetic") is True)
    for name in ("budget", "jobs", "expenses", "postings", "rates", "pending", "large-referrals"):
        path = (DATA if name == "large-referrals" else LEDGER) / f"{name}.csv"
        _require(not path.is_symlink() and path.resolve().is_relative_to(DATA.resolve()))
        _require(hashlib.sha256(path.read_bytes()).hexdigest() == costs["sha256"][path.name])
    _require(costs["scenario_cny"]["completed"] == 2650 and history["unit_count"] == 168910)
    return costs, history


def _env(directory):
    # Discard proxy, tracing, user data sources, watcher and authentication settings.
    return {
        **({"SystemRoot": os.environ["SystemRoot"]} if os.name == "nt" else {}),
        "PATH": os.defpath, "PYTHONPATH": str(ROOT / "src"), "PYTHONNOUSERSITE": "1",
        "PYTHONUTF8": "1", "TEMP": str(directory), "TMP": str(directory),
        "PYTHONDONTWRITEBYTECODE": "1", "HOME": str(directory), "TMPDIR": str(directory),
        "PROCESS_DB": str(directory / "local.sqlite3"),
        "DRIVEWATCH_LEDGER_DIR": str(LEDGER), "DRIVEWATCH_REFERRALS": str(DATA / "large-referrals.csv"),
        "LANGCHAIN_TRACING_V2": "false", "LANGSMITH_TRACING": "false",
    }


@contextmanager
def _server(*, uncached: bool = False):
    with tempfile.TemporaryDirectory() as tmp, socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        base = f"http://127.0.0.1:{sock.getsockname()[1]}"
        fd = sock.fileno()
        # Duplicate the bound socket into the child on either OS. Never release
        # the port and race a second bind, or pass a Windows handle as a POSIX fd.
        options = (
            {"stdin": subprocess.PIPE} if os.name == "nt"
            else {"stdin": subprocess.DEVNULL, "pass_fds": (fd,)}
        )
        proc = subprocess.Popen(
            [sys.executable, "-B", "-c", CHILD, str(fd), "uncached" if uncached else "cached"],
            env=_env(Path(tmp)), cwd=ROOT, **options,
        )
        try:
            if os.name == "nt":
                with proc.stdin:
                    proc.stdin.write(sock.share(proc.pid))
            sock.close()
            with httpx.Client(base_url=base, trust_env=False, timeout=10) as client:
                deadline = time.monotonic() + 30
                while proc.poll() is None and time.monotonic() < deadline:
                    try:
                        if client.get("/api/reports").status_code == 200:
                            break
                    except httpx.TransportError:
                        pass
                    time.sleep(0.05)
                else:
                    raise RuntimeError("隔离的本机服务未启动")
            yield base
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


def _validate(name, payload, expected):
    if name in ("dashboard", "report"):
        view = payload if name == "report" else payload["report"]
        if name == "dashboard":
            _require(payload["tick"] == 0 and payload["watch_seconds"] == 0)
            if "review_version" in expected:
                # The statement ID changes on commit. A concurrent reader may
                # observe either side of this round's transaction, never older.
                item = view["reviews"][0]
                version = expected["review_version"]
                _require(item["id"] == expected["review_id"])
                _require(item["version"] in (version, version + 1))
            else:
                _require(view["id"] == expected["id"])
        _require(view["dataset_id"] == expected["dataset_id"] and len(view["lines"]) == 2)
        _require(len(view["links"]) == 2 and view["daily"][-1]["spent"] == 142112.73)
        audit = payload["audit"]
        _require(all(audit[k] == v for k, v in expected["scenario"].items()))
    elif name == "reports":
        _require(len(payload) == 1 and payload[0]["id"] == expected["id"])
        _require(payload[0]["price"] == 45 and payload[0]["remaining"] == 320)
    elif name == "history":
        _require(payload["manifest"]["unit_count"] == 168910 and len(payload["daily"]) == 14)
        _require(payload["start_date"] == "2026-05-15" and payload["end_date"] == "2026-05-28")
        _require(sum(d["completed"] for d in payload["daily"]) == payload["summary"]["completed"] == 40575)
        _require(sum(d["defects"] for d in payload["daily"]) == sum(d["count"] for d in payload["pareto"]) == 932)
        _require(payload["top_batches"][0]["batch"] == "B260522-L02-23")
    elif name == "batch":
        _require(payload["batch"] == "B260522-L02-23" and payload["device"] == "SIM-L02-EQ2")
        rows = payload["units"]
        _require(len(rows) == len({u["drive"] for u in rows}) == payload["completed"] == 98)
        _require(sum(bool(u["defect"]) for u in rows) == payload["defects"] == 19)
    else:
        raise ValueError("未知压测路径")


def _stats(rows, *, p99: bool = False) -> dict:
    samples = sorted(elapsed for _, elapsed, _ in rows)
    errors = Counter(error for _, _, error in rows if error)
    result = {"requests": len(rows), "errors": sum(errors.values()), "error_types": dict(errors)}
    for percentile in ((50, 95, 99) if p99 else (50, 95)):
        rank = ceil(len(rows) * percentile / 100)
        result[f"p{percentile}_ms"] = round(samples[rank - 1], 3)
    return result


def _read(client: httpx.Client, name: str, path: str, expected: dict) -> tuple[str, float, str]:
    start = time.perf_counter()
    try:
        response = client.get(path)
    except httpx.HTTPError as exc:
        return name, (time.perf_counter() - start) * 1000, type(exc).__name__
    elapsed = (time.perf_counter() - start) * 1000
    error = ""
    if response.status_code != 200:
        error = f"HTTP {response.status_code}"
    else:
        try:
            _validate(name, response.json(), expected)
        except (ValueError, IndexError, TypeError, KeyError, AttributeError):
            error = "invalid_payload"
    return name, elapsed, error


def _measure(clients, routes, expected):
    times = []
    barrier = threading.Barrier(CLIENTS, action=lambda: times.append(time.perf_counter()), timeout=20)

    def worker(index):
        client = clients[index]
        rows = []
        barrier.wait()
        for name in PLAN[index:] + PLAN[:index]:
            rows.append(_read(client, name, routes[name], expected))
        return rows, time.perf_counter()

    with ThreadPoolExecutor(max_workers=CLIENTS) as pool:
        runs = list(pool.map(worker, range(CLIENTS)))
    duration = max(end for _, end in runs) - times[0]
    rows = [item for batch, _ in runs for item in batch]
    return {
        "clients": CLIENTS, "wall_seconds": round(duration, 4), **_stats(rows),
        "requests_per_second": round(len(rows) / duration, 2),
        "routes": {key: _stats([row for row in rows if row[0] == key]) for key in routes},
    }


def _clients(stack: ExitStack, base: str, count: int) -> list[httpx.Client]:
    return [stack.enter_context(httpx.Client(base_url=base, timeout=30, trust_env=False,
                                             follow_redirects=False)) for _ in range(count)]


def run():
    costs, history = _inputs()
    source_hash = hashlib.sha256()
    for path in sorted((ROOT / "src/processlab").glob("*.py")):
        source_hash.update(path.read_bytes())
    with _server() as base, ExitStack() as stack:
        clients = _clients(stack, base, CLIENTS)
        payload = clients[0].get(DASHBOARD).raise_for_status().json()
        report = payload["report"]
        expected = {"id": report["id"], "dataset_id": report["dataset_id"], "scenario": costs["scenario_cny"]}
        _validate("dashboard", payload, expected)
        routes = {"dashboard": DASHBOARD, "history": HISTORY, "reports": "/api/reports",
                  "report": f"/api/reports/{report['id']}",
                  "batch": "/api/history/batches/B260522-L02-23"}
        for key, path in routes.items():
            _validate(key, clients[0].get(path).raise_for_status().json(), expected)
        metrics = _measure(clients, routes, expected)
    _require(_inputs() == (costs, history))
    return {
        "time_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "python": platform.python_version(), "platform": platform.system(), "cpu_count": os.cpu_count(),
        "source_sha256": source_hash.hexdigest(), "history_sha256": history["sha256"],
        "dataset_id": expected["dataset_id"], "report_id": expected["id"],
        "jobs": costs["counts"]["jobs"], "history_rows": history["unit_count"],
        "synthetic": True, "server_workers": 1, **metrics,
    }


def _dashboard_phase(
    readers: list[httpx.Client], control: httpx.Client, expected: dict, rounds: int,
    *, review_id: str = "",
) -> dict:
    """Release all readers together with one optional reviewer each round."""
    before = control.get("/api/ops").raise_for_status().json()
    _require(before["journal_mode"] == "wal" and before["decisions"] == 0)
    barrier = threading.Barrier(len(readers) + 1, timeout=30)
    rows = []
    committed = conflicts = 0

    def read(client: httpx.Client, check: dict) -> tuple[str, float, str]:
        barrier.wait()
        return _read(client, "dashboard", DASHBOARD, check)

    with ThreadPoolExecutor(max_workers=len(readers)) as pool:
        start = time.perf_counter()
        for version in range(rounds):
            check = expected.copy()
            if review_id:
                check.update(review_id=review_id, review_version=version)
            reads = [pool.submit(read, client, check) for client in readers]
            barrier.wait()
            if review_id:
                body = {"id": review_id, "version": version, "tick": 0,
                        "state": "follow_up", "note": f"synthetic review {version + 1}"}
                receipt = control.post("/api/review", json=body).raise_for_status().json()
                _require(receipt["id"] == review_id and receipt["version"] == version + 1)
                committed += 1
                # Replaying the same version must not produce another decision.
                retry = control.post("/api/review", json=body)
                _require(retry.status_code == 409)
                conflicts += 1
            rows.extend(task.result() for task in reads)
        duration = time.perf_counter() - start
    after = control.get("/api/ops").raise_for_status().json()
    _require(after["decisions"] == committed)
    metrics = {
        **_stats(rows, p99=True),
        "wall_seconds": round(duration, 4),
        "requests_per_second": round(len(rows) / duration, 2),
        "cache_hits": after["cache_hits"] - before["cache_hits"],
        "cache_misses": after["cache_misses"] - before["cache_misses"],
    }
    if review_id:
        final = control.get(DASHBOARD).raise_for_status().json()["report"]["reviews"][0]
        _require(final["id"] == review_id and final["version"] == committed)
        metrics.update(write_success=committed, conflicts_409=conflicts,
                       journal_mode=after["journal_mode"])
    return metrics


def run_ablation(rounds: int = 4) -> dict:
    """Compare identical dashboard GETs with and without the published-byte cache."""
    if type(rounds) is not int or rounds < 1:
        raise ValueError("压测轮数须为正整数")
    costs, history = _inputs()
    phases = {}
    expected = {}
    for uncached in (True, False):
        with _server(uncached=uncached) as base, ExitStack() as stack:
            control, *readers = _clients(stack, base, CLIENTS + 1)
            report = control.get(DASHBOARD).raise_for_status().json()["report"]
            if uncached:
                expected = {"id": report["id"], "dataset_id": report["dataset_id"],
                            "scenario": costs["scenario_cny"]}
            # Establish the first stable cache entry and open all client connections.
            for client in readers:
                _validate("dashboard", client.get(DASHBOARD).raise_for_status().json(), expected)
            metrics = _dashboard_phase(readers, control, expected, rounds)
            if not metrics["errors"]:
                _require(metrics["cache_hits"] + metrics["cache_misses"] == metrics["requests"])
            if uncached:
                _require(metrics["cache_hits"] == 0)
                phases["cold_uncached"] = metrics
            else:
                _require(metrics["cache_misses"] == 0)
                phases["warm_cached"] = metrics
                review = report["reviews"][0]
                _require(review["id"] and review["version"] == 0)
                phases["mixed_rw"] = _dashboard_phase(
                    readers, control, expected, rounds, review_id=review["id"]
                )
    _require(_inputs() == (costs, history))
    return {
        "synthetic": True, "platform": platform.system(), "python": platform.python_version(),
        "time_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "dataset_id": expected["dataset_id"], "report_id": expected["id"],
        "clients": CLIENTS, "rounds": rounds, "server_workers": 1,
        "errors": sum(phase["errors"] for phase in phases.values()), **phases,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="在隔离本机服务上执行 80 个混合 HTTP 查询")
    parser.add_argument("--ablation", action="store_true", help="对比看板禁用缓存、预热、并发复核写入")
    parser.add_argument("--label", choices=("baseline", "final", "current"), default="current")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    result = run_ablation() if args.ablation else run()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if args.out:
        prior = json.loads(args.out.read_text(encoding="utf-8")) if args.out.exists() else {}
        prior[args.label] = result
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(prior, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    sys.exit(int(result["errors"] > 0))
