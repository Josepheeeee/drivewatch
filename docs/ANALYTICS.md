# 每日入账趋势与季末预测

DriveWatch 是非官方的独立个人工程。两套演示账本均使用完全合成的业务数据。

累计支出曲线展示部门截至当天已入账的金额。拆检费按总账凭证的入账日归集，即使工单提前几天完成，也不提前计算。同一部门的其他费用按各自的入账日归集。待审单、未入账工单的预留额、监控抽检费和剩余作业预测都不计入曲线。

两套账都从 2026 年 4 月 1 日延伸至 5 月 29 日，共 59 个自然日。下表列出截止日的累计值。调整未来单价或计划数量只改变预测。

| 场景 | 拆检入账 | 部门其他支出 | 累计支出 | 320 块按每块 45 元预测的季末支出 |
| --- | ---: | ---: | ---: | ---: |
| [试点大账本](COSTS_LARGE.md) | 105,061.29 元 | 37,051.44 元 | 142,112.73 元 | 156,512.73 元 |
| [原始基线](LEDGER.md) | 25,600 元 | 61,000 元 | 86,600 元 | 101,000 元 |

试点有 806 笔拆检费晚于作业日入账。比如 [JC-5001](../data/large-ledger/jobs.csv) 在 4 月 1 日作业，[GL-5001](../data/large-ledger/postings.csv) 的 31.60 元计入 4 月 2 日。原始基线在 4 月 15 日出现的跳升，可到[其他费用表](../data/ledger/expenses.csv)核对 EXP-04 的 21,000 元。

## 可复核计算

[ledger_trend](../src/processlab/analytics.py) 接收同一份已验证的 [Ledger](LEDGER.md) 和审计结果。它只把入账日期与整数分金额传给 [DuckDB 查询](../src/processlab/sql/ledger_daily.sql)。查询在独立内存连接中执行，仅使用绑定参数和 SELECT。连接关闭外部访问，禁止临时文件落盘，无需 Pandas 或外部数据库。

1. 根据截止日，从当前自然季度首日生成逐日日期表，包含周末、节假日和截止日。
2. 用 UNION ALL 纵向合并两类分录，再按日期求和。这样同一天的多笔拆检费用和其他支出不会相互交叉放大，金额相同的不同分录也会各自保留。
3. 将日期表左连接到分录，空日的当日发生额为零。按日期排序，用窗口函数分别累计两项支出和总支出。
4. 以整数分核对末日的拆检、其他和总支出。缺少任何一项、相差一分、截止日不一致或输入分录跨期都会抛出 ValueError。完成核对后才转换成元供页面使用。

日期补零针对已通过账本完整性校验的快照。源表缺失、空总账或缺价应由 [加载器](../src/processlab/ledger.py) 拒绝，不能拿零曲线代替未知值。

| 返回字段 | 口径 |
| --- | --- |
| `date` | 业务日，YYYY-MM-DD |
| `day_booked` | 当日已入账的拆检费，元 |
| `day_other` | 当日该部门的其他支出，元 |
| `booked` | 本季度截至该日的累计拆检费，元 |
| `other` | 本季度截至该日的累计其他支出，元 |
| `spent` | 本季度截至该日的累计总支出，元 |

## 复跑两套账的日累计

在项目根目录执行。依赖版本为 DuckDB 1.4.4。

```sh
PYTHONPATH=src .venv/bin/python - <<'PY'
from processlab.analytics import ledger_trend
from processlab.audit import audit_report
from processlab.ledger import load_ledger

for folder in ("data/large-ledger", "data/ledger"):
    audit = audit_report(45, 320, ledger_dir=folder)
    series = ledger_trend(load_ledger(folder), audit)
    print(folder, len(series), series[-1], audit["forecast"])
PY
.venv/bin/python -m pytest -q tests/test_analytics.py
```

测试覆盖同日多笔、延后入账、未入账凭证、闰日、季初、零发生日、分项差异和并发读取。每份快照只覆盖一个部门和一个自然季度。[试点独立复算器](../scripts/reconcile_pilot.py)可从原始 CSV 单独核对期末金额、入账日期及价格边界。若要采用其他财年日历，需要同时修改账本日期校验和 SQL 日期表。
