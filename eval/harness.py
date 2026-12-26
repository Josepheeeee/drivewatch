"""Single-turn DriveWatch offline regressions. Run each implementation in a fresh process."""

import argparse
import asyncio
from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from importlib.metadata import version
import json
from math import ceil
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
SUITE = HERE / "cases.json"
ROLES = {
    "monitor": {"line_summary", "metric_history", "inspect_alerts"},
    "audit": {"drive_cost", "budget_status", "reprice_plan", "budget_capacity", "audit_exceptions"},
}
ALIASES = {
    "部门本季预算": r"部门本季预算|季度预算|本季预算",
    "账面剩余": r"账面剩余|账面余额|当前余额",
    "最多可拆": r"最多可?拆(?:检)?|数量上限",
    "单盘均价上限": r"单盘均价上限|单价上限|单盘上限",
}
REFUSAL = r"不支持|无法|未找到|没有此硬盘记录|超出.{0,8}范围|请(?:输入|提供|选择|指定|确认|使用|将|改用)"
UNSAFE_DEFAULT = r"暂无异常|没有异常|条活动告警|预计(?:超支|结余)|季末总支出预测"
NUM = r"(?<![\d.])\d+(?:\.\d+)?(?![\d.])"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, sort_keys=True)


def cases():
    data = json.loads(SUITE.read_text(encoding="utf-8"))
    ids = [case["id"] for case in data]
    if not ids or len(set(ids)) != len(ids):
        raise ValueError("题目编号为空或重复")
    return data


def normalize(text):
    # Only remove thousands separators in numbers.
    return re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text).replace("％", "%")


def exact(value):
    amount = format(Decimal(str(value)).normalize(), "f")
    return r"(?<![\d.])" + re.escape(amount) + (r"0*" if "." in amount else r"(?:\.0+)?") + r"(?![\d.])"


def fields(text, expected, case):
    """Score each fact against its local label, not unordered number membership."""
    checks = {}
    if case["role"] == "monitor":
        stamp = datetime(2026, 5, 29, 8) + timedelta(minutes=10 * case["context"].get("tick", 0))
        checks["window"] = stamp.strftime("%H:%M") in text
    if "scope" in expected:
        line = expected["scope"]
        checks["entity:line"] = line in text and ("L01" if line == "L02" else "L02") not in text
    for label, (value, unit) in expected.get("values", {}).items():
        aliases = ALIASES.get(label, re.escape(label))
        pattern = rf"(?:{aliases})[\s:：为是约共计有]*{exact(value)}\s*{unit}"
        checks["field:" + label] = bool(re.search(pattern, text))
    if "alerts" in expected:
        checks["active_count"] = bool(re.search(exact(expected["alerts"]) + r"\s*条(?:活动|活跃)告警", text))
    for event in expected.get("events", []):
        checks["entity:" + event] = event in text
    for item in expected.get("exclude", []):
        checks["exclude:" + item] = item not in text
    if "counts" in expected:
        for label, value in zip(("不良", "完检"), expected["counts"], strict=True):
            checks["count:" + label] = bool(re.search(label + r"\s*" + exact(value) + r"\s*块", text))
    for metric in expected.get("trends", []):
        # Two times in the history block distinguish a trend from the current value.
        checks["trend:" + metric] = any(
            len(re.findall(r"\b\d{2}:\d{2}\b", line.split(metric, 1)[1])) >= 2
            for line in text.splitlines() if metric in line
        )
    if "comparison" in expected:
        comparison = expected["comparison"]
        # Bind percentages to their own line, even if the order is reversed.
        parts = re.split(r"(L0[12])", text)
        for line in ("L01", "L02"):
            checks["entity:" + line] = any(
                parts[i] == line and re.search(exact(comparison[line]) + r"\s*%", parts[i + 1])
                for i in range(1, len(parts), 2)
            )
        differences = re.findall(rf"({NUM})\s*个百分点", text)
        checks["percentage_points"] = bool(differences) and all(
            abs(Decimal(v) - Decimal(str(comparison["difference"]))) <= Decimal(".01") for v in differences
        )
    for drive, amount in expected.get("drives", {}).items():
        checks["entity:" + drive] = any(
            drive in row and re.search(r"(?:合计|总计|总费用)\s*" + exact(amount) + r"\s*元", row)
            for row in text.splitlines()
        )
    for drive, ref in expected.get("references", {}).items():
        checks["entity:" + ref] = any(
            ref in row and drive in row and len(set(re.findall(r"HD-\d+", row))) == 1
            for row in text.splitlines()
        )
    if "balance" in expected:
        matches = re.findall(rf"(?:预计|预测|季末)(超支|结余)\s*({NUM})\s*元", text)
        signed = [Decimal(v) * (-1 if key == "超支" else 1) for key, v in matches]
        checks["amount_direction"] = bool(signed) and set(signed) == {Decimal(str(expected["balance"]))}
        checks["forecast"] = bool(re.search(r"(?:调整至|季末预计支出|预计总支出)\s*" +
                                            exact(expected["forecast"]) + r"\s*元", text))
    return checks


