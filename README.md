<p align="center">
  <img src="docs/drivewatch.svg" width="100%" alt="DriveWatch · 硬盘制造工艺监控与拆检成本审计">
</p>

<p align="center">
  <strong>从一次产线预警，追到一笔拆检费用。</strong><br>
  监控 Agent 查异常，审计 Agent 查凭证。工艺、费用与复核结果汇入同一份晨会日报。
</p>

<p align="center">
  <a href="#快速启动">快速启动</a>　·　
  <a href="#晨会演示">晨会演示</a>　·　
  <a href="#技术架构">技术架构</a>　·　
  <a href="#复现与验收">复现与验收</a>　·　
  <a href="https://github.com/Josepheeeee/drivewatch/actions/workflows/ci.yml">持续集成</a>　·　
  <a href="docs/DriveWatch-试点日报.pdf">日报 PDF ↗</a>
</p>

![产线运行总览，双线不良率、季度预算和待复核事项](docs/overview.png)

<details>
<summary>更多界面 · 深色总览、手机布局和完整日报</summary>

<table>
  <tr><th width="80%">晨会投屏 · 深色模式</th><th width="20%">手机浏览</th></tr>
  <tr>
    <td valign="top"><a href="docs/overview-night.png"><img src="docs/overview-night.png" width="100%" alt="深色总览"></a></td>
    <td valign="top"><a href="docs/overview-mobile.png"><img src="docs/overview-mobile.png" width="100%" alt="手机上的趋势与预算"></a></td>
  </tr>
</table>

点击右上角月亮或太阳切换主题。浏览器会记住选择，打印始终使用白底。手机端点右上角菜单进入日报。

[查看完整晨会日报](docs/morning-report.png) · [工艺监控](docs/monitor.png) · [模拟收件箱](docs/mail.png)

</details>

**早上 08:00，L01 的不良率升至 16.67%。** 哪块盘已经转检？同一笔 37.84 元的费用为什么出现两次？如果剩余 320 块按新价拆检，季度预算还够吗？

DriveWatch 通过转检单连接工艺记录与总账。每个问题都可以从图表查回原始记录，复核人员可以保存依据、重算方案、导出日报。试点样例包含 **168,910 条完检记录**和 **2,748 张拆检工单**，全部为合成数据。可在本机离线回放，邮件留在本地。

## 快速启动

在 macOS 或 Linux 上准备好 Bash、Python 3.12、Node.js 22 和 npm。首次启动需要联网安装依赖，无需模型密钥。

```bash
git clone https://github.com/Josepheeeee/drivewatch.git
cd drivewatch
bash launch.command
```

