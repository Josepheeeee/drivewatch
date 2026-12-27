import React, { useState, useEffect } from 'react'
import {
  Activity,
  AlertTriangle,
  ArrowDownToLine,
  ArrowRight,
  CalendarDays,
  Check,
  CheckCircle2,
  ChevronDown,
  CircleDollarSign,
  ClipboardCheck,
  FileSpreadsheet,
  Gauge,
  HardDrive,
  Layers,
  Link2,
  Printer,
  RefreshCcw,
  ScanLine,
  X,
} from 'lucide-react'
import { ShiftTrend, LedgerTrend } from './ReportCharts'
import './report.css'

const states = { open: '待复核', follow_up: '待补证', closed: '已复核' }
const money = (n) =>
  n == null
    ? '—'
    : '¥' +
      Number(n).toLocaleString('zh-CN', {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2,
      })

function ReviewItem({ review, tick, refresh, alert, advice }) {
  const [editing, edit] = useState(false)
  const [note, setNote] = useState(review.note || '')
  const [pending, submit] = useState(false)
  const [message, setMessage] = useState('')
  const [stale, markStale] = useState(false)
  const [state, choose] = useState(review.state === 'closed' ? 'closed' : 'follow_up')
  const id = 'review-' + review.id
  async function save(event) {
    event.preventDefault()
    if (!note.trim() || pending || stale) return
    submit(true)
    setMessage('')
    try {
      const res = await fetch('/api/review', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          id: review.id,
          state,
          note: note.trim(),
          version: review.version,
          tick,
        }),
      })
      if (res.status === 409) {
        markStale(true)
        setMessage('数据或复核状态已更新，未提交本次修改。请刷新日报，核对最新证据。')
        return
      }
      if (!res.ok) {
        const detail = (await res.json().catch(() => null))?.detail
        setMessage(typeof detail === 'string' ? detail : '保存失败，请核对备注后重试。')
        return
      }
      await refresh()
      edit(false)
    } catch {
      setMessage('连接中断，请刷新确认复核状态后再试。')
    } finally {
      submit(false)
    }
  }
  return (
    <article className="dw-review">
      <div className="dw-review-top">
        <span className={'dw-kind ' + review.kind}>
          {review.kind === 'monitor' ? '工艺' : '审计'}
        </span>
        <strong>{review.title}</strong>
        <span className="dw-first">{alert ? alert.time.slice(11) + ' 触发' : review.ref}</span>
        <span className={'dw-status ' + review.state}>{states[review.state] || review.state}</span>
        {refresh && (
          <button
            type="button"
            className="link dw-noprint"
            disabled={pending}
            aria-expanded={editing}
            aria-controls={id}
            onClick={() => {
              edit(!editing)
              setMessage('')
              markStale(false)
            }}
          >
            {editing ? (
              <>
                收起
                <X size={14} />
              </>
            ) : (
              <>
                {review.state === 'open' ? '复核' : '更新'}
                <ChevronDown size={14} />
              </>
            )}
          </button>
        )}
      </div>
      <div className="dw-review-detail">{review.detail}</div>
      {advice && (
        <div className="dw-print dw-review-advice">
          <b>建议</b>　{advice}
        </div>
      )}
      {review.note && (
        <div className="dw-note">
          <b>复核备注</b>　{review.note}
          {review.updated_at && <time>{review.updated_at}</time>}
        </div>
      )}
      {editing && (
        <form className="dw-edit dw-noprint" onSubmit={save} id={id}>
          <label htmlFor={id + '-note'}>
            复核备注 <span>{note.length} / 200</span>
          </label>
          <textarea
            id={id + '-note'}
            required
            maxLength={200}
            value={note}
            disabled={pending || stale}
            placeholder="记录已核实的证据、结论或下一步跟进事项"
            onChange={(e) => setNote(e.target.value)}
          />
          {message && <div role="alert">{message}</div>}
          {stale ? (
            <button
              type="button"
              onClick={async () => {
                await refresh()
                edit(false)
              }}
            >
              <RefreshCcw size={15} />
              刷新日报
            </button>
          ) : (
            <div className="row spread wrap">
              <label className="row">
                处理状态
                <select
                  aria-label="处理状态"
                  value={state}
                  disabled={pending}
                  onChange={(e) => choose(e.target.value)}
                >
                  <option value="follow_up">待补证</option>
                  <option value="closed">已复核</option>
                </select>
              </label>
              <button className="primary" disabled={pending || !note.trim()}>
                <Check size={15} />
                {pending ? '提交中…' : '保存复核'}
              </button>
            </div>
          )}
        </form>
      )}
    </article>
  )
}

