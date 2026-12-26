# DriveWatch 单轮离线对照

本套件检验人工选定的 34 个业务问题。监控和预算各 17 题，包含已知失败和普通场景，中文为主。每道题运行一次，不继承历史对话。题库公开，开发者可见，不能据此推断真实模型能力、线上正确率或生产收益。

## 重跑

从项目根目录运行，输出目录需为新目录。比较两个版本时使用同一 Python 环境。脚本关闭模型和追踪，移除监控与审计输入环境变量，仅使用合成数据。只对可信的 DriveWatch 历史源码压缩包使用 `--archive`，该选项会在临时目录中执行其中的 Python 模块。

```sh
.venv/bin/python eval/harness.py run --out .runtime/eval-current
.venv/bin/python eval/harness.py compare eval/baseline .runtime/eval-current
.venv/bin/python -m pytest -q tests/test_harness.py
```

如持有首版 `DriveWatch-Engineering.zip`，也可独立重建基线。原包 SHA-256 见 [manifest.json](baseline/manifest.json)。

```sh
.venv/bin/python eval/harness.py run --archive "/path/to/DriveWatch-Engineering.zip" --out .runtime/eval-original
.venv/bin/python eval/harness.py compare .runtime/eval-original .runtime/eval-current
```

`discovery/` 保存首次问题定位记录与当时的评分器快照。随后加入本地输入隔离及报告一致性校验，使用同一 34 题重跑原包，结果作为正式 [baseline](baseline/summary.json)。两次均有 22 题通过，首次诊断不重复计入样本。

## 评分

[题表](cases.json) 固定角色、问题、显式输入与预期事实。调用真实 `investigate`，将每条响应、工具轨迹、耗时及逐项断言写入 `results.jsonl`。未给定页面参数时使用 08:00、全线、每盘 45 元、剩余 320 块。显式题面与页面冲突时，要求本次查询使用题面值，不更改下一题。

| 维度 | 检查方式 |
|---|---|
| 总体通过 | 本题全部断言通过，异常仍计入分母 |
| 范围及实体 | 产线、时间、盘号、工单、告警或凭证对应所查对象，汇总时使用同窗口数量 |
| 费用方向 | 同时核对预计结余或超支及金额，另核对季末总支出。账面剩余不能替代季末结余 |
| 证据 | 可回答的题分别核对答复和工具证据。工具调用顺序不参与评分 |
| 拒答 | 无档案、无该日数据、越界金额或数量须明确拒绝，不能同时给出正常判断或默认情景 |
| 延迟 | 单机顺序运行时间，取第 33 个有序观测作为 34 题 P95，含工具和图执行，无外部推理 |

例如两线不良率按 6/36 与 1/28 计算，差约 13.10 个百分点，容许末位 0.01 个百分点的舍入误差。预算方向按 100,000 元减已用 86,600 元再减预计费用计算。320 块单价 41.87 元时结余 1.60 元，41.88 元时超支 1.60 元。数值由合成快照和独立算式确定。

比较时检查题目、评分器、执行环境、题目完整性和逐题输入，并重新计算评分。源码指纹覆盖 Python 业务代码及候选版默认账本 CSV。报告按题列出修复和回退。固定格式的字段匹配仍可能误判自由改写，未覆盖多轮对话、同步数据源、实际发信或真人标注。
