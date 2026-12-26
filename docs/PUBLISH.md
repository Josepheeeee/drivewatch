# 完整班次的本地 CSV 交接

[交接工具](../scripts/publish_shift.py)把一个已结束班次的 CSV 和同日账本复制到独立目录，逐窗回放并核对账本，校验通过后再发布。它只处理已经落到本地的文件，使用 macOS 或 Linux 的文件锁与同一文件系统内的重命名。没有数据库采集、实时流接入、自动切换服务或外发邮件操作。线上使用前仍需确认数据授权、交付方身份、文件权限与留存期限。

## 交付内容

输入目录根部放[监控四表](MONITOR_INPUT.md)，子目录 `ledger/` 放[账本六表](LEDGER.md)。可选的转检表放在输入目录根部。只复制下列文件，交付目录里的其他文件不参与发布。输入文件和账本子目录不能是符号链接。

```text
incoming/
├── plans.csv
├── units.csv
├── orders.csv
├── devices.csv
├── referrals.csv         可选
└── ledger/
    ├── budget.csv
    ├── expenses.csv
    ├── rates.csv
    ├── jobs.csv
    ├── postings.csv
    └── pending.csv
```

接收方应取得交付方独立提供的整批 SHA-256 摘要。工具按每个文件的完整字节计算 SHA-256，将相对文件名与摘要组成键值表，按键排序、紧凑序列化为 JSON，再求整批 SHA-256。换行、BOM 或转检表有无的差异都会改变版本。省略 `--expected` 仍会检查复制前后的文件和业务内容，但无法发现交付前已漏掉的任意一条明细。摘要本身也不能证明交付者身份。

## 用合成样本跑一次

从工程根目录运行。下面把 [demo-data](../demo-data/) 的四表与[大账本](COSTS_LARGE.md)组合为一个新交接目录，所有输出都留在新建的临时目录。演示中交付方与接收方在同一台电脑。

```sh
base=$(mktemp -d)
source_dir="$base/incoming"
target="$base/published"
mkdir -p "$source_dir/ledger"
cp demo-data/plans.csv demo-data/units.csv demo-data/orders.csv demo-data/devices.csv "$source_dir/"
cp data/large-ledger/*.csv "$source_dir/ledger/"
cp data/large-referrals.csv "$source_dir/referrals.csv"

expected=$(.venv/bin/python scripts/publish_shift.py digest "$source_dir")
.venv/bin/python scripts/publish_shift.py publish "$source_dir" "$target" --expected "$expected"
.venv/bin/python scripts/publish_shift.py verify "$target" --expected "$expected"
```

本次交接得到 `421ba48b7b7d3c8026c024ec694ad8e97e167e487855d16d09bdd1601e04e038`。服务读取这套 CSV 的 `dataset_id` 为 `a156e017335b97bedf85`。前者用于识别交接文件，后者由[日报模块](../src/processlab/report.py)按应用的数据源规则生成，用来隔离复核结论。

| 校验环节 | 样本结果 | 拒绝发布的情形 |
| --- | --- | --- |
| 班次完整性 | 2026 年 5 月 29 日，L01、L02 各 60 个十分钟窗口，从 06:10 到 16:00 | 缺表、时间错位、跨日、同键数据冲突、缺完检或抽检分母、漏任一线别窗口 |
| 看板回放 | 从 08:00 到 16:00 共 49 帧，合计完检 2,957 块，其中 87 块不良 | 任一帧与明细的计划、完检或不良数不一致，五项指标缺失或历史不足 12 点 |
| 账本与转检 | 2,748 张工单、2,746 条已入账记录、2 条转检 | 账本截至日与监控日不同、控制数不符、复算相差一分、转检找不到相应异常或盘号 |
| 日报与复核 | 在独立内存数据库生成首尾日报，首帧 9 项待复核 | 季度日累计与总账不符、转检关系不合法、核验期间数据更换 |

第 −11 至 −1 帧为预热历史，不计入 49 帧的完检合计。订单表允许某一窗口没有待办。账本允许本季度开始至监控日之间的分录，按各自作业日和有效费率核算。待审凭证可以形成疑点，已入账金额不符会阻止交接。

## 固定版本启动与回退

成功后，`target/versions/<整批摘要>/` 内保存 CSV 和 `manifest.json`。`CURRENT` 是一份只含完整版本号的文本文件。交接程序在目标目录下暂存文件，锁定同一目录的发布操作。先把校验通过的整个目录重命名为版本目录，复查内容后才用 `os.replace` 更新 `CURRENT`。重复交付相同内容会重新核验并复用目录，返回 `reused=true`。源文件变化、校验失败或指针替换失败时，上次版本仍保留。若恰好在目录改名与指针替换之间中断，可能留下尚未启用的完整版本，重试可复用。

已运行的服务继续读取启动时指定的固定目录。若需要单独启动一套本机演示，可在上述命令成功后运行以下命令，用已核对的摘要锁定版本，另用独立端口和数据库。没有提供转检表时显式清空对应变量，避免继承上一个班次的路径。

```sh
version="$target/versions/$expected"
referrals=""
if test -f "$version/referrals.csv"; then
  referrals="$version/referrals.csv"
fi
.venv/bin/python scripts/publish_shift.py verify "$target" --expected "$expected" &&
DRIVEWATCH_MONITOR_DIR="$version" \
DRIVEWATCH_LEDGER_DIR="$version/ledger" \
DRIVEWATCH_REFERRALS="$referrals" \
PROCESS_DB="$base/check.sqlite3" PROCESS_PORT=8732 PROCESS_WATCH_SECONDS=0 \
PROCESS_OPEN=0 bash start.command
```

保留原交付目录与其独立摘要即可回退。用原目录和原摘要再次执行 `publish`、`verify`，核对后为下次启动指定旧版本的固定路径。工具不会自动改写已运行进程的环境，也不会删除旧目录。发布目录应由交接方管理，服务进程仅需读权限。发布流程不能阻止拥有写权限的人直接修改已发布文件。

[交接测试](../tests/test_publish_shift.py)覆盖同内容重发、无转检表、缺表、缺窗口、跨日、差一分、末帧无效转检、复制中变更、版本损坏以及指针替换中断。测试用独立 SQLite 先记录一条复核，再发布新版本，确认旧服务继续读取原批次，切换后旧复核不能写入新批次。

```sh
.venv/bin/python -m pytest -q tests/test_publish_shift.py
```