const short = {
  progress: '完成率',
  process: '超时工单',
  quality: '不良盘率',
  resource: '设备利用率',
  cost: '抽检均价',
}
const units = (v) => Number(v).toLocaleString('zh-CN', { maximumFractionDigits: 2 })
const price = (v) =>
  (v < 0 ? '−' : '') + (Number.isInteger(v) ? '¥' + units(Math.abs(v)) : money(Math.abs(v)))
const val = (m) => (m.id === 'cost' ? '¥' + m.value.toFixed(2) : m.value + m.unit)
const limit = (m) => (m.direction === 'above' ? '≤ ' : '≥ ') + m.target + m.unit

function Mini({ item, index }) {
  const pts = item.history.map((h) => h.value)
  const low = Math.min(...pts),
    high = Math.max(...pts)
  const points = pts.map((v, i) => [
    2 + i * 5.35,
    high === low ? 10 : 17 - ((v - low) / (high - low)) * 14,
  ])
  return (
    <svg
      viewBox="0 0 64 20"
      width="64"
      height="20"
      aria-hidden="true"
      className={'dw-mini c' + index}
    >
      <polygon
        fill="currentColor"
        fillOpacity="0.1"
        points={[[2, 20], ...points, [61, 20]].join(' ')}
      />
      <polyline
        fill="none"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinejoin="round"
        points={points.join(' ')}
      />
      <circle cx={points.at(-1)[0]} cy={points.at(-1)[1]} r="2" fill="currentColor" />
    </svg>
  )
}

