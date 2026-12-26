# DriveWatch 源码来源与复现范围

## 项目范围

**DriveWatch 是非官方的独立个人工程，与任何企业或上游项目均无隶属或背书关系。** 业务数据完全合成。项目演示两项制造业需求，一项是在晨会前发现产线异常，另一项是按工单核对拆检成本和部门季度预算。系统不连接生产库、企业邮箱或正式财务系统。

[试点入口](../launch.command)使用大账本和配套转检表，演示 2,746 笔入账与 156,000 元的合成预算。[原始基线入口](../start.command)在未指定自定义输入时加载小账本，演示 640 笔入账与 100,000 元预算，用于固定题集回归。“试点”指可在本机复核的演示场景。

## 上游代码与业务参考

[LangGraph ReAct Agent 历史模板](https://github.com/langchain-ai/react-agent/tree/f0b8cf200ddbdb158f6de229b0872b32196cf561)是图编排的起点，根目录保留[上游 MIT 许可](../LICENSE)。本仓库扩展了双图查询、输入校验、报告归档、人工复核、定时回放和本机邮件模拟。依赖版本见 [Python 锁文件](../requirements.lock)和 [Web 锁文件](../web/package-lock.json)。[前端第三方许可与声明](frontend-licenses/)按组件保留原文，包含 ECharts 的 NOTICE 及间接依赖的许可。

| 上游机制 | 本项目实现 |
| --- | --- |
| 消息状态与末步保护 | [state.py](../src/react_agent/state.py) 保留输入消息和图状态的组织方式 |
| StateGraph、ToolNode 和条件边 | [graph.py](../src/react_agent/graph.py) 分别编译监控图和审计图，限定可用工具，校验证据并保存调用轨迹 |
| 外部搜索工具 | [tools.py](../src/react_agent/tools.py) 改为产线概况、异常、趋势、部门预算、情景测算、容量、凭证和单盘查询 |
| 模型与调用参数 | [planner.py](../src/react_agent/planner.py) 处理离线问法，[context.py](../src/react_agent/context.py) 隔离本轮参数，[utils.py](../src/react_agent/utils.py) 将可选模型端点限制在回环地址 |

[Redash v25.1.0](https://github.com/getredash/redash/tree/v25.1.0) 提供查询和告警状态的设计参考。[ERPNext v15.60.0](https://github.com/frappe/erpnext/tree/v15.60.0) 提供[工单计费](https://github.com/frappe/erpnext/blob/v15.60.0/erpnext/manufacturing/doctype/work_order/work_order.py#L269-L280)、[工位费率](https://github.com/frappe/erpnext/blob/v15.60.0/erpnext/manufacturing/doctype/workstation/workstation.py#L88-L94)与[成本中心预算](https://github.com/frappe/erpnext/blob/v15.60.0/erpnext/accounts/doctype/budget/budget.json#L56-L185)的参考。项目没有运行这两个服务，也没有复制它们的业务代码。DriveWatch 单独计算人工和设备时长，按一个部门的自然季度控制预算。

## 可核验的交付

| 环节 | 本机可验证的行为 | 尚未覆盖 |
| --- | --- | --- |
| [监控](MONITOR_INPUT.md) | 可回放合成数据或加载四表 CSV，逐条产线判定告警、去重和恢复。服务端可按固定间隔推进 | 生产数据库实时采集、生产排班与故障流量 |
| [试点预算](COSTS_LARGE.md)、[账本规则](LEDGER.md)与[趋势](ANALYTICS.md) | 六表对账、有效期选价、返工合并、未入账隔离、DuckDB 日累计与末日金额校验 | 企业财季、跨期调整、财务审批与自动过账 |
| [综合日报](DriveWatch-试点日报.pdf) | 保存快照、复核版本和查询证据。按编号下载 CSV 或 [Excel 工作簿](DriveWatch-试点日报.xlsx)，可打印 A4 | 长期留存策略、跨系统审批 |
| [邮件](MAIL.md) | 生成本地邮件文件，用回环测试接收器检查重试与去重 | 真实员工邮件、生产送达率和跨系统事务 |
| [访问控制](ACCESS.md) | HTTPS 个人账号、三种角色、复核人及请求编号留痕，按数据版本隔离归档查询 | 企业单点登录、部门及字段级授权 |
| [离线评测](../eval/README.md) | 在原始基线的小账本上复跑 34 道公开单轮规则题，核对工具证据、金额和拒答 | 真实模型效果、未见问题和生产收益 |

如需从一条预警追溯到工单、已入账凭证和复核记录，请沿[全流程与技术栈](全流程与技术栈.md)中的示例操作。已保存的日报包含摘要和明细指纹，完整复算还需保留对应输入快照。
