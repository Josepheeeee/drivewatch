"""Local HTTP read benchmark. No configurable endpoint or external input path."""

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
import socket, sys, uvicorn
listener = socket.socket(fileno=int(sys.argv[1]))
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
        "PATH": os.defpath, "PYTHONPATH": str(ROOT / "src"), "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1", "HOME": str(directory), "TMPDIR": str(directory),
        "PROCESS_DB": str(directory / "local.sqlite3"),
        "DRIVEWATCH_LEDGER_DIR": str(LEDGER), "DRIVEWATCH_REFERRALS": str(DATA / "large-referrals.csv"),
        "LANGCHAIN_TRACING_V2": "false", "LANGSMITH_TRACING": "false",
    }


@contextmanager
def _server():
    with tempfile.TemporaryDirectory() as tmp, socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        base = f"http://127.0.0.1:{sock.getsockname()[1]}"
        fd = sock.fileno()
        proc = subprocess.Popen(
            [sys.executable, "-B", "-c", CHILD, str(fd)], env=_env(Path(tmp)),
            pass_fds=(fd,), cwd=ROOT, stdin=subprocess.DEVNULL,
        )
        try:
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


def _stats(rows):
    samples = sorted(elapsed for _, elapsed, _ in rows)
    errors = Counter(error for _, _, error in rows if error)
    return {"requests": len(rows), "errors": sum(errors.values()), "error_types": dict(errors),
            "p50_ms": round(samples[ceil(len(rows) * 0.50) - 1], 3),
            "p95_ms": round(samples[ceil(len(rows) * 0.95) - 1], 3)}


def _measure(clients, routes, expected):
    times = []
    barrier = threading.Barrier(CLIENTS, action=lambda: times.append(time.perf_counter()), timeout=20)

    def worker(index):
        client = clients[index]
        rows = []
        barrier.wait()
        for name in PLAN[index:] + PLAN[:index]:
            start = time.perf_counter()
            error = ""
            try:
                response = client.get(routes[name])
                elapsed = time.perf_counter() - start
                if response.status_code != 200:
                    error = f"HTTP {response.status_code}"
                else:
                    _validate(name, response.json(), expected)
            except httpx.HTTPError as exc:
                elapsed = time.perf_counter() - start
                error = type(exc).__name__
            except (ValueError, IndexError, TypeError, KeyError, AttributeError):
                error = "invalid_payload"
            rows.append((name, elapsed * 1000, error))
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


def run():
    costs, history = _inputs()
    source_hash = hashlib.sha256()
    for path in sorted((ROOT / "src/processlab").glob("*.py")):
        source_hash.update(path.read_bytes())
    with _server() as base, ExitStack() as stack:
        clients = [stack.enter_context(httpx.Client(base_url=base, timeout=30, trust_env=False,
                                                     follow_redirects=False)) for _ in range(CLIENTS)]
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


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="在隔离本机服务上执行 80 个混合 HTTP 查询")
    parser.add_argument("--label", choices=("baseline", "final", "current"), default="current")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    result = run()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if args.out:
        prior = json.loads(args.out.read_text(encoding="utf-8")) if args.out.exists() else {}
        prior[args.label] = result
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(prior, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    sys.exit(int(result["errors"] > 0))
