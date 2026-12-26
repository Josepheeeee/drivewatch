# 本机邮件投递与验收

看板把新告警、恢复和内置样例的季度预算风险写进 SQLite 的 `mail` 表。单独的邮件任务按当前 `inputs.key` 读取这些事件。任务默认只在本机生成可直接打开的 RFC 5322 邮件文件，不连接 SMTP，不读邮箱凭据。所有收发地址都使用保留测试域名。本功能用于离线演示，不提供企业邮件外发。

## 一次导出

在项目根目录运行 `bash launch.command`，打开[运行总览](http://127.0.0.1:8731/#overview)，让应用生成试点大账本的回放事件。另开终端，进入同一项目目录，显式指定试点数据库。

```sh
PYTHONPATH=src .venv/bin/python -m processlab.mail_delivery --db .runtime/shift.sqlite3 --out .runtime/mail
```

**选择与看板相同的数据库。** `launch.command` 使用 `.runtime/shift.sqlite3`，原始基线 `bash start.command` 使用 `.runtime/demo.sqlite3`。若启动时自定义了 `PROCESS_DB`，以下所有命令都应改用该路径。新终端不会继承启动脚本内部设置的变量，省略 `--db` 时邮件任务读取当前终端的 `PROCESS_DB`，未设置就会找基线库。

| 时刻 | 两套内置样例的模拟收件箱 |
| --- | --- |
| 08:00 首次初始化或重置 | 3 封工艺预警和 1 封季度预算风险通知，共 4 封。按剩余 320 块、单价 45 元计算，试点预计超支 512.73 元，基线预计超支 1,000 元 |
| 08:10 推进一次 | 持续异常不重复提醒，仍为 4 封 |
| 08:20 再推进一次 | 新增 1 封恢复通知，共 5 封 |

预算邮件按初始计划生成，临时调价不改写通知。该规则仅用于原始基线，以及内置大账本、配套转检表和默认监控生成器的组合。其他输入仍按工艺事件生成通知。详见[事件生成逻辑](../src/processlab/server.py)。

打开 `.runtime/mail/` 下的 `.eml` 可查看中文主题、事件时间、正文、事件编号和快照标识。时间按演示的北京时间解释。文件名取事件摘要。重置会重建模拟收件箱，已成功导出到同一目录的相同事件会跳过，旧文件仍保留。请以收件箱核对上表数量，避免把其他批次的文件也算进来。

## 持续处理

```sh
PYTHONPATH=src .venv/bin/python -m processlab.mail_delivery --db .runtime/shift.sqlite3 --watch 5
```

每轮结束后等待 5 秒，按 Ctrl+C 退出。轮询只读取已产生的事件，不推进回放。若要使用本机测试接收器，请先确保接收器不会转发，然后明确指定其端口。

```sh
PYTHONPATH=src .venv/bin/python -m processlab.mail_delivery --db .runtime/shift.sqlite3 --smtp-port 1025 --watch 5
```

此时仍保留邮件文件，并只连接 `127.0.0.1` 上 1024 至 65535 范围内指定的测试端口。发件人为 `alerts@example.invalid`，收件人为 `review@example.invalid`，命令行不接受主机、收件人、认证信息或中继配置。更换测试端口会被视为另一个独立的本地收件箱。

## 状态与重试

每轮打印一行统计。字段 `written` 表示本轮新建文件数，`sent` 为被测试接收器接受的数量，`failed` 为失败的交付数，`skipped` 为本轮未领取的事件数。单次运行全部完成返回 0，有交付失败返回 1，参数或数据库错误返回 2。

- 数据快照、事件编号、事件时间、主题、正文和类别共同决定稳定的 Message-ID。SQLite 的 `mail_delivery` 表按消息和目的地分别保存状态。更换输出目录只会重新生成文件，已成功的同端口测试投递保持不变。
- 工作器领取事件时检查该事件仍属于当前回放。文件先写入临时文件，再原子发布，遇到内容不同的同名文件会报错并保留原件。
- 失败时保留尝试次数及错误类型。解决问题后再次执行同一命令即可重试。轮询模式会在下一轮重试当前快照中仍存在的事件，重置后已消失的事件不会补发。
- 发生异常退出时，其他工作器可在 60 秒后重新领取未完成的任务。若接收器已接受邮件但进程在落库前中断，仍可能重投。接收端可按 Message-ID 去重。SQLite 与 SMTP 之间没有跨系统事务。

可以在本机检查状态，不需要安装新的 Python 依赖。

```sh
sqlite3 -readonly .runtime/shift.sqlite3 'SELECT event_id,destination,status,attempts,last_error FROM mail_delivery ORDER BY updated_at DESC;'
.venv/bin/python -m pytest -q tests/test_mail_delivery.py
```

测试使用独立临时数据库和回环地址上的临时接收器。接收器第一次返回 451，第二次接受相同内容，随后检查重跑无重复投递。另有真实看板回放、并发、同名文件保护、参数与邮件头校验。