function Budget({ a, recalc, busy }) {
  const over = a.headroom < 0,
    used = (a.spent / a.budget) * 100
  const extent = Math.max(a.budget * 1.045, a.forecast * 1.035)
  const width = (v) => ({ width: (100 * v) / extent + '%' })
  const future = Math.min(Math.max(0, a.balance), a.forecast - a.spent)
  const safe =
    a.price_ceiling != null && a.price_ceiling >= Math.max(30, a.fixed_price) && a.price_ceiling <= 90
  return (
    <section className="dw-budget">
      <div className="dw-head">
        <h2>
          <CircleDollarSign size={18} />
          季度预算
        </h2>
        <span>
          {a.quarter}　·　{a.department}
        </span>
      </div>
      <div className="dw-moneyrow">
        <div>
          <div className="dw-hint">预计{over ? '超支' : '结余'}</div>
          <strong className={over ? 'overrun' : ''}>{price(Math.abs(a.headroom))}</strong>
        </div>
        <div>
          <div className="dw-hint">季末预计支出</div>
          <strong>{price(a.forecast)}</strong>
        </div>
      </div>
      <div className="dw-cap">
        <div className="dw-rail" aria-hidden="true">
          <div style={width(Math.min(a.spent, a.budget))} />
          <div style={width(future)} />
          {over && <div style={width(-a.headroom)} />}
          <i style={{ left: width(a.budget).width }} />
        </div>
        <div className="dw-head">
          <span>已用 {units(used)}%</span>
          <span>预算 {price(a.budget)}</span>
        </div>
      </div>
      <div className="dw-booked">
        <span>
          <i className="dw-dot" />
          已入账 <b>{price(a.spent)}</b>
        </span>
        <span>
          <i className="dw-dot planned" />
          剩余计划 <b>{price(Math.round((a.forecast - a.spent) * 100) / 100)}</b>
        </span>
        <span>
          余额 <b>{price(a.balance)}</b>
        </span>
      </div>
      <div className="dw-plan">
        <div>
          <b>剩余 {a.remaining} 块</b>　单盘 {money(a.old_price)} → {money(a.price)}
        </div>
        <div>
          原方案 {price(a.old_forecast)}，预计支出
          {a.delta === 0 ? '不变' : (a.delta > 0 ? '增加 ' : '减少 ') + price(Math.abs(a.delta))}
        </div>
        {a.balance < 0 ? (
          <div>账面已超预算，需先核对费用。</div>
        ) : (
          <div>
            按现价最多拆 <b>{a.capacity} 块</b>
            {a.price_ceiling != null && (
              <>
                ，维持计划须 ≤ <b>{money(a.price_ceiling)}</b> / 块
              </>
            )}
          </div>
        )}
        {a.price_ceiling != null && a.price_ceiling < a.fixed_price && (
          <div>单价上限低于人工与设备费，仅调材料费无法满足预算。</div>
        )}
      </div>
      {recalc && (
        <div className="dw-actions dw-noprint">
          {over && safe && (
            <button disabled={busy} onClick={() => recalc({ price: a.price_ceiling })}>
              按上限试算 <ArrowRight size={14} />
            </button>
          )}
          {a.price !== a.old_price && a.old_price >= 30 && a.old_price <= 90 && (
            <button disabled={busy} onClick={() => recalc({ price: a.old_price })}>
              按原价试算
            </button>
          )}
          <a href="#audit">
            调整方案 <ArrowRight size={14} />
          </a>
        </div>
      )}
      {a.unposted?.items.length ? (
        <div className="dw-hint">
          若 {a.unposted.items.length} 张未入账工单另计，预留 {money(a.unposted.amount)} 后预计
          {a.unposted.headroom < 0 ? '超支' : '结余'} {money(Math.abs(a.unposted.headroom))}。
        </div>
      ) : (
        <div className="dw-print">假设无其他新增支出。仅重估未拆检计划。</div>
      )}
    </section>
  )
}

