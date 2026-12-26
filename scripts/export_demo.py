"""Export deterministic, synthetic ProcessLab source rows without running the web app."""

import argparse
import csv
import io
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from processlab.audit import audit_report  # noqa: E402
from processlab.monitor import window_records  # noqa: E402


def _tables(price, remaining, first_tick):
    for variable in ("DRIVEWATCH_LEDGER_DIR", "DRIVEWATCH_MONITOR_DIR"):
        if variable in os.environ:
            raise ValueError(
                f"检测到 {variable}，禁止导出自定义目录。请在未设置替换目录的环境中导出合成样本。"
            )
    audit = audit_report(price, remaining)
    tables = {
        "audit_records.csv": audit["records"],
        "audit_findings.csv": audit["findings"],
        "audit_scenario.csv": [
            {k: v for k, v in audit.items() if not isinstance(v, list)}
        ],
        "plans.csv": [],
        "units.csv": [],
        "orders.csv": [],
        "devices.csv": [],
    }
    for tick in range(first_tick, 49):
        for line in ("L01", "L02"):
            w = window_records(tick, line)
            keys = {
                "window_id": w["id"],
                "tick": tick,
                "line": line,
                "as_of": w["as_of"],
            }
            tables["plans.csv"].append({**keys, "plan": w["plan"]})
            for unit in w["units"]:
                fees = unit["sample_cents"] or {}
                tables["units.csv"].append(
                    {
                        **keys,
                        "id": unit["id"],
                        "fault": unit["fault"],
                        **{
                            f"{k}_cents": fees.get(k)
                            for k in ("labor", "material", "equipment")
                        },
                    }
                )
            for filename, field in (
                ("orders.csv", "open_orders"),
                ("devices.csv", "devices"),
            ):
                tables[filename].extend({**keys, **row} for row in w[field])
    return tables


def _dictionary(tables):
    plans = tables["plans.csv"]
    counts = "\n".join(f"| `{name}` | {len(rows)} |" for name, rows in tables.items())
    return f"""# ProcessLab 合成数据字典

全部为可复现的模拟记录。数值、费率和日期仅供演示，不代表任何企业的生产记录或预算。
CSV 使用带 BOM 的 UTF-8 编码，首行为字段名。建议按文本导入编号列。

| 文件 | 数据行数 |
| --- | ---: |
{counts}

## 审计与预算

按自然季度演示。金额单位均为人民币元。与监控抽检数据分开核算，两者不得相加。

- `audit_records.csv` 每行一块已审定硬盘。id 为盘号，job 为工单，date 为作业日，line 为产线。
  labor_minutes 和 equipment_minutes 为人工及设备使用分钟数，小时费率分别为 72 元和 48 元。
  labor、material、equipment 依次为人工、材料和设备费，三者之和为 total。每盘使用一套材料。
- `audit_findings.csv` 每行一项待审凭证。id 为凭证号，drive 关联审计盘号。
  title、reason、action 为疑点、证据及建议操作。amount 为疑似重复金额或报价差额，均不计入实际支出。
- `audit_scenario.csv` 的 department 为部门，as_of 为测算日，quarter 为预算季度。budget 为部门目标，
  completed 和 remaining 分别是已完成和预计剩余盘数。已审定拆检费 booked 加其他支出 other 等于 spent，
  当前余额 balance 等于 budget 减 spent。old_price 和 price 为原、新单盘均价，
  old_material_price 和 material_price 为原、新每套材料单价。仅对剩余盘数调整材料费。
  forecast 等于 spent 加 price 乘 remaining。old_forecast 按原均价计算。
  delta 为新预测减旧预测，headroom 为预算减新预测，负值表示预计超支。
  capacity 是当前余额最多可拆的整块数，price_ceiling 是保留剩余量时的单盘均价上限，
  无剩余计划或账面已超支时不填。fixed_price 是计划单盘人工与设备费之和。

## 监控窗口

每条线 {len(plans) // 2} 个十分钟窗口，结束时刻从 {plans[0]["as_of"]} 至 {plans[-1]["as_of"]}。
四张表按 window_id 关联，line 为产线，as_of 为窗口结束时刻，tick 为相对 08:00 的十分钟偏移。
默认使用第 1 至 48 个窗口。加 `--include-history` 可包含第 -11 至 0 个窗口，复现开班告警及历史曲线。

- `plans.csv` 每个窗口每条线一行，plan 为计划盘数。
- `units.csv` 每行一块完检盘，id 为盘号。fault 为故障码及名称，空白代表未发现故障。
  labor_cents、material_cents 和 equipment_cents 为抽检人工、材料和设备费，单位是人民币分。
  三列空白表示未抽检。单盘抽检均价为这三列之和除以抽检盘数，再除以 100 换算为元。
- `orders.csv` 每行一张尚未完成的工单快照。id 为工单号，wait_minutes 为工序停留分钟数，超过 30 分钟计为超时。
- `devices.csv` 每行一台设备在该窗口的记录。id 为设备编号，busy_seconds 为运行秒数，单台可用 600 秒。

完成率为完检量除以计划量，不良盘率为故障盘数除以完检量，利用率为总运行秒数除以总可用秒数。
合并产线时先合计分子和分母，再计算百分比。
"""


def _csv(rows, *, empty_fields=None):
    stream = io.StringIO(newline="")
    if not rows and not empty_fields:
        raise ValueError("必需的数据表为空，无法导出")
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]) if rows else empty_fields)
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8-sig")


def export_demo(out: Path, price=45, remaining=320, include_history=False):
    tables = _tables(price, remaining, -11 if include_history else 1)
    finding_fields = ["id", "drive", "title", "reason", "action", "amount"]
    payloads = {
        out / name: _csv(
            rows, empty_fields=finding_fields if name == "audit_findings.csv" else None
        )
        for name, rows in tables.items()
    }
    payloads[out / "README.md"] = _dictionary(tables).encode("utf-8")
    # Check all names before writing. Exact repeats are no-ops.
    pending = []
    for path, content in payloads.items():
        if path.is_symlink():
            raise FileExistsError(f"拒绝写入符号链接 {path}")
        if not path.exists():
            pending.append(path)
        elif (
            not path.is_file()
            or path.stat().st_size != len(content)
            or path.read_bytes() != content
        ):
            raise FileExistsError(f"已有不同内容的文件 {path}，请用 --out 指定新目录")
    out.mkdir(parents=True, exist_ok=True)
    for path in pending:
        with path.open("xb") as f:
            f.write(payloads[path])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="导出监控和审计合成数据")
    parser.add_argument("--out", type=Path, default=ROOT / ".runtime" / "export")
    parser.add_argument("--price", type=float, default=45, help="预计单盘均价（元）")
    parser.add_argument("--remaining", type=int, default=320, help="预计剩余盘数")
    parser.add_argument(
        "--include-history", action="store_true", help="加上 08:00 快照及此前 11 个窗口"
    )
    args = parser.parse_args()
    try:
        export_demo(args.out, args.price, args.remaining, args.include_history)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(f"已校验或写入 7 张合成数据表与数据字典，目录为 {args.out}")
