# 成本账本输入规则与原始基线

DriveWatch 是非官方的独立个人工程。所有业务记录完全合成，编号、日期、工时、价目、费用、审批号和预算均为演示设定。模块只读入 CSV 并计算结果，不向财务系统写入分录。监控看板中的抽检费用来自另一组数据，不能加到这里。

两套账共用下文的六表规则。未设置其他输入时，`bash start.command` 使用[原始基线](../data/ledger/)，季度预算 100,000 元。`bash launch.command` 使用[试点大账本](COSTS_LARGE.md)，季度预算 156,000 元，并选用对应的转检表。

## 复算原始基线

在项目根目录运行下面的命令。显式传入路径可避免受到本机环境变量影响。

```sh
PYTHONPATH=src .venv/bin/python - <<'PY'
from processlab.audit import audit_report
from processlab.ledger import load_ledger, cost

folder = "data/ledger"
ledger = load_ledger(folder)
report = audit_report(45, 320, ledger_dir=folder)
print({k: report[k] for k in ("booked", "spent", "balance", "forecast", "headroom")})
for finding in report["findings"]:
    doc = ledger.pending[finding["id"]]
    job = ledger.jobs.get(doc["job"])
    print(finding["id"], finding["reason"])
    if job:
        rate = ledger.rate(job["date"])
        posted = ledger.postings.get(job["job"])
        print(job, rate["version"], cost(job, rate), posted)
PY
```

按 2026 年第二自然季度、截至 5 月 29 日演示。640 个已入账独立盘号合计 25,600 元，其中人工 11,520 元、材料 8,960 元、设备 5,120 元。加上其他支出 61,000 元后，部门已支出 86,600 元，10 万元预算还余 13,400 元。

| 凭证 | 可复核证据 | 核算结果 |
| --- | --- | --- |
| IMP-071 | 工单 JC-0640，原分录 GL-0640。人工 16 分钟、设备 7 分钟、材料 1 套 | 人工 19.20 元、设备 5.60 元、材料 14 元。待审费用与已入账的 38.80 元相同，提示核查是否重复 |
| MAT-028 | 工单 JC-0639。按作业日命中 PR-02，待核单价与前版 PR-01 一致 | 每套 13 元与应计 14 元相差 1 元。仅提示核价，保留已入账金额 |

原计划每块盘按人工 15 分钟、设备 10 分钟、材料 1 套计价，合计 40 元。只把未来每套材料调整为 19 元，单盘变成 45 元。若剩余 320 块，季末预测从 99,400 元升至 101,000 元，预计超预算 1,000 元。假设没有其他新增支出，按 45 元最多拆 297 块。若保留 320 块，单盘均价上限为 41.87 元，按整分向下取整。

## 替换输入

复制 [data/ledger](../data/ledger/) 到单独目录，保留六张表的文件名及列顺序。准备完整快照后再切换路径。请只用合成数据。程序校验表结构和金额关系，无法从数值判断记录是否来自真实业务。

- 在 Python 中可用 `load_ledger(folder)` 校验一份快照。用 `audit_report(price, remaining, ledger_dir=folder)` 直接试算该目录。
- 不传路径时读取进程环境变量 `DRIVEWATCH_LEDGER_DIR`。未设置时默认读取项目根目录下的 `data/ledger`。使用自定义账本时请设置该变量并执行 `bash start.command`。若需要转检关联，同时设置配套的 `DRIVEWATCH_REFERRALS`。看板请求会核验输入版本，命中缓存时可直接返回已发布的结果。请按[交接手册](PUBLISH.md)发布完整快照，避免逐个覆盖在用文件。
- 当 `DRIVEWATCH_LEDGER_DIR` 或 `DRIVEWATCH_MONITOR_DIR` 已设置时，`scripts/export_demo.py` 会拒绝导出。此脚本用于导出原始基线。`demo-data/` 下三张审计表是计算结果，不能替代六张账本输入。四张监控表的用法见[监控输入说明](MONITOR_INPUT.md)。
- 每份快照仅覆盖一个部门、一个自然季度、一个币种。日期采用本地业务日，格式为 `YYYY-MM-DD`。作业、总账、待审和其他支出的日期必须落在季度首日至 `as_of` 当日，含两端。历史价表允许跨季度。跨季度作业或冲销未实现，应在上游按核准的口径分期。

## 六张输入表

CSV 采用 UTF-8，可带 BOM。表头及列顺序见下表。字段名以 `_fen` 结尾的金额单位为人民币分。数值使用 1–12 位非负十进制整数，不接受小数、千分位或空值。除实耗分钟数、实耗套数和 `pending_count` 外，数值必须为正。编号以英文字母或数字开头，允许字母、数字、下划线、点、连字符，最长 64 个字符，区分大小写。