export default function Report({ data, refresh, ask, recalc, busy }) {
  const [saved, show] = useState(null)
  const [versions, list] = useState([])
  const [error, fail] = useState('')
  const [loading, load] = useState(false)
  useEffect(() => {
    let current = true
    show(null)
    fetch('/api/reports')
      .then((r) => {
        if (!r.ok) throw Error()
        return r.json()
      })
      .then((items) => {
        if (current) list(items)
      })
      .catch(() => {
        if (current) fail('历史目录加载失败，请刷新。')
      })
    return () => {
      current = false
    }
  }, [data.report.id])
  async function choose(id) {
    fail('')
    if (!id) {
      show(null)
      return
    }
    load(true)
    try {
      const res = await fetch('/api/reports/' + id)
      const doc = await res.json()
      if (!res.ok || doc.dataset_id !== data.report.dataset_id) throw Error()
      show({
        ...doc,
        id,
        csv_url: '/api/reports/' + id + '.csv',
        xlsx_url: '/api/reports/' + id + '.xlsx',
      })
    } catch {
      fail('该快照不可用，请确认当前数据版本。')
    } finally {
      load(false)
    }
  }
  const r = saved || data.report,
    a = saved?.audit || data.audit,
    tick = data.tick
  const [choice, pick] = useState('quality')
  const metrics = r.lines[0].metrics
  const items = r.lines.map((l) => l.metrics.find((m) => m.id === choice))
  const alerts = r.lines.flatMap((l) => l.alerts)
  const active = r.reviews.filter((v) => v.state !== 'closed')
  const pendingAudit = active.filter((v) => v.kind === 'audit').length
  const separateReviews = r.reviews.length > 5
  const sum = (key) => r.lines.reduce((n, l) => n + l.counts[key], 0)
  const defects = sum('defects'),
    done = sum('completed'),
    plan = sum('plan')
  // Archives contain the original counts but no combined history. Use the same tie rule as the monitor.
  const rate = (key, n, total) => {
    if (!total) return '—'
    if (!saved) return units(data.overview_history[key].at(-1))
    return ((100 * n) / total).toLocaleString('zh-CN', {
      maximumFractionDigits: 2,
      roundingMode: 'halfEven',
    })
  }
  const matching = alerts.filter((v) => v.metric === choice)
  const severe = alerts.filter((v) => v.severity === 'high').length
  const selected = items[0]
  const start = selected.history[0].time
  return (
    <div
      className={
        'dw-report' + (saved ? ' dw-reading' : '') + (separateReviews ? ' dw-with-review-sheet' : '')
      }
    >
      <div className="dw-top">
        <div>
          <div className="brand-label dw-noprint" aria-hidden="true">
            DAILY REPORT
          </div>
          <h1>工艺与预算综合日报</h1>
          <div className="dw-stamp">
            <CalendarDays size={15} aria-hidden="true" />
            <time dateTime={r.as_of.replace(' ', 'T')}>{r.as_of}</time>
            <i /> {r.source}
          </div>
        </div>
        <div className="dw-actions dw-noprint">
          <label className="dw-past">
            <select
              aria-label="历史日报"
              disabled={loading || busy}
              value={saved?.id || ''}
              onChange={(e) => choose(e.target.value)}
            >
              <option value="">{saved ? '返回当前日报' : '历史日报'}</option>
              {versions
                .filter((s) => s.id !== data.report.id)
                .map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.as_of.slice(11)}　{price(s.price)} × {s.remaining}　·　{s.id.slice(-6)}
                  </option>
                ))}
              {versions.length < 2 && (
                <option disabled value="none">
                  推进窗口或试算后可回看
                </option>
              )}
            </select>
            <ChevronDown size={14} />
          </label>
          <a className="dw-secondary" href={r.csv_url} download>
            <ArrowDownToLine size={15} />
            下载 CSV
          </a>
          <a className="dw-secondary" href={r.xlsx_url} download>
            <FileSpreadsheet size={16} />
            导出 Excel
          </a>
          <button className="primary" onClick={() => window.print()}>
            <Printer size={16} />
            打印 / 保存 PDF
          </button>
        </div>
        <div className="dw-print">DriveWatch　 /　{r.id}</div>
      </div>

      {error && <div role="alert">{error}</div>}
      {saved && (
        <div className="dw-archive">
          历史快照　{saved.id}　·　只读
          <button className="link dw-noprint" onClick={() => choose('')}>
            返回当前日报
          </button>
        </div>
      )}
      <section className="dw-ribbon">
        <div>
          <span>
            <HardDrive size={17} aria-hidden="true" />
            本窗完检
          </span>
          <strong>
            {units(done)} <small>块</small>
          </strong>
          <span>
            计划 {plan} 块　·　完成 {plan > 0 ? rate('progress', done, plan) + '%' : '—'}
          </span>
        </div>
        <div>
          <span>
            <ScanLine size={17} aria-hidden="true" />
            两线合并不良盘率
          </span>
          <strong>
            {rate('quality', defects, done)}
            {done > 0 && <small className="dw-percent">%</small>}
          </strong>
          <span>
            不良 {defects} 块　/　完检 {done} 块
          </span>
        </div>
        <div>
          <span>
            <AlertTriangle size={17} aria-hidden="true" />
            活动预警
          </span>
          <strong>
            {alerts.length} <small>条</small>
          </strong>
          <span>
            {severe} 条高优先　·　{alerts.length - severe} 条一般
          </span>
        </div>
        <div>
          <span>
            <ClipboardCheck size={17} aria-hidden="true" />
            待复核及补证
          </span>
          <strong>
            {active.length} <small>项</small>
          </strong>
          <span>
            工艺 {active.length - pendingAudit} 项　·　审计 {pendingAudit} 项
          </span>
        </div>
      </section>

      <div className="dw-grid">
        <section className="panel dw-trend">
          <div className="dw-head">
            <h2>
              <Activity size={18} />
              产线趋势
            </h2>
            <span>
              {start} – {r.as_of.slice(-5)}　·　每 10 分钟
            </span>
          </div>
          <div className="dw-switch dw-noprint" role="group" aria-label="切换趋势指标">
            {['quality', 'process', 'resource', 'progress', 'cost'].map((id) => (
              <button type="button" key={id} aria-pressed={choice === id} onClick={() => pick(id)}>
                {short[id]}
              </button>
            ))}
          </div>
          <div className="dw-key">
            <b className="dw-print">{short[choice]}</b>
            {items.map((m, i) => (
              <span key={i}>
                <i className={'dw-dot c' + i} />
                {r.lines[i].line} <b>{val(m)}</b>
              </span>
            ))}
            <span>
              <i className="dw-dash" />
              目标 {limit(selected)}
            </span>
          </div>
          <ShiftTrend items={items} />
          <div className={'dw-story ' + (matching.length ? 'warning' : '')}>
            {matching.length ? <AlertTriangle size={15} /> : <CheckCircle2 size={15} />}
            {matching.length
              ? matching
                  .map(
                    (v) =>
                      v.line +
                      ' 自 ' +
                      v.time.slice(-5) +
                      ' 起越界，' +
                      items[r.lines.findIndex((l) => l.line === v.line)].detail,
                  )
                  .join('。')
              : '本窗两条产线的' + short[choice] + '均在目标范围内。'}
          </div>
        </section>
        <Budget a={a} recalc={saved ? null : recalc} busy={busy} />
        <section className="panel dw-matrix">
          <div className="dw-head">
            <h2>
              <Gauge size={18} />
              产线对照
            </h2>
            <span>单线判定　·　箭头标示越界方向</span>
          </div>
          <div className="dw-mrow labels">
            <span>当前窗口</span>
            <span>目标</span>
            {r.lines.map((l, i) => (
              <span key={l.line}>
                <i className={'dw-dot c' + i} />
                {l.line}
              </span>
            ))}
          </div>
          {metrics.map((metric, idx) => (
            <button
              type="button"
              className={'dw-mrow ' + (metric.id === choice ? 'selected' : '')}
              key={metric.id}
              aria-pressed={metric.id === choice}
              onClick={() => pick(metric.id)}
              title={'查看' + short[metric.id] + '趋势'}
            >
              <span>{short[metric.id]}</span>
              <span>{limit(metric)}</span>
              {r.lines.map((l, i) => {
                const m = l.metrics[idx]
                return (
                  <span
                    key={l.line}
                    className={m.status === 'warn' ? 'dw-breach' : ''}
                    title={m.detail}
                  >
                    <Mini item={m} index={i} />
                    <b>{val(m)}</b>
                    {m.status === 'warn' && <i>{m.direction === 'above' ? '↑' : '↓'}</i>}
                  </span>
                )
              })}
            </button>
          ))}
          <div className="dw-hint">抽检均价仅供工艺监控，不重复计入季度总账。</div>
        </section>
        <section className="panel dw-ledger">
          <div className="dw-head">
            <h2>
              <Layers size={17} />
              本季累计支出
            </h2>
            <span>截至 {a.as_of}</span>
          </div>
          <div className="dw-key">
            <span>
              <i className="dw-dot c0" />
              拆检入账 <b>{price(a.booked)}</b>
            </span>
            <span>
              <i className="dw-dot c1" />
              其他支出 <b>{price(a.other)}</b>
            </span>
          </div>
          <LedgerTrend daily={r.daily} budget={a.budget} />
          <div className="dw-costs">
            {a.breakdown.map((v) => (
              <div key={v.name}>
                {v.name}
                <b>{price(v.amount)}</b>
              </div>
            ))}
          </div>
        </section>
      </div>

      <section className="panel dw-paths">
        <div className="dw-head">
          <h2>
            <Link2 size={18} />
            异常转检追溯
          </h2>
          <span>按转检单关联　·　费用仅计入一次</span>
        </div>
        {r.links.length ? (
          r.links.map((l, i) => (
            <div className="dw-path" key={i}>
              <div>
                <b>
                  {l.line}　{l.reason.split(' · ')[0]}
                </b>
                <small>{l.source_id}</small>
              </div>
              <ArrowRight size={15} />
              <div>
                <b>{l.job}</b>
                <small>盘号 {l.drive}</small>
              </div>
              <ArrowRight size={15} />
              <div>
                <b>{l.ref}</b>
                <small>{l.status}</small>
              </div>
              <div>
                <b>{money(l.amount)}</b>
                <small>本单入账</small>
              </div>
              {!saved && (
                <button
                  className="link dw-noprint"
                  onClick={() => ask('audit', '复核 ' + l.drive + ' 的费用和凭证')}
                >
                  查凭证 <ArrowRight size={14} />
                </button>
              )}
            </div>
          ))
        ) : (
          <div className="dw-zero">当前快照没有明确的转检记录。</div>
        )}
      </section>
      {separateReviews && (
        <div className="dw-print dw-review-summary">
          <strong>人工复核清单见下页</strong>
          <span>
            待处理　工艺 {active.length - pendingAudit} 项　·　审计 {pendingAudit} 项
          </span>
          <span>数据版本 {r.dataset_id}</span>
        </div>
      )}
      <section className="panel dw-follow">
        {separateReviews && (
          <div className="dw-print dw-review-sheet-heading">
            <div className="dw-top">
              <div>
                <div className="dw-stamp">
                  {r.as_of}　·　{r.source}　·　{a.department}
                </div>
                <h2>人工复核清单</h2>
              </div>
              <div className="dw-review-version">
                <div>DriveWatch　 /　{r.id}</div>
                <div>数据版本　{r.dataset_id}</div>
              </div>
            </div>
            <div className="dw-head">
              <strong>
                待复核 {r.reviews.filter((v) => v.state === 'open').length} 项　·　待补证{' '}
                {r.reviews.filter((v) => v.state === 'follow_up').length} 项　·　已复核{' '}
                {r.reviews.length - active.length} 项
              </strong>
              <span>建议仅供核查　·　证据变化后重新复核</span>
            </div>
          </div>
        )}
        <div className="dw-head">
          <h2>
            <ClipboardCheck size={18} />
            人工复核
          </h2>
          <span>
            已复核 {r.reviews.length - active.length} / {r.reviews.length} 项　·　证据变化后重新复核
          </span>
        </div>
        {r.reviews.length ? (
          r.reviews.map((v) => {
            const alert = v.kind === 'monitor' && alerts.find((x) => x.id === v.ref)
            const evidence = alert || a.findings?.find((x) => x.id === v.ref)
            return (
              <ReviewItem
                key={r.id + v.id + '-' + v.version}
                review={v}
                alert={alert}
                advice={separateReviews && evidence?.action}
                tick={tick}
                refresh={saved ? null : refresh}
              />
            )
          })
        ) : (
          <div className="dw-zero">当前没有待复核事项。</div>
        )}
      </section>
      <div className="dw-id">
        快照 {r.id}　·　数据版本 {r.dataset_id}　·　仅列已保存的结论
      </div>
    </div>
  )
}
