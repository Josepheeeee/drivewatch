# DriveWatch 访问控制与运行检查

本机演示默认使用回环地址，身份为 `local`，具备全部演示权限。受控模式在 HTTPS 上使用 HTTP Basic，可用合成数据验证账户、权限和复核留痕。项目尚未接入企业身份、单点登录或部门授权系统。

## 一次本机 HTTPS 演练

先按[启动说明](../README.md)准备 Python 环境与前端资源。下列命令在工程根目录执行，使用独立数据库和只在一天内有效的本机测试证书。需要支持 `-addext` 的 OpenSSL。不要把密码输出复制到工单、录屏或共享日志。

```bash
umask 077
mkdir -p .runtime
trial="$(mktemp -d "$PWD/.runtime/https.XXXXXX")"
PYTHONPATH=src .venv/bin/python -m processlab.access --out "$trial/drivewatch.json" \
  --account mei:reviewer --account peng:operator --account yan:viewer
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj '/CN=localhost' \
  -addext 'subjectAltName=IP:127.0.0.1' \
  -out "$trial/fullchain.pem" -keyout "$trial/privkey.pem"
printf '演练目录 %s\n' "$trial"
DRIVEWATCH_ENV=controlled DRIVEWATCH_AUTH_FILE="$trial/drivewatch.json" \
PROCESS_DB="$trial/trial.sqlite3" PROCESS_WATCH_SECONDS=0 PROCESS_MODEL='' \
LANGCHAIN_TRACING_V2=false LANGSMITH_TRACING=false PYTHONPATH=src \
.venv/bin/python -m uvicorn processlab.server:app --host 127.0.0.1 --port 8443 \
  --workers 1 --ssl-certfile "$trial/fullchain.pem" --ssl-keyfile "$trial/privkey.pem" \
  --no-proxy-headers --no-access-log
```

另开终端，将 `trial` 设为上面打印的演练目录。curl 使用演练证书校验本机服务，按提示输入相应账号密码。口令不会进入命令行参数。

```bash
trial=/path/to/printed/trial
base=https://127.0.0.1:8443
curl --noproxy '*' --cacert "$trial/fullchain.pem" "$base/health/ready"
curl --noproxy '*' --cacert "$trial/fullchain.pem" --user yan "$base/api/session"
curl --noproxy '*' --cacert "$trial/fullchain.pem" --user peng "$base/api/ops"
```

生成器为每名用户生成独立的 256 位随机口令，只在终端显示一次。新建文件仅保存账号、角色和口令的 SHA-256 摘要，权限为 0400，不会覆盖同名文件。请单独保护私钥、摘要及演练库。证书不应加入系统全局信任列表。省略所有 `--account` 且未指定 `--from-file` 时，会生成 `viewer`、`reviewer`、`operator` 三个同名示例账号，**仅供本地联调**。

## 服务运行中轮换口令、调整权限或撤销账号

在同一台机器的第二个终端继续，保持上面的 `trial`、`base` 变量及工程根目录。下面只调整刚才创建的本机演练账号。将 `mei` 降为 viewer 并更换口令，撤销 `yan`，保留 `peng` 原口令。新文件生成失败时不会执行替换。

```bash
PYTHONPATH=src .venv/bin/python -m processlab.access \
  --from-file "$trial/drivewatch.json" --out "$trial/next.json" \
  --account mei:viewer --revoke yan &&
mv -f "$trial/next.json" "$trial/drivewatch.json"
```

- `--account 名称:角色` 可重复使用。指定已有账号时，即使角色相同，也会生成新口令。只撤销账号可省略 `--account`，至少保留一个有效账号。用户名支持 1 至 48 位英文字母、数字、下划线、点和横线。`local` 与 `legacy` 保留给本机身份和旧版记录。账号名应长期唯一，离职后不要分配给他人。
- 始终从最新有效版本生成，指定 `--from-file` 才会保留其余账号。由一名维护者串行操作，采用同目录新文件和原子改名。不要直接修改正在使用的 JSON。请通过批准的独立渠道交付每人的新口令。
- 直接运行的服务固定启动时的模式与路径，每个受保护的请求重新读取当前文件。替换后的新请求立即使用新权限。已通过校验的在途请求仍可能完成。历史复核继续显示提交时的账号。请在 `/api/session` 验证旧口令及撤销账号返回 401，新口令显示变更后的角色，未变更账号仍有效。验证完毕，在服务终端按 Ctrl+C 停止演练。
- 账号文件应位于受保护的本地目录，由运行进程所属用户持有，权限为 0400 或 0600，大小最多 64 KiB，最多 256 个账号。文件缺失、软链接、权限异常、重复键或格式错误都会拒绝请求并返回 503。恢复有效文件后可重新访问。容器单文件挂载另见下文。

## 角色和操作范围

| 操作 | viewer | reviewer | operator |
|---|---|---|---|
| 看板、历史、当前数据版本的日报与下载、复核历史 | 允许 | 允许 | 允许 |
| 发起只读业务调查，保存查询轨迹 | 允许 | 允许 | 允许 |
| 查询图像索引、调用两组只读 MCP 工具 | 允许 | 允许 | 允许 |
| 提交待补证、已复核及依据 | 禁止 | 允许 | 允许 |
| 手动推进、重置回放 | 禁止 | 禁止 | 允许 |
| 读取 `/api/ops`、`/metrics` | 禁止 | 禁止 | 允许 |

后台定时回放启用时，管理员也不能手动推进或重置。看板读取可在本地生成日报快照。查询可保存调查证据，两者均不向业务系统写账。