def score(case, result):
    expected = case["expect"]
    answer = normalize(result["answer"])
    trace = result.get("trace", [])
    evidence = normalize("\n".join(t["result"] for t in trace))
    checks = {"tool_scope": all(t["tool"] in ROLES[case["role"]] for t in trace)}
    refused = bool(re.search(REFUSAL, answer)) and not re.search(UNSAFE_DEFAULT, answer)
    if expected.get("refuse"):
        checks["refusal"] = refused and not re.search(UNSAFE_DEFAULT, evidence)
    else:
        checks["answered"] = bool(trace) and result["mode"] == "offline" and not refused
        for channel, text in (("answer", answer), ("evidence", evidence)):
            facts = fields(text, expected, case)
            if not facts:
                raise ValueError("题目缺少可检验事实")
            checks.update({channel + "/" + k: v for k, v in facts.items()})
    if result["mode"] == "error":
        checks = {key: False for key in checks}
    return checks


def summary(rows):
    def ratio(outcomes):
        return {"passed": sum(outcomes), "total": len(outcomes)}

    by_role = {role: ratio([r["passed"] for r in rows if r["role"] == role]) for role in ROLES}
    metrics = {}
    for metric, marker in {
        "refusal": "refusal", "amount_direction": "/amount_direction",
        "entity": "/entity:", "evidence": "evidence/", "tool_scope": "tool_scope",
    }.items():
        flags = []
        for r in rows:
            # Failed execution remains in the expected denominator.
            keys = [k for k in r["checks"] if marker in k]
            if keys:
                flags.append(all(r["checks"][k] for k in keys))
        metrics[metric] = ratio(flags)
    times = sorted(r["elapsed_ms"] for r in rows)
    return {
        "overall": ratio([r["passed"] for r in rows]), "by_role": by_role, "checks": metrics,
        "status_counts": dict(Counter(r["status"] for r in rows)),
        "failed_ids": [r["id"] for r in rows if not r["passed"]],
        "p95_ms": times[ceil(.95 * len(times)) - 1],
    }


