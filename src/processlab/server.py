"""Single-process simulator. No mail client and no access to any corporate data."""

import os
import asyncio
import logging
import json
import time
from uuid import uuid4
from fastapi.responses import Response, JSONResponse
from processlab.report import (
    make_report,
    review_items,
    stamp,
    tables,
    render_csv,
    dataset_id,
    external,
    pilot_inputs,
)
import sqlite3
from contextlib import closing, asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from processlab.published import Published
from processlab.access import install
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ConfigDict

from processlab.audit import audit_report, default_price, review_ledger
from processlab.ledger import load_ledger
from processlab.mail_delivery import deliver_once
from processlab.monitor import monitor_report
from processlab.history import history_overview, history_batch
from processlab import image_trace, mcp_server
from react_agent.context import Context
from react_agent.graph import investigate, model_allowed

ROOT = Path(__file__).resolve().parents[2]
Line = Literal["ALL", "L01", "L02"]


class View(BaseModel):
    model_config = ConfigDict(extra="forbid")
    line: Line = "ALL"
    price: float | None = Field(default=None, ge=30, le=90, allow_inf_nan=False)
    remaining: int = Field(default=320, ge=0, le=1200)


class Investigation(View):
    role: Literal["monitor", "audit"]
    question: str = Field(min_length=1, max_length=600)
    tick: int = Field(default=0, ge=0, le=48)


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=80)
    version: int = Field(ge=0)
    state: Literal["follow_up", "closed"]
    note: str = Field(min_length=1, max_length=200)
    tick: int = Field(ge=0, le=48)


def record_events(db, tick, current):
    before = monitor_report(tick - 1)["alerts"] if tick else []
    previous = {x["id"]: x for x in before}
    active = {x["id"]: x for x in current["alerts"]}

    def send(key, subject, body, kind):
        db.execute(
            "INSERT OR IGNORE INTO mail VALUES(?,?,?,?,?)",
            (key, current["as_of"], subject, body, kind),
        )

    for code, alert in active.items():
        if code not in previous:
            send(
                code,
                alert["title"],
                f"{alert['reason']}。\n{alert['action']}\n"
                + "\n".join(alert["evidence"][:3]),
                "alert",
            )
    for code, alert in previous.items():
        if code not in active:
            send(
                "ok-" + code,
                f"已恢复 · {alert['title']}",
                f"{current['as_of']} 已回到规则范围内。\n首次触发时间 {alert['time']}\n原告警 {code}",
                "recovery",
            )
    if not tick and (not external() or pilot_inputs()):
        a = audit_report()
        if a["headroom"] < 0:
            send(
                "plan-base",
                "季度预算风险 · 默认方案",
                f"初始计划剩余 {a['remaining']} 块，按单盘 {a['price']:g} 元测算，"
                f"预计季末超支 {-a['headroom']:,.2f} 元。当前账面仍余 {a['balance']:,.2f} 元。"
                "\n这是默认方案的模拟通知。临时调价试算不会更改已发送记录。",
                "audit",
            )