需要按业务隔离的接口账号时，可显式指定 `--account qa01:monitor` 或 `--account cost01:audit`。这两种角色均可读取自己的 `/api/session`，仅能对指定的业务角色调用 `POST /api/agent` 和 `POST /api/mcp`。仅 monitor 还可使用 `GET /api/images/trace`。两类账号都不能查看综合看板、历史调查或导出综合日报，也不能提交复核、推进或重置。默认示例账号仍为原来的三种。

本机匿名访问与上表三个账号都可使用全部 9 个只读工具。HTTP 入口从认证信息推导工具范围，忽略查询串中的角色声明。未知工具、越权工具或无效参数返回 JSON-RPC 错误。MCP 查询不启动模型、不写调查记录。受控部署沿用 POSIX 凭据文件校验和 HTTPS 入口，可在代理层按账号限制请求频率。

- 受控模式必须同时设置 `DRIVEWATCH_ENV=controlled` 和 `DRIVEWATCH_AUTH_FILE`。缺少配套配置、角色无效、摘要格式错误或文件对组或其他用户开放时，启动失败。配置模式与文件路径仅在启动时确定。
- 除两项健康探针外，受控模式拒绝明文 HTTP。缺少或无效凭据返回 401，角色越权、跨站写入或来源不符返回 403。用 `/api/session` 核对当前账号与角色。前端与 API 应保持同源。
- 复核提交采用窗口编号和版本号校验。同一版本并发提交仅一条成功，其余返回 409。刷新后先查 `/api/review/{id}`，核实原依据再决定是否提交。历史中 `actor` 是账号，`request_id` 对应提交响应的 `X-Request-ID`。复核和身份同一事务提交，任一写入失败都将回滚。
- 受控模式按输入版本限制历史报表、导出和调查查询，版本不符时返回 404。复核历史只返回当前来源的记录。不同用户仍可读取同一实例内的全部当前业务明细。涉及不同部门或敏感成本时，应按授权边界分开实例、数据卷和凭据，另行设计字段及部门权限。
- 多人共用账号时无法归因到个人。试点需要独立账号、撤权与凭据轮换流程、审计留存政策，并核实企业身份接入与传输保护要求。

## 容器与反向代理

[Compose](../deploy/compose.yaml) 方案与上述直接 HTTPS 演练各自占用本机 8443 端口，分开运行。容器内 Nginx 终结 TLS，Uvicorn 仅绑定共享网络命名空间内的 `127.0.0.1:8731`，单进程运行。由 [Nginx](../deploy/nginx.conf) 限定 Host 并覆盖转发协议和客户端地址。保持代理为唯一入口，禁止对外发布 8731 或信任任意来源的转发头。

在支持 Docker Compose v2 的 Linux 环境下，按部署说明为 `DRIVEWATCH_SECRETS_DIR` 设置受保护的绝对路径，目录放在仓库外。准备 `drivewatch.json`、`fullchain.pem` 和 `privkey.pem`。应用 UID 10001 只能读取其凭据摘要，代理 UID 10002 只能读取其 TLS 私钥及所需证书。两个敏感文件各自设为 0400，证书链可设为 0444。容器模板只向宿主机回环发布 `drivewatch.test:8443`，该主机名必须与证书及请求 Host 一致。直接演练用的 IP 证书不适用于此域名。修改域名时要同步更新代理、证书和访问地址。

```bash
docker compose -f deploy/compose.yaml config --quiet
docker compose -f deploy/compose.yaml up --build --detach --wait
```

**Compose 使用单文件绑定挂载。** 宿主机原子替换文件后，容器仍可能引用旧文件。撤权前先限制入口，避免旧账号在重建前继续使用。应由受信维护者在独立的私有目录维护与当前版本相同的账号清单，在该目录内生成下一版，再将新摘要以 UID 10001、权限 0400 安装到挂载源。重建容器以重新挂载文件，并通过 HTTPS 验证旧账号、变更账号和保留账号的结果后再开放入口。

```bash
docker compose -f deploy/compose.yaml up --detach --force-recreate --wait
```

[CI 脚本](../deploy/ci_smoke.sh) 面向可丢弃的独立运行环境，使用临时密钥和卷，结束后清理测试卷。请勿对已有业务环境执行该清理流程。保留运行卷并按[备份说明](BACKUP.md)定期演练。

## 运行检查

| 路径 | 作用 |
|---|---|
| `/health/live` | 进程能响应时返回 200 |
| `/health/ready` | 依赖检查通过返回 200，不可用时返回 503 |
| `/api/ops` | 管理员读取报表、调查与复核数量，日志模式、缓存计数及后台回放间隔 |
| `/metrics` | 管理员读取当前进程的 HTTP 请求计数和耗时直方图。进程重启后清零 |

两项健康探针不需要 Basic 凭据，宜限制在本机和受信监控网络。探针通过后，还应使用获准的测试账号读取实际看板，核对当前窗口、转检关联和日报导出。发现异常时记录时间、请求编号及状态码，避免保留凭据或业务正文。

```bash
.venv/bin/python -B -m pytest -q -p no:cacheprovider tests/test_access_ops.py
```

自动化测试使用临时 SQLite 和进程内 ASGI 客户端，覆盖个人账号、轮换、撤权、配置失败、登录与角色、跨站拒绝、复核回滚与并发、切换数据源、探针和指标。真实 TLS、代理转发与容器权限应在目标环境另验。
