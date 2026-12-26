# BuildKit. All stages use pinned Docker Official Images.
FROM node:22-bookworm-slim@sha256:c88745c2d38bc82ba20d2bdfdb18423b1d2b8968dbcfc6dbae140044ed14b31e AS frontend
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY web/index.html web/vite.config.js ./
COPY web/src/ ./src/
RUN --network=none npm run build

FROM python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2 AS python-base
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

FROM python-base AS backend
WORKDIR /build
COPY requirements.lock deploy/wheels.lock ./
# Refuse a stale hash list. Keep test-only packages out of the runtime environment.
RUN sed '/^#/d;s/ .*//' wheels.lock > pins && \
    python -c "import pathlib; assert pathlib.Path('pins').read_text().splitlines() == pathlib.Path('requirements.lock').read_text().splitlines()" && \
    sed -E '/^(pytest|iniconfig|pluggy|Pygments)==/d' wheels.lock > runtime.lock && \
    python -m pip download --no-cache-dir --only-binary=:all: --no-deps \
        --require-hashes -r runtime.lock -d /wheels
RUN --network=none python -m venv /opt/venv && \
    /opt/venv/bin/python -m pip install --no-cache-dir --no-index --find-links=/wheels \
        --no-deps --require-hashes -r runtime.lock && /opt/venv/bin/python -m pip check

FROM python-base AS runtime
WORKDIR /app
ENV PATH="/opt/venv/bin:$PATH" HOME=/tmp PYTHONPATH=/app/src \
    LANGCHAIN_TRACING_V2=false LANGSMITH_TRACING=false \
    DRIVEWATCH_ENV=controlled DRIVEWATCH_AUTH_FILE=/run/secrets/drivewatch.json \
    DRIVEWATCH_LEDGER_DIR=/app/data/large-ledger DRIVEWATCH_REFERRALS=/app/data/large-referrals.csv \
    PROCESS_DB=/app/.runtime/drivewatch.sqlite3 PROCESS_WATCH_SECONDS=0
COPY --from=backend /opt/venv/ /opt/venv/
COPY --from=frontend /web/dist/ ./web/dist/
COPY LICENSE ./
COPY docs/frontend-licenses/ ./docs/frontend-licenses/
COPY src/ ./src/
COPY data/ ./data/
RUN chmod -R a+rX,go-w /app && mkdir -p /run/secrets /app/.runtime && \
    chown 10001:10001 /app/.runtime && chmod 0700 /app/.runtime
USER 10001:10001
HEALTHCHECK --interval=30s --timeout=10s --start-period=15s --retries=3 \
    CMD ["python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:8731/health/ready', timeout=8).close()"]
CMD ["/bin/sh", "-c", "umask 077 && exec python -m uvicorn processlab.server:app --host 127.0.0.1 --port 8731 --workers 1 --proxy-headers --forwarded-allow-ips=127.0.0.1 --no-access-log"]
