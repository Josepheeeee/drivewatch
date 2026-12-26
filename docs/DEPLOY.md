# DriveWatch 单机受控部署

**验证范围**　[GitHub Actions 的 Ubuntu 验收记录](https://github.com/Josepheeeee/drivewatch/actions/runs/51981829080)已通过镜像构建、Compose 启动、Nginx HTTPS、角色授权和同源写入检查。验收使用临时证书和一次性凭据。开发机未安装 Docker，在目标主机上仍需验证实际域名、挂载权限、证书链和代理配置。此方案运行合成数据，尚未部署到企业环境。

## 入口与权限

[Compose 配置](../deploy/compose.yaml)面向 Linux、Docker Engine 28+、Compose v2.20+ 和 BuildKit。示例采用常规 rootful Docker 的 UID 映射。宿主机只发布 `127.0.0.1:8443`。浏览器通过 `https://drivewatch.test:8443` 访问 [Nginx](../deploy/nginx.conf)。应用和代理共享一个网络命名空间，Uvicorn 只监听其中的 `127.0.0.1:8731`，只信任来自 `127.0.0.1` 的代理头。不要给其他容器加入这个命名空间，也不要直接发布 8731 或将可信代理设为通配符。

Nginx 固定校验请求的主机名和端口，保留 Host、Origin 与 Authorization，重新设置客户端地址和 HTTPS 标志。它将首页、静态资源、下载和 API 全部转发到应用。客户端使用 HTTPS 和 HTTP Basic 认证。远程访问可以用受控隧道接入宿主回环端口。改用机构域名时，需同步更换证书、域名解析、`server_name` 和 Host 校验值，并在浏览器复测带 Origin 的写请求。

| 身份 | 可以做什么 |
| --- | --- |
| 未登录 | 仅查看 `/health/live`、`/health/ready` 的状态 |
| viewer | 看报表、查询证据、导出和发起只读问答 |
| reviewer | 增加人工复核权限 |
| operator | 增加手动推进、重置、查看 `/metrics` 和 `/api/ops` 的权限 |

[认证与授权](../src/processlab/access.py)在启动时固定凭据路径，每次受保护的请求都会重新读取和校验账号文件。镜像已设 `DRIVEWATCH_ENV=controlled` 和 `DRIVEWATCH_AUTH_FILE=/run/secrets/drivewatch.json`。应用以 UID 10001 运行，代理以 UID 10002 运行。两者均移除 Linux capabilities，根文件系统只读，临时文件写入各自的内存目录。SQLite、WAL 文件和本机邮件保存在命名卷 `/app/.runtime` 下。保持一个应用副本、一个 Uvicorn worker 和一个回放时钟。默认使用[试点大账本](COSTS_LARGE.md)和手动回放。

## 准备凭据和 TLS 证书

以下命令在项目根目录运行。准备一张覆盖 `drivewatch.test` 的测试证书及可信签发机构的 CA 证书。将证书链、私钥和 CA 证书的实际路径分别设置为 `TLS_CHAIN`、`TLS_KEY` 和 `TLS_CA`。CI 的临时自签证书只供一次性联调。

```bash
# 已有装好依赖的 Python 3.12 虚拟环境可以跳过前两行
python3.12 -m venv .venv
.venv/bin/python -m pip install --only-binary=:all: --no-deps --require-hashes -r deploy/wheels.lock
umask 077
PYTHONPATH=src .venv/bin/python -m processlab.access --out .runtime/users.json \
  --account user01:viewer --account user02:reviewer --account user03:operator
```

示例名应换成试点人员各自的账号，可重复使用 `--account`。生成器只显示一次随机密码，文件只保存用户名、角色和密码摘要。避免在录屏、构建日志或聊天中运行这一步。用密码管理器保存密码。复核历史记录提交用户名，共享账号将无法区分责任人。不传 `--account` 会生成三个按角色命名的联调账号。凭据文件限普通文件、当前进程所有、权限 0400 或 0600、最多 64 KiB 和 256 个账号。启动时校验失败会终止运行，请求时读取失败返回 503。

```bash
export DRIVEWATCH_SECRETS_DIR=/etc/drivewatch
sudo install -d -o root -g root -m 0700 "$DRIVEWATCH_SECRETS_DIR"
sudo install -o 10001 -g 10001 -m 0400 .runtime/users.json "$DRIVEWATCH_SECRETS_DIR/drivewatch.json"
sudo install -o 10002 -g 10002 -m 0400 "$TLS_CHAIN" "$DRIVEWATCH_SECRETS_DIR/fullchain.pem"
sudo install -o 10002 -g 10002 -m 0400 "$TLS_KEY" "$DRIVEWATCH_SECRETS_DIR/privkey.pem"
```

三个文件分别只读挂载。若启用 rootless Docker 或用户命名空间，请按宿主映射后的 UID 设置所有者。不能通过给其他用户增加读取权限解决挂载错误。确保代理可以读取项目内不含凭据的 `deploy/nginx.conf`。

**换人、撤权和证书轮换**　用最新的受保护摘要文件作为 `--from-file`，通过 `--revoke user01` 撤销账号或 `--account user02:reviewer` 更新密码，输出到新的 `--out` 路径。确认新文件后在宿主机同一目录用临时文件原子替换。Compose 使用单文件挂载，宿主文件替换后旧容器仍指向原 inode，重新读取也可能继续接受旧密码。紧急撤权时先停止入口，在替换完成后执行 `docker compose -f deploy/compose.yaml up -d --force-recreate --wait`，核对旧账号失效及新账号权限。轮换证书也应重建。普通进程重启无法保证切换挂载。

## 构建、启动与验收

```bash
docker compose -f deploy/compose.yaml config --quiet
docker compose -f deploy/compose.yaml up -d --build --wait --wait-timeout 120
docker compose -f deploy/compose.yaml ps
```

[多阶段镜像](../Dockerfile)通过 `npm ci` 获取锁定前端依赖，按 [Linux wheel 摘要清单](../deploy/wheels.lock)获取 Python 3.12 二进制包，随后断网编译前端并离线安装 Python 运行依赖。首次拉取基础镜像和依赖仍需要联网或预先配置可信镜像源。运行镜像只携带应用代码、构建后的网页、样例数据、运行依赖和许可文件。构建上下文由[白名单](../.dockerignore)限定。请保留项目默认合成输入，禁止将真实账本或凭据放进允许复制的数据目录。

以下 Bash 示例使用 `--resolve` 指向宿主回环地址。连接时校验证书，`--user` 只传用户名，由 curl 交互式询问密码。若已重命名账号，替换用户名。

```bash
base=https://drivewatch.test:8443
tls=(--noproxy '*' --resolve drivewatch.test:8443:127.0.0.1 --cacert "$TLS_CA")
curl -fsS "${tls[@]}" "$base/health/live"
curl -fsS "${tls[@]}" "$base/health/ready"
curl -sS "${tls[@]}" -o /dev/null -w '%{http_code}\n' "$base/"
curl -fsS "${tls[@]}" --user user01 "$base/api/session"
curl -fsS "${tls[@]}" --user user03 "$base/metrics"
```

- 存活探针返回 `live`。就绪探针检查数据库、账本、监控、历史数据和输入一致性。失败时返回 503，应先检查挂载、磁盘容量和来源文件，再恢复流量。
- 未登录首页应返回 401。viewer 能读会话，不能写复核。reviewer 可提交复核，但读取指标应返回 403。operator 可查看请求计数和耗时直方图。进程重启会清空这些内存指标。
- 将测试域名解析到本机回环地址后，使用信任该 CA 的浏览器登录，确认首页、静态资源、下载和同源复核都正常。受控模式拒绝明文请求和跨站写入。遇到 409 先刷新证据或检查后台回放状态。

## 备份、停机和升级

```bash
snapshot="snapshot-$(date -u +%Y%m%dT%H%M%SZ).sqlite3"
docker compose -f deploy/compose.yaml exec -T app python -m processlab.backup create --out "/app/.runtime/$snapshot"
docker compose -f deploy/compose.yaml exec -T app python -m processlab.backup verify "/app/.runtime/$snapshot"
```

使用 [SQLite 备份与恢复流程](BACKUP.md)核验数据。把备份、对应的 `.sha256` 文件和输入版本另存到受限的独立存储。升级前记录可回退的镜像 ID 并保留旧镜像。停机使用 `docker compose -f deploy/compose.yaml down`，保留命名卷。若需回退，停用原实例，按备份手册恢复到新文件，用匹配版本的镜像和输入指向新库，再验收历史日报、复核与权限。保留旧库及其日志，避免遗漏升级后新增记录。

## 自动检查

[GitHub Actions](../.github/workflows/ci.yml)使用只读仓库权限，运行 Python 和前端测试、Vite 构建及固定题集。运行 `python eval/harness.py run --out .runtime/ci` 后读取本次的 `summary.json`，要求 34 题全部通过且无失败编号。题集是开发可见的单轮规则测试。审计模型效果或并发性能要另做评测。

[容器联调脚本](../deploy/ci_smoke.sh)在一次性 Ubuntu CI 环境创建独立凭据、测试证书和随机 Compose 项目，检查代理、Host、角色、同源写入及静态首页，退出时移除该项目的临时卷。它不推送镜像，也不发布服务。[本机部署测试](../tests/test_deploy.py)可直接运行 `.venv/bin/python -m pytest -q tests/test_deploy.py`，覆盖依赖版本、挂载隔离和真实 Uvicorn 代理头处理中间件。此测试不启动 Docker。

OCI 镜像按 Docker 官方多架构清单摘要固定，GitHub 官方 Actions 按提交号固定。Python 摘要清单取自 PyPI 对应发布版本的 CPython 3.12 Linux x86_64、aarch64 和通用 wheel 元数据。更新依赖时同步核对 `requirements.lock`、wheel 摘要和 npm 锁文件，重新执行容器联调。