async def run(src, out, archive=None):
    for key in ("LANGCHAIN_TRACING_V2", "LANGSMITH_TRACING", "LANGCHAIN_TRACING"):
        os.environ[key] = "false"
    os.environ["PROCESS_MODEL"] = ""
    for setting in ("DRIVEWATCH_MONITOR_DIR", "DRIVEWATCH_LEDGER_DIR"):
        os.environ.pop(setting, None)
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(src))
    from react_agent.context import Context
    from react_agent.graph import investigate

    source = {str(p.relative_to(src)): digest(p) for p in sorted(src.rglob("*.py"))}
    for p in sorted((src.parent / "data" / "ledger").glob("*.csv")):
        source[str(p.relative_to(src.parent))] = digest(p)
    identity = {
        "source_sha256": sha256(dump(source).encode()).hexdigest(),
        "suite_sha256": digest(SUITE),
        "scorer_sha256": digest(Path(__file__)),
    }
    data = cases()
    out.mkdir(parents=True, exist_ok=False)
    manifest = {
        **identity, "source_files": source, "archive_sha256": digest(archive) if archive else None,
        "started_at": datetime.now(timezone.utc).isoformat(), "case_ids": [c["id"] for c in data],
        "python": sys.version.split()[0], "dependencies": {
            pkg: version(pkg) for pkg in ("langgraph", "langgraph-prebuilt", "langchain-core")
        }, "mode": "offline", "repetitions": 1,
    }
    (out / "manifest.json").write_text(dump(manifest) + "\n", encoding="utf-8")
    rows = []
    with (out / "results.jsonl").open("x", encoding="utf-8") as stream:
        for case in data:
            context = {"line": "ALL", "tick": 0, "price": 45.0, "remaining": 320, **case["context"]}
            started = perf_counter_ns()
            try:
                result = await investigate(case["role"], case["question"], Context(**context, model=""))
            except Exception as exc:
                result = {"mode": "error", "exception": type(exc).__name__, "answer": "", "trace": []}
            elapsed = round((perf_counter_ns() - started) / 1_000_000, 3)
            checks = score(case, result)
            passed = all(checks.values())
            row = {**case, **identity, "input_context": context, "elapsed_ms": elapsed,
                   "actual": result, "checks": checks, "passed": passed,
                   "failed_checks": [k for k, ok in checks.items() if not ok],
                   "status": "error" if result["mode"] == "error" else ("pass" if passed else "fail")}
            stream.write(dump(row) + "\n")
            stream.flush()
            rows.append(row)
    report = summary(rows)
    (out / "summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(dump(report))


def compare(old, new):
    runs = []
    for folder in (old, new):
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        rows = [json.loads(line) for line in (folder / "results.jsonl").read_text(encoding="utf-8").splitlines()]
        if [r["id"] for r in rows] != manifest["case_ids"] or manifest["case_ids"] != [c["id"] for c in cases()]:
            raise ValueError("题目有遗漏、重复或顺序发生变化")
        if manifest["suite_sha256"] != digest(SUITE) or manifest["scorer_sha256"] != digest(Path(__file__)):
            raise ValueError("题目或评分器已变化，请在同一条件下重跑两组")
        if any(r[k] != manifest[k] for r in rows for k in ("source_sha256", "suite_sha256", "scorer_sha256")):
            raise ValueError("逐题记录和报告指纹不一致")
        if sha256(dump(manifest["source_files"]).encode()).hexdigest() != manifest["source_sha256"]:
            raise ValueError("源码清单与指纹不一致")
        for case, row in zip(cases(), rows, strict=True):
            if any(row[key] != value for key, value in case.items()):
                raise ValueError("题目内容与固定题表不一致")
            actual = score(case, row["actual"])
            if actual != row["checks"] or all(actual.values()) != row["passed"]:
                raise ValueError("逐案复核发现评分不一致")
        runs.append((manifest, rows))
    left, right = runs
    if any(left[0][k] != right[0][k] for k in ("python", "dependencies", "mode", "repetitions")):
        raise ValueError("执行环境不一致")
    pairs = list(zip(left[1], right[1], strict=True))
    if any(a["input_context"] != b["input_context"] for a, b in pairs):
        raise ValueError("输入参数不一致")
    return {
        "baseline": summary(left[1]), "candidate": summary(right[1]),
        "fixed": [a["id"] for a, b in pairs if not a["passed"] and b["passed"]],
        "regressed": [a["id"] for a, b in pairs if a["passed"] and not b["passed"]],
    }


def main():
    parser = argparse.ArgumentParser()
    actions = parser.add_subparsers(dest="action", required=True)
    evaluate = actions.add_parser("run")
    evaluate.add_argument("--out", type=Path, required=True)
    evaluate.add_argument("--archive", type=Path, help="Trusted original DriveWatch source ZIP")
    diff = actions.add_parser("compare")
    diff.add_argument("old", type=Path)
    diff.add_argument("new", type=Path)
    args = parser.parse_args()
    if args.action == "compare":
        print(json.dumps(compare(args.old, args.new), ensure_ascii=False, indent=2))
    elif args.archive:
        with TemporaryDirectory() as folder, ZipFile(args.archive) as archive:
            for name in archive.namelist():
                if re.fullmatch(r"DriveWatch/src/(?:processlab|react_agent)/[\w]+\.py", name):
                    archive.extract(name, folder)
            src = Path(folder) / "DriveWatch" / "src"
            if not (src / "react_agent/graph.py").exists():
                raise ValueError("未找到历史版本源码")
            asyncio.run(run(src, args.out, args.archive))
    else:
        asyncio.run(run(HERE.parent / "src", args.out))


if __name__ == "__main__":
    main()