def dashboard(path: Path, view: View, action: str):
    """Publish an immutable statement without posting scenario amounts to the ledger."""
    snapshot_id = dataset_id()
    path.parent.mkdir(exist_ok=True, parents=True)
    with closing(sqlite3.connect(path, timeout=8)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS clock(tick INTEGER NOT NULL)")
        db.execute(
            "CREATE TABLE IF NOT EXISTS mail(id TEXT PRIMARY KEY,time TEXT,subject TEXT,body TEXT,kind TEXT)"
        )
        tables(db)
        db.execute("CREATE TABLE IF NOT EXISTS inputs(key TEXT PRIMARY KEY)")
        row = db.execute("SELECT tick FROM clock").fetchone()
        if not db.execute(
            "SELECT 1 FROM inputs WHERE key=?", (snapshot_id,)
        ).fetchone():
            db.execute("DELETE FROM inputs")
            db.execute("INSERT INTO inputs VALUES(?)", (snapshot_id,))
            row = None
        initial = row is None or action == "reset"
        if initial:
            db.execute("DELETE FROM mail")
            db.execute("DELETE FROM clock")
            db.execute("INSERT INTO clock VALUES(0)")
            tick = 0
            record_events(db, tick, monitor_report(tick))
        else:
            tick = row[0]
        if (
            action == "advance" or (action == "scheduled" and not initial)
        ) and tick < 48:
            tick += 1
            db.execute("UPDATE clock SET tick=?", (tick,))
            record_events(db, tick, monitor_report(tick))
        mail = [dict(x) for x in db.execute("SELECT * FROM mail ORDER BY rowid DESC")]
        audit = audit_report(
            view.price if view.price is not None else default_price(), view.remaining
        )
        report = make_report(db, tick, audit, snapshot_id)
        summary = monitor_report(tick, view.line)
        # Overview always covers both lines, even when the drill-down selects just one.
        combined = summary if view.line == "ALL" else monitor_report(tick, "ALL")
        if dataset_id() != snapshot_id:
            raise HTTPException(409, "输入快照已更新，请重新读取")
    return {
        "tick": tick,
        "monitor": summary,
        "overview_history": {
            m["id"]: [sample["value"] for sample in m["history"]]
            for m in combined["metrics"]
            if m["id"] in {"progress", "quality"}
        },
        "audit": audit,
        "mail": mail,
        "report": report,
        "mode": "model"
        if os.getenv("PROCESS_MODEL", "").strip() and model_allowed()
        else "offline",
    }


def watch_window(path, first=False):
    """Run in a worker thread. A restarted watcher resumes the stored window."""
    view = dashboard(path, View(), "read" if first else "scheduled")
    delivery = deliver_once(path, path.parent / "mail")
    if delivery["failed"]:
        logging.getLogger(__name__).warning("本机邮件写入失败，下次轮询将重试")
    return view["tick"]


def create_app(db_path=None):
    path = Path(db_path or os.getenv("PROCESS_DB", ROOT / ".runtime" / "demo.sqlite3"))

    path.parent.mkdir(parents=True, exist_ok=True)
    interval = int(os.getenv("PROCESS_WATCH_SECONDS", "0"))
    if not 0 <= interval <= 86400:
        raise ValueError("后台回放间隔应为 0 至 86400 秒，0 表示手动回放")

    @asynccontextmanager
    async def lifespan(_app):
        if not interval:
            yield
            return
        stop = asyncio.Event()

        async def run():
            while not stop.is_set():
                try:
                    await asyncio.wait_for(stop.wait(), timeout=interval)
                except TimeoutError:
                    try:
                        await asyncio.to_thread(watch_window, path)
                    except Exception as exc:
                        # Failed reads are rolled back. Don't skip the unprocessed window.
                        logging.getLogger(__name__).warning(
                            "后台采样未完成，将重试 (%s)", type(exc).__name__
                        )

        await asyncio.to_thread(watch_window, path, True)
        worker = asyncio.create_task(run())
        try:
            yield
        finally:
            stop.set()
            await worker

    app = FastAPI(title="DriveWatch", docs_url=None, redoc_url=None, lifespan=lifespan)

    install(app)
    published = Published(path)
    if not path.exists() or path.is_file():
        with closing(sqlite3.connect(path, timeout=8)) as db, db:
            db.execute("PRAGMA journal_mode=WAL")
            tables(db)
            db.execute("""CREATE TABLE IF NOT EXISTS review_authors(
                id TEXT NOT NULL, version INTEGER NOT NULL, actor TEXT NOT NULL,
                request_id TEXT NOT NULL UNIQUE, scope TEXT NOT NULL,
                PRIMARY KEY(id,version))""")

    @app.get("/health/live")
    def live():
        return {"status": "live"}

    @app.get("/health/ready")
    def ready():
        try:
            app.state.check_credentials()
            source = dataset_id()
            with closing(sqlite3.connect(path, timeout=3)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("SELECT 1 FROM statements LIMIT 1")
                db.rollback()
                if db.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok":
                    raise ValueError()
                row = None
                if db.execute(
                    "SELECT 1 FROM sqlite_master WHERE name='inputs'"
                ).fetchone():
                    row = db.execute(
                        "SELECT tick FROM clock,inputs WHERE inputs.key=?", (source,)
                    ).fetchone()
            # Prove that a report can be built, without persisting it or advancing any state.
            with closing(sqlite3.connect(":memory:")) as scratch:
                scratch.row_factory = sqlite3.Row
                tables(scratch)
                make_report(
                    scratch, row[0] if row else 0, audit_report(default_price()), source
                )
            history_overview(days=1)
            if source != dataset_id():
                raise ValueError()
            return {"status": "ready"}
        except (RuntimeError, ValueError, OSError, sqlite3.Error):
            return JSONResponse({"status": "unavailable"}, status_code=503)

    @app.get("/api/ops")
    def operations():
        with closing(sqlite3.connect(path)) as db:
            results = {
                name: db.execute("SELECT count(*) FROM " + name).fetchone()[0]
                for name in ("statements", "investigations", "decisions")
            }
            results.update(
                journal_mode=db.execute("PRAGMA journal_mode").fetchone()[0],
                cache_hits=published.hits,
                cache_misses=published.misses,
                watch_seconds=interval,
            )
            return results

    @app.exception_handler(ValueError)
    async def bad_input(request, exc):
        if app.state.controlled:
            return JSONResponse(
                status_code=422,
                content={"detail": "数据校验失败，未发布结果。请按请求编号核查输入。"},
            )
        return JSONResponse(
            status_code=422, content={"detail": f"数据校验失败，未发布结果。{exc}"}
        )

    @app.get("/api/history")
    def production_history(days: int = 14, line: Line = "ALL"):
        return history_overview(days=days, line=line)

    @app.get("/api/history/batches/{batch}")
    def batch_lookup(batch: str):
        return history_batch(batch)

    @app.get("/api/images/trace")
    def trace_images(
        drive_id: Annotated[
            str, Query(max_length=image_trace.MAX_DRIVE_ID, pattern=image_trace.TEXT_PATTERN)
        ] = "",
        keyword: Annotated[
            str, Query(max_length=image_trace.MAX_KEYWORD, pattern=image_trace.TEXT_PATTERN)
        ] = "",
        date_window_days: Annotated[int, Query(ge=0, le=image_trace.MAX_WINDOW_DAYS)] = 1,
        format: Literal["json", "csv"] = "json",
    ):
        report = image_trace.trace_images(drive_id, date_window_days, keyword)
        if format == "csv":
            return Response(
                image_trace.audit_csv(report),
                media_type="text/csv",
                headers={"Content-Disposition": 'attachment; filename="image-trace.csv"'},
            )
        return report

    def mcp_context(name: str) -> Context | None:
        if name in {"line_summary", "inspect_alerts", "metric_history"}:
            return Context(tick=published.current_tick())
        return None

    @app.post("/api/mcp")
    async def mcp(request: Request):
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > mcp_server.MAX_MESSAGE_BYTES:
                raise HTTPException(413, "MCP 请求过大")
            body.extend(chunk)
        reply = await asyncio.to_thread(
            mcp_server.handle_message, bytes(body), request.state.tool_scope, mcp_context
        )
        return Response(status_code=204) if reply is None else JSONResponse(reply)

    @app.get("/api/dashboard")
    def read(view: Annotated[View, Depends()]):
        payload = published.get(
            view, lambda: dashboard(path, view, "read") | {"watch_seconds": interval}
        )
        return Response(payload, media_type="application/json")

    @app.post("/api/advance")
    def advance(view: Annotated[View, Depends()]):
        if interval:
            raise HTTPException(409, "后台定时回放期间禁止手动推进")
        return dashboard(path, view, "advance") | {"watch_seconds": interval}

    @app.post("/api/reset")
    def reset(view: Annotated[View, Depends()]):
        if interval:
            raise HTTPException(409, "后台定时回放期间禁止重置")
        return dashboard(path, view, "reset") | {"watch_seconds": interval}

    @app.post("/api/agent")
    async def agent(req: Investigation, request: Request):
        if request.state.tool_scope not in {"all", req.role}:
            raise HTTPException(403, "当前账号无权查询该角色")
        if not req.question.strip():
            raise HTTPException(status_code=422, detail="请输入问题")
        context = Context(
            tick=req.tick,
            line=req.line,
            price=req.price
            if req.price is not None
            else (default_price() if req.role == "audit" else 45),
            remaining=req.remaining,
            model=os.getenv("PROCESS_MODEL", "").strip(),
        )
        start = time.perf_counter()
        source = dataset_id()
        result = await investigate(req.role, req.question, context)
        if source != dataset_id():
            raise HTTPException(409, "查询期间数据已更新，请重新查询")
        result.update(
            run_id=uuid4().hex,
            actor=request.state.actor,
            dataset_id=source,
            role=req.role,
            elapsed_ms=round((time.perf_counter() - start) * 1000, 2),
        )
        with closing(sqlite3.connect(path, timeout=8)) as db, db:
            tables(db)
            db.execute(
                "INSERT INTO investigations VALUES(?,?,?)",
                (result["run_id"], json.dumps(result, ensure_ascii=False), stamp()),
            )
        return result

    def get_snapshot(table, key):
        with closing(sqlite3.connect(path)) as db, db:
            tables(db)
            row = db.execute(
                "SELECT payload FROM " + table + " WHERE id=?", (key,)
            ).fetchone()
            if not row:
                raise HTTPException(404, "未找到指定快照")
            payload = json.loads(row[0])
            if app.state.controlled and payload.get("dataset_id") != dataset_id():
                raise HTTPException(404, "未找到当前数据版本的记录")
            return payload

    @app.get("/api/investigations/{key}")
    def run_record(key: str):
        return get_snapshot("investigations", key)

    @app.get("/api/reports")
    def previous_statements():
        """Browse saved versions for this input only. Do not expose other departments."""
        with closing(sqlite3.connect(path)) as db, db:
            db.row_factory = sqlite3.Row
            tables(db)
            rows = db.execute(
                """
                SELECT id, created_at, json_extract(payload, '$.as_of') AS as_of,
                       json_extract(payload, '$.audit.price') AS price,
                       json_extract(payload, '$.audit.remaining') AS remaining
                FROM statements
                WHERE json_extract(payload, '$.dataset_id') = ?
                  AND json_type(payload,'$.daily')='array'
                ORDER BY rowid DESC
                """,
                (dataset_id(),),
            )
            return [dict(row) for row in rows]

    @app.get("/api/reports/{key}.xlsx")
    def workbook(key: str):
        from processlab.workbook import render_xlsx

        data = get_snapshot("statements", key)
        if not data.get("daily"):
            raise HTTPException(422, "旧版报表未保存逐日明细，请下载原始 CSV")
        return Response(
            render_xlsx(key, data),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{key}.xlsx"'},
        )

    @app.get("/api/reports/{key}.csv")
    def export(key: str):
        data = get_snapshot("statements", key)
        return Response(
            render_csv(key, data),
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{key}.csv"'},
        )

    @app.get("/api/reports/{key}")
    def statement(key: str):
        return get_snapshot("statements", key)

    @app.get("/api/review/{key}")
    def history(key: str):
        with closing(sqlite3.connect(path)) as db, db:
            db.row_factory = sqlite3.Row
            tables(db)
            return [
                dict(row)
                for row in db.execute(
                    """SELECT d.version,d.state,d.note,d.updated_at,coalesce(a.actor,'legacy') actor,a.request_id FROM decisions d
                       LEFT JOIN review_authors a ON d.id=a.id AND a.version=d.version
                       WHERE d.id=? AND (? IS NULL OR a.scope=?) ORDER BY d.version""",
                    (
                        key,
                        *([dataset_id()] * 2 if app.state.controlled else [None, None]),
                    ),
                )
            ]

    @app.post("/api/review")
    def decide(req: Decision, request: Request):
        if not req.note.strip():
            raise HTTPException(422, "请填写复核依据")
        with closing(sqlite3.connect(path, timeout=8)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            tables(db)
            if not db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='inputs'"
            ).fetchone():
                raise HTTPException(409, "请先打开日报")
            source = dataset_id()
            if not db.execute(
                "SELECT 1 FROM inputs JOIN clock WHERE key=? AND tick=?",
                (source, req.tick),
            ).fetchone():
                raise HTTPException(409, "回放窗口或来源已改变")
            items = review_items(
                db,
                [monitor_report(req.tick, line) for line in ("L01", "L02")],
                review_ledger(load_ledger()),
                source,
            )
            current = next((i for i in items if i["id"] == req.id), None)
            if (
                not current
                or current["version"] != req.version
                or source != dataset_id()
            ):
                raise HTTPException(409, "记录已变更，刷新后再复核")
            db.execute(
                "INSERT INTO decisions VALUES(?,?,?,?,?,?)",
                (
                    req.id,
                    req.version + 1,
                    req.state,
                    req.note.strip(),
                    stamp(),
                    json.dumps(current, ensure_ascii=False),
                ),
            )
            db.execute(
                "INSERT INTO review_authors VALUES(?,?,?,?,?)",
                (
                    req.id,
                    req.version + 1,
                    request.state.actor,
                    request.state.request_id,
                    source,
                ),
            )
        return {"id": req.id, "version": req.version + 1, "state": req.state}

    assets = ROOT / "web" / "dist"
    if (assets / "index.html").exists():
        app.mount("/", StaticFiles(directory=assets, html=True), name="web")
    return app


app = create_app()