| 文件 | 字段与含义 |
| --- | --- |
| [budget.csv](../data/ledger/budget.csv) | `department,as_of,budget_fen,plan_labor_minutes,plan_equipment_minutes,job_count,posting_count,expense_count,rate_count,pending_count`。一行记录部门、测算日、目标额度、计划单盘工时和机时，以及五张表分别应有的去重记录数 |
| [rates.csv](../data/ledger/rates.csv) | `version,start,end,labor_hour_fen,equipment_hour_fen,kit_fen`。版本号、起止日期、每小时人工和设备费、每套材料费。开始日生效，结束日失效，版本区间不能重叠 |
| [jobs.csv](../data/ledger/jobs.csv) | `job,drive,date,line,labor_minutes,equipment_minutes,kits,rework_of,approval`。工单、盘号、作业日、产线、工时分钟、设备分钟、材料套数、原工单号、返工审批号。首次工单最后两列须留空。至少有一项实际消耗大于零 |
| [postings.csv](../data/ledger/postings.csv) | `ref,job,date,amount_fen`。已审定凭证号、工单、入账日和实际总额。一张工单最多一笔总额，入账日不得早于作业日 |
| [expenses.csv](../data/ledger/expenses.csv) | `ref,date,amount_fen`。部门其他已入账支出的凭证号、日期和金额。这里排除已列入拆检总账的费用 |
| [pending.csv](../data/ledger/pending.csv) | `ref,job,drive,date,kind,amount_fen`。待审凭证号、工单、盘号、凭证日期、类型和金额。`charge` 填整单待核费用，`quote` 填每套材料的待核单价 |

每张表按首列标识去重，同号同内容仅计一次，同号不同内容拒绝。三张凭证表之间的 `ref` 不得重号。快照在去重后核对五项控制数量，防止漏行后仍然出具余额。控制数应取自数据交接清单。仅当 `pending_count=0` 时允许待审表只有表头，其余表至少一条有效记录。暂不支持期初无工单、未发生任何其他支出或全季无已入账工单的空账本。单个工单、单条产线和已超支的负余额都支持。

## 复核规则与输出

1. 以作业日选取有效费率。每项小时费率乘实际分钟数除以 60，人工费和设备费分别四舍五入到分。材料费按套数乘单价计算。已入账金额必须与三项之和相等，有差额时停止报告。账本加载器提供凭证、工单、价格版本、实际及应计金额。受控 HTTP 接口仅返回简要错误，具体依据须在受保护环境中复核。
2. 同一盘号只允许一张首次工单。返工需另立工单，关联同盘、已入账、作业日期不晚于返工的首次工单，且使用独立审批号。这里仅验证关联完整性，审批真实性仍需人工确认。已过账返工按盘合并，保留首次作业的日期和产线，`job` 用斜线列出关联工单。单盘的总费用与总分钟数包括已过账返工，已入账盘数只计一次。
3. 每张工单须有总账或待审费用记录。未过账新工单只有待审费用时，不从账面余额扣除，也不计入已入账盘数。同金额的不同工单可同时存在。待审费用按日期和凭证号排序，对同工单优先比对总账，再比对首张待审费用。金额相同提示可能重复，金额不同报告冲突。首次未过账费用仍与核算价核对。
4. 待审报价按对应工单作业日比价。相同则不报差异，命中较早版本只提示可能沿用旧价，其他偏差仍会报出。未知工单的待审凭证也会列为待核项。已入账凭证关联未知工单、已知工单盘号不匹配、缺表、缺价、日期越界或数量不符都会抛出 `ValueError` 并停止测算。
5. 主预测为已入账支出加上剩余计划，不另外预留未入账金额或其他支出。原单盘价格取测算日费率和计划用量，计划每盘使用一套材料。新单盘价格范围为 30 至 90 元，不能低于计划人工和设备费之和，剩余盘数为 0 至 1,200 的整数。已超预算时账面余额保留负值，可承担的新增数量下限为零。
6. 补充情景假设未入账工单全部在剩余计划之外。每张工单按作业日费率复算一次，单独预留后再算结余及数量、单价上限。若两者部分重合，需先排重再确定应计费用。

`load_ledger` 返回含 `budget`、`expenses`、`rates`、`jobs`、`postings`、`pending` 的对象。日期解析为 Python `date`，`postings` 以工单号为键，`pending` 以凭证号为键。调用 `ledger.rate(day)` 可查指定日价目，`cost(job, rate)` 返回三类费用的整数分。

`audit_report` 返回 JSON 兼容字典，金额统一换算为元。`completed` 为已入账独立盘数，`records` 为按盘合并的已过账明细，`breakdown` 为三类成本合计。`unposted` 列出未入账工单、预留金额和补充情景的测算结果。`findings` 仅列规则发现的差异，`id` 对应待审凭证号，`amount` 为待核金额或差额，不能直接合计为损失。无差异不表示所有凭证已入账。复核动作与成本计算分离，账本函数不会因复核而更改源凭证。

## 回归检查

```sh
.venv/bin/python -m pytest -q tests/test_ledger.py tests/test_audit.py tests/test_export.py
node --test web/tests/audit.test.mjs
```

前端测试需先安装项目已有的 Web 依赖。测试在内存中渲染组件，不启动服务。
