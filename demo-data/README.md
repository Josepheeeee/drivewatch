# ProcessLab 合成数据字典

全部为可复现的模拟记录。数值、费率和日期仅供演示，不代表任何企业的生产记录或预算。
CSV 使用带 BOM 的 UTF-8 编码，首行为字段名。建议按文本导入编号列。

| 文件 | 数据行数 |
| --- | ---: |
| `audit_records.csv` | 640 |
| `audit_findings.csv` | 2 |
| `audit_scenario.csv` | 1 |
| `plans.csv` | 120 |
| `units.csv` | 3643 |
| `orders.csv` | 600 |
| `devices.csv` | 420 |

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

每条线 60 个十分钟窗口，结束时刻从 2026-05-29 06:10 至 2026-05-29 16:00。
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
