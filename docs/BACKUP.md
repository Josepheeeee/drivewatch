# DriveWatch 的本机备份与恢复

在工程根目录运行 `bash launch.command`，打开[运行总览](http://127.0.0.1:8731/#overview)，确认使用试点账本并记下当前回放窗口。进入[晨会日报](http://127.0.0.1:8731/#report)，在页底记录以 `DW-` 开头的快照编号。备份时看板可以保持在线。另开终端，进入同一工程目录。

## 创建并验证

```bash
PYTHONPATH=src .venv/bin/python -m processlab.backup create --db .runtime/shift.sqlite3 --out .runtime/snapshot.sqlite3
PYTHONPATH=src .venv/bin/python -m processlab.backup verify .runtime/snapshot.sqlite3
```

**备份和恢复都要选对数据源。** 试点入口 `launch.command` 默认使用 `.runtime/shift.sqlite3`。若要备份原始基线 `bash start.command`，请改用 `--db .runtime/demo.sqlite3`。启动服务时自定义了 `PROCESS_DB` 则用实际路径。新终端不会继承启动脚本内部设置的变量，省略 `--db` 时备份工具读取当前终端的 `PROCESS_DB`，未设置就会找基线库。

每次使用新文件名，保留备份及同目录的 `snapshot.sqlite3.sha256`。复制或归档时两者一起移动。

程序用 SQLite 在线备份接口读取一致的已提交状态，涵盖写前日志（WAL）里尚未合并到主文件的记录。未提交事务不会进入备份。直接复制正在使用的主文件可能遗漏数据。若写入繁忙导致超时，请稍后重试。

成功时退出码为 0，输出中文结果及一行 JSON。核对 `tick`、`counts` 和 `sha256`。其中 `integrity=ok`、`usable=true` 表示摘要匹配、SQLite 完整性及外键检查通过、必需表和字段齐备、回放状态和快照 JSON 可读。业务金额和源文件仍需单独核对。失败时保留原文件，先检查摘要、路径、权限和可用空间。不要为损坏备份重算摘要来消除报错。

## 恢复演练

```bash
PYTHONPATH=src .venv/bin/python -m processlab.backup restore .runtime/snapshot.sqlite3 --out .runtime/recovered.sqlite3
PYTHONPATH=src .venv/bin/python -m processlab.backup verify .runtime/recovered.sqlite3
```

恢复会在复制前后分别校验，只创建新的工作库。目标主文件、同名摘要、`-wal`、`-shm` 或 `-journal` 任一已存在都会拒绝操作。使用支持硬链接的本地文件系统。不要删掉在用数据库的日志文件。

保持与原服务相同的输入及访问控制配置。在本机演示模式下，可以用另一个空闲端口手动核对新库。

```bash
PROCESS_PORT=8732 PROCESS_WATCH_SECONDS=0 PROCESS_DB="$PWD/.runtime/recovered.sqlite3" bash launch.command
```

恢复原始基线时，把上条命令末尾的 `bash launch.command` 换成 `bash start.command`，保留新库路径和端口。自定义来源则需要同时还原相应的监控、账本与转检输入。

打开[本机演练看板](http://127.0.0.1:8732/)，核对回放时间、收件箱、旧日报编号及 CSV、复核状态与记录。原库仍保留。切换前停用旧服务和投递进程，避免重复推进和投递。恢复副本一旦启动，SQLite 可能调整日志模式或产生新写入，随附摘要只对应启动前的文件。请保留从未启动过的备份及摘要，后续用 `create` 生成新的时间点。

## 保存范围和局限

- 数据库中保留回放时钟、输入标识、模拟邮件、历史报表、复核历史、调查轨迹，以及已创建的复核人和本机投递记录。
- 原始监控与账本 CSV、关联表、外部历史数据、导出的文件、`.eml`、凭据和部署配置需另行按权限保管。恢复后若需重建邮件文件，应使用新的输出目录，原目录的成功投递记录会触发去重。
- 恢复后若输入版本改变，看板会重置时钟及当前收件箱。旧报表仍存于库内，列表只显示当前版本。受控模式按来源限制旧记录的读取。
- 备份与摘要在本机按仅所有者可读写的权限创建。SHA-256 用于发现误改或损坏，不提供加密或来源认证。不能信任来源不明的文件和配套摘要。应另存受保护副本并定期演练恢复。
- 备份只覆盖创建时已提交的内容。切换前确认是否需要保留备份之后的新复核和投递记录。

## 自动化验证

```bash
.venv/bin/python -B -m pytest -q -p no:cacheprovider tests/test_backup.py
```

测试在临时目录构造在线 WAL 和未提交的删除，源库重置后再恢复。逐项比对历史报表、CSV 字节、两版复核记录、调查轨迹、收件箱和本机投递去重，另测摘要损坏、非项目库、无效快照及目标冲突。测试不连接外部邮件服务器。
