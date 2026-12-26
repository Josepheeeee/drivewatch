#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONPATH="$PWD/src" LANGCHAIN_TRACING_V2=false LANGSMITH_TRACING=false
if [[ ! -x .venv/bin/python ]]; then
  python="$(command -v python3.12 || true)"
  for candidate in /opt/homebrew/bin/python3.12 /usr/local/bin/python3.12; do
    if [[ -z "$python" && -x "$candidate" ]]; then python="$candidate"; fi
  done
  if [[ -z "$python" ]]; then
    echo "启动需要 Python 3.12，请先安装后再运行。" >&2
    exit 1
  fi
  "$python" -m venv .venv
fi
if [[ ! -f .venv/processlab.lock ]] || ! cmp -s requirements.lock .venv/processlab.lock; then
  .venv/bin/python -m pip install --disable-pip-version-check -r requirements.lock
  .venv/bin/python -m pip check
  cp requirements.lock .venv/processlab.lock
fi
if [[ ! -f web/dist/index.html ]]; then
  (cd web && npm ci && npm run build)
fi
PORT="${PROCESS_PORT:-8731}"
.venv/bin/python - "$PORT" <<'PYPORT'
import socket, sys
try:
    port = int(sys.argv[1])
    if not 1 <= port <= 65535:
        raise ValueError
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", port))
except ValueError:
    sys.exit("PROCESS_PORT 需要是 1 至 65535 的整数")
except OSError as exc:
    sys.exit(f"无法监听本机端口 {port}（{exc}）。请关闭旧服务或通过 PROCESS_PORT 指定空闲端口。")
PYPORT
if [[ "$(uname)" == Darwin && "${PROCESS_OPEN:-1}" = 1 ]]; then
  (for i in {1..30}; do
      if curl -fsS "http://127.0.0.1:$PORT/api/dashboard" -o /dev/null 2>/dev/null; then
        open "http://127.0.0.1:$PORT/"
        exit 0
      fi
      sleep .5
  done) &
fi
exec .venv/bin/python -m uvicorn processlab.server:app --host 127.0.0.1 --port "$PORT" --log-level warning