启动脚本会创建 `.venv`，按锁文件安装依赖，并在首次运行时用 Vite 构建前端。打开[运行总览](http://127.0.0.1:8731/#overview)，按 `Ctrl+C` 停止服务。端口被占用时可运行 `PROCESS_PORT=8732 bash launch.command`，再访问 [8732 端口](http://127.0.0.1:8732/#overview)。

<details>
<summary>选择数据集 · 晨会演示用试点账本，34 题回归用基线账本</summary>

| 默认配置 | 试点账本 | 基线账本 |
| --- | ---: | ---: |
| 启动命令 | `bash launch.command` | `bash start.command` |
| 独立数据库 | `.runtime/shift.sqlite3` | `.runtime/demo.sqlite3` |
| 已入账盘数（去重） | 2,650 | 640 |
| 季度预算 | 156,000 元 | 100,000 元 |
| 已支出 | 142,112.73 元 | 86,600 元 |
| 可用余额 | 13,887.27 元 | 13,400 元 |
| 剩余 320 块按 45 元/块试算 | 超支 512.73 元 | 超支 1,000 元 |
| 按各自原价试算 | 40.27 元/块，结余 1,000.87 元 | 40 元/块，结余 600 元 |

两套账本共用同一组监控和历史质量样例，默认都监听本机 8731 端口。切换时先停止原服务，清除自定义输入和数据库环境变量。基线数据可对照[固定题集](eval/README.md)、[示例 PDF](docs/DriveWatch-综合日报示例.pdf) 和 [Excel 工作簿](docs/DriveWatch-综合日报示例.xlsx)。

</details>

## 晨会演示

用默认试点账本打开[运行总览](http://127.0.0.1:8731/#overview)。首次启动停在 2026 年 5 月 29 日 08:00，已推进过回放时可在页底点击「重置模拟」。此时有 **9 项待处理**，其中 3 项是工艺预警，6 项是审计疑点。

### 1. 哪条线需要先查？

总览的「产线趋势」可以切换不良率、设备利用率、超时工单、抽检均价和完成率。点击「核对明细」进入对应产线。工艺预警与审计疑点分列在「待复核事项」里，已复核的事项会从队列移除。只要指标仍然超限，顶部预警数就会保留。

![工艺监控与原始记录入口](docs/monitor.png)

在[工艺监控](http://127.0.0.1:8731/#monitor)选择全部产线，点右上角「监控 Agent」，问「比较 L01 和 L02 的不良率」。

| 产线 | 不良盘 / 完检盘 | 不良率 | 5% 预警线 |
| --- | ---: | ---: | --- |
| L01 | 6 / 36 | **16.67%** | 超限 |
| L02 | 1 / 28 | 3.57% | 未超限 |
| 合计 | 7 / 64 | 10.94% | 仅作汇总，按单线预警 |

L01 比 L02 高 **13.10 个百分点**。先查 L01 的转检记录。要了解当天表现与过往批次的差别，可在[历史质量](http://127.0.0.1:8731/#history)切换产线与日期范围，按批次查看设备、工序和盘号。

历史库覆盖 4 月 1 日至 5 月 28 日的 58 个白班。共完检 168,910 块，发现 3,448 块不良，不良率为 2.04%。选择「最近 14 天」和 L02，在批次 `B260522-L02-23` 点击「逐盘查看」，能看到 98 块中的 19 块不良盘。取消「仅显示不良盘」可核对其余 79 块。

![历史质量页面按产线和日期筛选批次，并展示逐盘检查结果](docs/history.png)

### 2. 转检费用是否重复？剩余 320 块能否按新价完成？

在[成本审计](http://127.0.0.1:8731/#audit)点右上角「审计 Agent」，问「请比较 HD-3588 和 HD-3627 的费用和凭证」。从 L01 的源记录 `SIM-L01-05290740-D07`，可以查到工单 `JC-7588`、盘号 `HD-3588` 和凭证 `GL-7588`。

| 转检工单 | 已入账凭证 | 待复核证据 |
| --- | --- | --- |
| L01 · JC-7588 · HD-3588 | GL-7588 · 37.84 元 | 人工 17.41 元、材料 13.93 元、设备 6.50 元。待导入记录 IMP-871 与这张工单同额，需确认是否重复 |
| L02 · JC-7627 · HD-3627 | GL-7627 · 36.54 元 | MAT-872 引用旧材料价 13.08 元，低于作业日有效价 13.93 元，差 0.85 元 |

两项疑点都不追加支出。当前可用 **13,887.27 元**，按 45 元/块完成 320 块需要 14,400 元，预计超支 **512.73 元**。

| 方案 | 季末预计支出 | 与 156,000 元预算相比 |
| --- | ---: | ---: |
| 原价 40.27 元 × 320 块 | 154,999.13 元 | 结余 1,000.87 元 |
| 新价 45.00 元 × 320 块 | 156,512.73 元 | 超支 512.73 元 |
| 保留数量，单价降至 43.39 元 | 155,997.53 元 | 结余 2.47 元 |
| 保留新价，数量减至 308 块 | 155,972.73 元 | 结余 27.27 元 |

调价使预计支出增加 **1,513.60 元**。在没有其他新增支出的前提下，保留 320 块的单价上限为 **43.39 元**，再加一分钱就超支 0.73 元。

点击「核对 2 张工单」。在右侧账单点击盘号，已入账的盘会定位到费用明细，未入账或缺少原工单的记录会展开核查依据。仅当这两张未入账工单在 320 块计划之外时，才需另预留 108.91 元。此时新价方案超支 621.64 元，单价上限降至 43.05 元。

![成本审计页面对比单价方案、剩余预算及两张未入账工单的预留金额](docs/cost-pilot.png)

### 3. 怎样把复核依据交给下一班？

在[晨会日报](http://127.0.0.1:8731/#report)打开 `IMP-871` 的「复核」，将状态设为「待补证」，写下依据并保存。

> 已核对 GL-7588，金额同为 37.84 元，请补充返工审批或确认是否重复导入。

保存后日报生成新版本，旧版可按编号回查。并发提交过期版本会收到 HTTP 409，复核人员需先查看最新记录。复核只更新处理记录，账本金额保持不变。

<table>
  <tr>
    <th width="31%">审计 Agent · 工具证据</th>
    <th width="69%">综合日报 · 人工复核</th>
  </tr>
  <tr>
    <td valign="top"><a href="docs/agent-evidence.png"><img src="docs/agent-evidence.png" width="100%" alt="审计 Agent 对比两块盘的费用、总账凭证和待核记录"></a></td>
    <td valign="top"><a href="docs/daily-review.png"><img src="docs/daily-review.png" width="100%" alt="在综合日报中为 IMP-871 填写待补证的复核依据"></a></td>
  </tr>
</table>

[完整日报](docs/morning-report.png)支持下载 CSV、Excel，或用浏览器打印 A4 PDF。试点样例的第一页展示产线和预算，第二页列出复核事项，Excel 提供六张工作表。查看样例 [试点日报 PDF](docs/DriveWatch-试点日报.pdf) · [Excel 工作簿](docs/DriveWatch-试点日报.xlsx)。

回到监控页，连续推进两个 10 分钟窗口。点击右上角铃铛，在[模拟收件箱](http://127.0.0.1:8731/#mail)核对通知数量。08:00 有 3 封工艺预警和 1 封预算通知，08:10 持续预警不重发，08:20 新增 1 封恢复通知，共 5 封。邮件只保存在本机。

## 技术架构

打开[系统架构](http://127.0.0.1:8731/#architecture)，切换「看业务」与「看技术」，按四个步骤查看数据来源、转检关联、工具调用和交付结果。也可直接查看[技术视图](docs/technical.png)。

![系统架构业务视图展示监控和账本两路输入如何通过转检记录关联](docs/architecture.png)

| 模块 | 实现与数据边界 |
| --- | --- |
| Web 与服务 | React、Vite、ECharts 展示趋势与明细。FastAPI 和 Uvicorn 提供接口，SQLite 使用 WAL 保存回放进度、复核记录和日报版本 |
| [双 Agent](src/react_agent/graph.py) | 两张只读 LangGraph 图分别开放 4 个监控工具、5 个审计工具。默认按离线规则选择工具，金额计算和预警判定由业务代码执行 |
| [图像追溯](src/processlab/image_trace.py) | 按盘号和日期核对合成图像索引，补查日期偏移、序列号变体和近似关键词，保留缺失项，支持 JSON 与 CSV 导出 |
| [MCP 服务](src/processlab/mcp_server.py) | 通过 stdio 或 HTTP JSON-RPC 调用同一组 9 个只读工具。按账号限定角色，逐项校验参数 |
| [历史质量](docs/HISTORY.md) | 4 个进程生成完检记录，写入 Zstd 压缩的 Parquet 文件，DuckDB 按条件查询。历史完检量与当班拆检费用分开统计 |
| [当班监控](docs/MONITOR_INPUT.md) | 08:00 至 16:00 共 49 个时间点，每 10 分钟推进一次，可查看 5 项指标最近 12 个窗口的趋势。可接入计划、完检、设备和工单四张表，抽检估价单列 |
| [季度账本](docs/COSTS_LARGE.md) | 3 个进程生成 2,748 张工单，其中 96 张为获批返工单。2,746 笔入账对应 2,650 块独立硬盘。按作业日选费率，按入账日累计支出 |
| [数据发布](docs/PUBLISH.md)与交付 | 发布前校验四张监控表、六张账表和可选的[转检表](data/large-referrals.csv)。复算差一分钱即阻止发布。切换来源时若未提供映射，不沿用样例关联。XlsxWriter 生成日报工作簿 |

**为什么区分作业日和入账日？** 试点账本中有 806 笔延后入账。若改用入账日费率，[独立复算](docs/reconciliation.json)显示有 53 笔金额会变化，合计多计 67.09 元。

### 从 Fail 记录追到图像

在工艺监控问答中输入「查图 SIM-L01-05290740-D07」「补回 HD-0002 的截图」或「按故障码 E02 查图」。也可用 `trace images for HD-0001`。监控工具最多预览 16 项，审计接口返回完整明细。

| 示例请求 | 如何核对 |
| --- | --- |
| `GET /api/images/trace` | 默认核对 110 项合成请求，106 项精确命中、3 项补回、1 项仍缺失 |
| `GET /api/images/trace?drive_id=HD-0002&date_window_days=1` | 比较请求日 2026-04-01 和采集日 2026-04-02。将窗口改为 0，此项变为缺失 |
| `GET /api/images/trace?keyword=scrtch&format=csv` | 按近似文件名词元补查 scratch，逐行核对文件名、故障码、匹配阶段、置信分和依据 |

`generate_archive()` 在内存中生成标记为 `synthetic: true` 的文件索引，覆盖合成回放中的不良盘和示例盘号。它不读取外部相机文件，也不生成图片二进制。指定盘号时按独立的请求清单取日期，仅给关键词时按档案采集日检索。自定义一批盘号和日期可直接调用 Python 函数。

```python
from processlab.image_trace import audit_csv, trace_images

audit = trace_images(pairs=[("HD-0001", "2026-04-01"), ("SN-HD-02", "2026-04-01")])
print(audit["exact_hits"], audit["fuzzy_recovered"], audit["still_missing"])
print(audit_csv(audit))
```

精确匹配优先。未命中时只在规范化盘号相同且日期偏差不超过窗口的候选中补查。窗口为 0 至 31 天，默认前后 1 天。相似词元的最低得分为 0.8，数字不同的故障码不会相互补回。`confidence` 用于确定候选排序，尚未用真实样本校准。结果保留原请求和匹配到的盘号、日期，`missing` 只表示找不到对应图像。

### MCP 只读接入

在仓库根目录启动 stdio 服务。Windows PowerShell 用以下命令，macOS 和 Linux 可用 `PYTHONPATH=src .venv/bin/python -m processlab.mcp_server --role all`。

```powershell
$env:PYTHONPATH = '.;src'
$env:PYTHONUTF8 = '1'
.venv\Scripts\python.exe -m processlab.mcp_server --role monitor
```

`--role monitor` 开放 4 项监控查询，`--role audit` 开放 5 项费用查询，默认 `all` 开放两组。每行发送一条 UTF-8 JSON-RPC 2.0 消息。下例可用于握手、列举工具和查图。

```jsonl
{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"qa","version":"1"}}}
{"jsonrpc":"2.0","method":"notifications/initialized"}
{"jsonrpc":"2.0","id":2,"method":"tools/list"}
{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"trace_drive_images","arguments":{"drive_id":"HD-0002"}}}
{"jsonrpc":"2.0","id":4,"method":"ping"}
```

正在运行的 FastAPI 服务另提供无状态 `POST /api/mcp`，每次请求发送上面的一条消息，最大 64 KiB。普通响应返回 HTTP 200，通知返回 204。该接口仅提供 JSON-RPC POST，没有 SSE 会话。需要标准客户端传输时使用 stdio。HTTP 监控查询读取当前回放窗口，尚未初始化时与 stdio 一样从第 0 帧开始。审计使用当前账本的默认单价和 320 块计划量。角色由[认证中间件](docs/ACCESS.md)确定，不能用请求参数提升权限。

## 复现与验收

完成首次启动后，停止服务，在项目根目录运行以下命令。每次评测写入单独的时间戳目录。

```bash
.venv/bin/python -m pytest -q
(cd web && npm ci --ignore-scripts && node --test tests/*.test.mjs && npm run build)
.venv/bin/python scripts/reconcile_pilot.py

out=".runtime/eval-$(date +%Y%m%d-%H%M%S)"
.venv/bin/python eval/harness.py run --out "$out"
.venv/bin/python eval/harness.py compare eval/baseline "$out"
```

| 检查 | 可复核结果 |
| --- | --- |
| [Ubuntu 持续集成](https://github.com/Josepheeeee/drivewatch/actions/workflows/ci.yml) | 执行前端测试与构建、Chrome 晨会流程、284 项 Python 测试、离线回归、Docker Compose 与 Nginx HTTPS 联调。使用临时证书验证角色与同源写入 |
| [离线问答回归](eval/comparison.txt) | 基线账本的 34 道已知单轮题从 22 题通过提升到 34 题通过。覆盖查询范围、金额方向、证据和拒答，仅用于离线规则回归 |
| [账本独立复算](docs/reconciliation.json) | 从原始表核对费用分项、延迟入账、转检凭证、预算上限和额外预留 |
| [本机读请求对照](docs/BENCH.md) | 历史两轮混合读取的 P95 从 408.443 ms 降至 18.763 ms |
| [缓存与读写消融](docs/BENCH.md) | 运行 `scripts/bench_reads.py --ablation`，对同一看板比较禁用响应缓存、预热和并发复核写入三种工况 |
| [v3 单独测量](docs/bench-v3.json) | 8 个本机客户端预热后发出 80 次混合 GET，P95 为 17.104 ms，0 次错误。总时长仅 0.1305 秒，不能据此推算持续吞吐量 |

[持续集成配置](.github/workflows/ci.yml) · [完整班次测试](tests/test_full_shift.py) · [评测说明](eval/README.md)

<details>
<summary>浏览器验收 · 使用 Chrome 复跑晨会流程</summary>

需预装 Google Chrome。脚本使用临时数据库和独立的本机服务，不会改动正在使用的演示库。

```bash
(cd web && npm ci --ignore-scripts && npm run build)
node web/tests/pilot.cjs
```

[验收脚本](web/tests/pilot.cjs)覆盖 1440、1120、390 像素三种视口宽度，检查主题记忆、移动端导航、预警跳转、双线问答、费用凭证、批次明细、预算试算、日报换版、工作簿导出和通知去重。10:40 窗口额外校验 2 / 64 的舍入结果，总览、监控和日报均显示 3.12%。

</details>

## 部署与运维

项目使用合成数据，面向单机试点。默认服务只监听本机，未接入工厂生产库、财务系统或外部邮箱。每个 SQLite 数据库使用一个应用实例、一个 Uvicorn 工作进程和一个回放时钟。

<details>
<summary>回放时钟与本机邮件导出</summary>

默认手动推进。监控页开启自动回放后约每 5 秒推进一个窗口，离开该页即停止。需要在浏览器关闭后继续运行时，先停止原服务，再启用后台时钟。

```bash
PROCESS_WATCH_SECONDS=600 bash launch.command
```

将 `600` 改为 `5` 可加速回放。后台模式从数据库保存的位置继续，禁用手动推进和重置，并在数据库同级的 `mail/` 目录生成邮件。手动模式下先打开一次看板，再在另一终端执行导出。

```bash
PYTHONPATH=src .venv/bin/python -m processlab.mail_delivery --db .runtime/shift.sqlite3 --out .runtime/mail
```

</details>

<details>
<summary>可选本机模型与试点账本授权</summary>

配置 `PROCESS_MODEL` 后，模型只参与工具选择。端点限于回环地址，业务事实取自工具原文。试点或自定义账本、监控目录、转检表默认禁用模型。只有确认本机模型可以接收问题与工具结果后，才将 `PROCESS_ALLOW_EXTERNAL_MODEL` 设为 `1`、`true` 或 `yes`（忽略首尾空格和大小写）。工具失败、超限或证据范围不符时，用相同参数回退到离线规则。

```bash
PROCESS_MODEL='本机模型名' PROCESS_MODEL_URL='http://127.0.0.1:11434/v1' bash start.command
PROCESS_MODEL='本机模型名' PROCESS_ALLOW_EXTERNAL_MODEL=1 bash launch.command
```

</details>

<details>
<summary>受控访问、权限与容器部署</summary>

[Compose 配置](deploy/compose.yaml)通过 Nginx 在 `127.0.0.1:8443` 提供 HTTPS，使用 HTTP Basic 个人账号区分查看者（viewer）、复核者（reviewer）和操作员（operator）。复核记录保留账号与请求编号。Ubuntu CI 使用临时凭据完成容器联调。部署前请按[部署说明](docs/DEPLOY.md)检查证书、挂载权限和反向代理。

</details>

## 文档导航

| 主题 | 文档 |
| --- | --- |
| 系统与数据来源 | [全流程与技术栈](docs/全流程与技术栈.md) · [业务来源与边界](docs/UPSTREAM.md) |
| 工艺与质量 | [历史数据生成](docs/HISTORY.md) · [监控输入约定](docs/MONITOR_INPUT.md) · [数据发布](docs/PUBLISH.md) |
| 费用与预算 | [试点账本](docs/COSTS_LARGE.md) · [基线账本](docs/LEDGER.md) · [逐日对账](docs/ANALYTICS.md) |
| 运维 | [邮件与重试](docs/MAIL.md) · [访问控制](docs/ACCESS.md) · [容器部署](docs/DEPLOY.md) · [备份与恢复](docs/BACKUP.md) |
| 许可 | [项目许可证](LICENSE) · [前端第三方许可](docs/frontend-licenses/) |
