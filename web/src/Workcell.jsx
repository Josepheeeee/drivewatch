import React, { useState, useEffect, useRef, useLayoutEffect } from 'react'
import { init, use, graphic } from 'echarts/core'
import { LineChart, BarChart } from 'echarts/charts'
import { GridComponent, TooltipComponent } from 'echarts/components'
import { SVGRenderer } from 'echarts/renderers'
import {
  ArrowRight,
  ArrowUpRight,
  CircleAlert,
  CircleCheck,
  X,
  HardDrive,
  ScanLine,
  ReceiptText,
  TriangleAlert,
  FastForward,
  RotateCcw,
} from 'lucide-react'
import { Banner } from './Brand'
use([LineChart, BarChart, GridComponent, TooltipComponent, SVGRenderer])

const fmt = (v) => Number(v).toLocaleString('zh-CN', { maximumFractionDigits: 2 })
const cny = (n) =>
  '¥' + Math.abs(n).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
const metricNames = {
  quality: '不良率',
  resource: '设备利用率',
  process: '超时工单',
  cost: '抽检均价',
  progress: '完成率',
}
export function useGet(path) {
  const [result, write] = useState({})
  const [serial, again] = useState(0)
  useEffect(() => {
    if (!path) return
    const job = new AbortController()
    write({ path })
    fetch('/api/' + path, { signal: job.signal })
      .then(async (res) => {
        const val = await res.json()
        if (!res.ok)
          throw Error(typeof val.detail === 'string' ? val.detail : '未能读取，请检查输入文件')
        if (!job.signal.aborted) write({ path, value: val })
      })
      .catch((e) => {
        if (!job.signal.aborted) write({ path, error: e.message })
      })
    return () => job.abort()
  }, [path, serial])
  return { ...(result.path === path ? result : {}), retry: () => again((n) => n + 1) }
}
function Pending({ result }) {
  return (
    <div className="wc-pending">
      {result.error ? (
        <>
          <TriangleAlert size={18} />
          {result.error}
          <button onClick={result.retry}>重试</button>
        </>
      ) : (
        <>正在核对数据…</>
      )}
    </div>
  )
}
function Chart({ options, label }) {
  const ref = useRef(null)
  useLayoutEffect(() => {
    const host = ref.current
    const chart = init(host, null, { renderer: 'svg' })
    chart.setOption(options)
    const obs = new ResizeObserver(() => chart.resize({ animation: { duration: 0 } }))
    obs.observe(host)
    const last = options.xAxis.data.length - 1
    let index = last
    function move(event) {
      if (last < 0) return
      const positions = { ArrowLeft: index - 1, ArrowRight: index + 1, Home: 0, End: last }
      if (!Object.hasOwn(positions, event.key)) return
      event.preventDefault()
      index = Math.max(0, Math.min(last, positions[event.key]))
      chart.dispatchAction({ type: 'showTip', seriesIndex: 0, dataIndex: index })
    }
    const hide = () => chart.dispatchAction({ type: 'hideTip' })
    host.addEventListener('keydown', move)
    host.addEventListener('blur', hide)
    return () => {
      host.removeEventListener('keydown', move)
      host.removeEventListener('blur', hide)
      obs.disconnect()
      chart.dispose()
    }
  }, [options])
  return (
    <div
      ref={ref}
      className="wc-chart"
      tabIndex={0}
      role="img"
      aria-label={label + '，使用左右方向键查看各时间点'}
    />
  )
}
function axes(stamps, night) {
  const textColor = night ? '#adb4b7' : '#676e72'
  const line = night ? '#36393b' : '#e1e4e2'

  return {
    animation: false,
    grid: { left: 38, top: 13, right: 23, bottom: 27, outerBoundsMode: 'none' },
    textStyle: { fontFamily: '-apple-system, PingFang SC, sans-serif' },
    tooltip: {
      trigger: 'axis',
      confine: true,
      backgroundColor: '#171b18',
      textStyle: { color: '#fff', fontSize: 12 },
      borderWidth: 0,
    },
    xAxis: {
      type: 'category',
      data: stamps,
      boundaryGap: false,
      axisTick: { show: false },
      axisLine: { lineStyle: { color: line } },
      axisLabel: {
        fontSize: 12,
        color: textColor,
        hideOverlap: true,
        showMaxLabel: true,
        margin: 10,
      },
    },
    yAxis: {
      type: 'value',
      min: 0,
      splitNumber: 4,
      splitLine: { lineStyle: { color: line, type: 'dashed' } },
      axisLabel: { fontSize: 12, color: textColor, formatter: (v) => fmt(v) + '%' },
    },
  }
}
function Lines({ lines, metric, night }) {
  const colors = night ? ['#83d856', '#4abde6'] : ['#5aaa36', '#008fbc']

  const items = lines.map((s) => s.metrics.find((m) => m.id === metric))
  const m = items[0],
    t = m.history.map((v) => v.time)
  const opts = axes(t, night)
  opts.yAxis.axisLabel.formatter = (v) => fmt(v) + (m.unit === '%' ? '%' : '')
  if (m.id === 'process') opts.yAxis.minInterval = 1
  if (m.id === 'resource' || m.id === 'progress')
    opts.yAxis.min = Math.max(
      0,
      Math.floor(Math.min(m.target, ...items.flatMap((i) => i.history.map((x) => x.value))) / 10) *
        10 -
        10,
    )
  opts.tooltip.valueFormatter = (v) => fmt(v) + m.unit
  opts.series = items.map((item, i) => {
    const color = colors[i]
    return {
      name: lines[i].line,
      data: item.history.map((p) => ({
        value: p.value,
        symbolSize: p === item.history.at(-1) ? 11 : 7,
        itemStyle:
          p === item.history.at(-1) ? { borderColor: color + '30', borderWidth: 8 } : undefined,
      })),
      type: 'line',
      symbol: 'circle',
      showAllSymbol: true,
      itemStyle: { color, borderWidth: 1.6, borderColor: night ? '#191b1c' : '#fff' },
      lineStyle: { color, width: 2.5 },
      areaStyle: i
        ? undefined
        : {
            color: new graphic.LinearGradient(0, 0, 0, 1, [
              { offset: 0, color: color + '38' },
              { offset: 1, color: color + '06' },
            ]),
          },
    }
  })
  opts.series.push({
    type: 'line',
    name: '单线阈值',
    data: t.map(() => m.target),
    silent: true,
    symbol: 'none',
    itemStyle: { color: '#db8050' },
    lineStyle: { width: 1.3, type: 'dashed', color: '#db8050' },
  })
  return (
    <>
      <div className="legend">
        {items.map((x, i) => (
          <span key={i} className={i ? 'two' : ''}>
            <i />
            {lines[i].line}{' '}
            <strong>
              {x.value}
              {x.unit}
            </strong>
          </span>
        ))}
        <span className="limit">
          <i />
          单线{m.direction === 'above' ? '上限' : '下限'} {m.target}
          {m.unit}
        </span>
      </div>
      <Chart options={opts} label={m.name + '分线趋势'} />
    </>
  )
}
const head = (title, description, controls) => (
  <div className="wc-head">
    <div>
      <h1>{title}</h1>
      <div>{description}</div>
    </div>
    <div className="wc-control">{controls}</div>
  </div>
)
function Kpis({ lines, audit: a, alerts, drill, history }) {
  const sum = (key) => lines.reduce((s, line) => s + line.counts[key], 0)
  const completed = sum('completed'),
    defects = sum('defects'),
    plan = sum('plan')
  const high = alerts.filter((v) => v.severity === 'high').length
  const stats = [
    [
      HardDrive,
      '完检数量',
      fmt(completed),
      '块',
      <>
        计划完成率 <span className="em">{plan ? fmt(history.progress.at(-1)) + '%' : '—'}</span>
      </>,
      'progress',
    ],
    [
      ScanLine,
      '合并不良率',
      completed ? fmt(history.quality.at(-1)) : '—',
      completed ? '%' : '',
      <>
        不良 {defects} 块<span className="sep">/</span>完检 {completed} 块
      </>,
      'quality',
    ],
    [
      TriangleAlert,
      '工艺预警',
      alerts.length,
      '项',
      <>
        高优先级 {high} 项<span className="sep">·</span>一般 {alerts.length - high} 项
      </>,
      null,
    ],
    [
      ReceiptText,
      a.headroom < 0 ? '预计季末超支' : '预计季末结余',
      <>
        <span className="currency">¥</span>
        {cny(a.headroom).slice(1)}
      </>,
      '',
      <>
        剩余 {a.remaining} 块<span className="sep">×</span>
        {cny(a.price)} / 块
      </>,
      null,
    ],
  ]
  return (
    <section className="kpis" aria-label="生产与预算指标">
      <div className="frame statgrid">
        {stats.map(([Icon, title, value, unit, sub, metric], i) => (
          <a
            className="kpi"
            key={title}
            href={i === 3 ? '#audit' : '#monitor'}
            onClick={
              i !== 3
                ? (e) =>
                    drill(
                      e,
                      metric || alerts[0]?.metric || 'quality',
                      metric ? 'ALL' : alerts[0]?.line || 'ALL',
                    )
                : undefined
            }
          >
            <div className="smalltitle">
              <Icon size={18} />
              {title}
            </div>
            <div className="val">
              {value}
              {unit && <small className={unit === '%' ? 'percent' : ''}>{unit}</small>}
            </div>
            <div className="sub">{sub}</div>
          </a>
        ))}
      </div>
    </section>
  )
}

function LinePanel({ lines, drill, night }) {
  const [metric, pick] = useState('quality')
  const alerts = lines.flatMap((l) => l.alerts).filter((v) => v.metric === metric)
  const notes = alerts.map((alert) => {
    const active = lines.find((l) => l.line === alert.line).metrics.find((m) => m.id === metric)
    const count = active.history.length - 1 - active.history.findLastIndex((p) => !p.warn)
    const duration = count > 1 && count < active.history.length ? '连续 ' + count + ' 个窗口' : ''
    return {
      line: alert.line,
      text:
        alert.line +
        ' 自 ' +
        alert.time.slice(-5) +
        ' 起' +
        duration +
        '超限，' +
        active.detail +
        '。',
    }
  })
  if (!notes.length)
    notes.push({ line: 'ALL', text: '两条产线的' + metricNames[metric] + '均在目标范围内。' })
  return (
    <section className="panel plotbox">
      <div className="sectionhead">
        <h2>产线趋势</h2>
        <div className="chart-tab" role="group" aria-label="选择趋势指标">
          {Object.entries(metricNames).map(([key, name]) => (
            <button
              key={key}
              onClick={() => pick(key)}
              aria-pressed={key === metric}
              className={metric === key ? 'selected' : ''}
            >
              {name}
            </button>
          ))}
        </div>
      </div>
      <Lines metric={metric} lines={lines} night={night} />
      {notes.map(({ line, text }) => (
        <div key={line} className="note">
          {line !== 'ALL' ? <CircleAlert size={17} /> : <CircleCheck className="ok" size={17} />}
          <span>{text}</span>
          <a className="link" href="#monitor" onClick={(e) => drill(e, metric, line)}>
            核对明细 <ArrowRight size={17} />
          </a>
        </div>
      ))}
    </section>
  )
}

function BudgetPanel({ audit: a }) {
  const used = a.spent / a.budget,
    over = a.headroom < 0
  return (
    <section className="panel quarter">
      <div className="sectionhead">
        <h2>季度预算</h2>
        <span className="quarter-label">{a.quarter}</span>
      </div>
      <div className="balance">
        <div className="circle">
          <svg viewBox="0 0 140 140" aria-hidden="true">
            <circle cx="70" cy="70" r="62" fill="none" stroke="var(--slot)" strokeWidth="12" />
            <circle
              cx="70"
              cy="70"
              r="62"
              fill="none"
              stroke={used > 1 ? 'var(--red)' : 'var(--brand)'}
              strokeWidth="12"
              pathLength="100"
              strokeDasharray={Math.min(100, used * 100) + ' 100'}
              transform="rotate(-90 70 70)"
            />
          </svg>
          <div className="rate">
            <strong>
              {(100 * used).toFixed(1)}
              <small>%</small>
            </strong>
            <span>已使用</span>
          </div>
        </div>
        <div className="bill">
          <div>
            <p>已入账</p>
            <strong>{cny(a.spent)}</strong>
          </div>
          <div>
            <p>{a.balance < 0 ? '账面超支' : '账面余额'}</p>
            <strong className={a.balance < 0 ? 'wc-negative' : ''}>{cny(a.balance)}</strong>
          </div>
        </div>
      </div>
      <div className="money-lines">
        <div className="between">
          <span>部门预算</span>
          <b>{cny(a.budget)}</b>
        </div>
        <div className="between">
          <span>季末预计支出</span>
          <b>{cny(a.forecast)}</b>
        </div>
        <div className="between over">
          <span>{over ? '预计超支' : '预计结余'}</span>
          <b className={over ? 'bad' : 'good'}>{cny(a.headroom)}</b>
        </div>
      </div>
      <div className="between budget-action">
        <span className="dim">
          {a.price_ceiling == null
            ? '当前余额可拆 ' + a.capacity + ' 块'
            : '单盘成本上限 ' + cny(a.price_ceiling)}
        </span>
        <a href="#audit" className="link">
          调整试算 <ArrowRight size={17} />
        </a>
      </div>
    </section>
  )
}

function ReviewQueue({ data, alerts, drill, ask, trace }) {
  const r = data.report
  const pending = new Set(
    r.reviews.filter((v) => v.state !== 'closed').map((v) => v.kind + ':' + v.ref),
  )
  const process = alerts.filter((v) => pending.has('monitor:' + v.id))
  const findings = data.audit.findings.filter((v) => pending.has('audit:' + v.id))
  const [scope, choose] = useState(process.length || !findings.length ? 'monitor' : 'audit')
  const monitor = scope === 'monitor',
    rows = monitor ? process : findings
  const headings = monitor
    ? ['产线', '异常指标', '当前值', '目标', '首次触发', '建议操作', '优先级', '']
    : ['记录', '审计疑点', '盘号', '涉及金额', '建议操作', '']
  return (
    <section className="panel queue">
      <div className="sectionhead">
        <div className="controls">
          <h2>待复核事项</h2>
          <div className="pipe" />
          <div className="seg" role="group" aria-label="复核类型">
            {[
              ['monitor', '工艺预警', process.length],
              ['audit', '审计疑点', findings.length],
            ].map(([id, name, count]) => (
              <button
                key={id}
                className={id === scope ? 'selected' : ''}
                aria-pressed={id === scope}
                onClick={() => choose(id)}
              >
                {name} <sup>{count}</sup>
              </button>
            ))}
          </div>
        </div>
        {r.links.length > 0 ? (
          <button className="link" onClick={() => trace.current?.focus()}>
            转检追溯 <ArrowRight size={16} />
          </button>
        ) : (
          <a className="link" href="#report">
            查看日报 <ArrowRight size={16} />
          </a>
        )}
      </div>
      {!rows.length ? (
        <div className="wc-pending">
          <CircleCheck size={17} />
          暂无待复核的{monitor ? '工艺预警' : '审计疑点'}
        </div>
      ) : (
        <div className="tabwrap">
          <table data-scope={scope}>
            <thead>
              <tr>
                {headings.map((h) => (
                  <th key={h} scope="col">
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="wc-list">
              {rows.map((v) => {
                const m =
                  monitor &&
                  r.lines.find((l) => l.line === v.line).metrics.find((m) => m.id === v.metric)
                return (
                  <tr key={v.id}>
                    {monitor ? (
                      <>
                        <td>{v.line}</td>
                        <td>
                          <button className="incident" onClick={(e) => drill(e, v.metric, v.line)}>
                            {v.title.replace(v.line + ' ', '')}
                          </button>
                        </td>
                        <td>
                          <strong>
                            {m.value}
                            {m.unit}
                          </strong>
                        </td>
                        <td>
                          {m.direction === 'above' ? '≤' : '≥'} {m.target}
                          {m.unit}
                        </td>
                        <td>{v.time.slice(-5)}</td>
                        <td title={v.action}>{v.action.split(/[，。]/)[0]}</td>
                        <td>
                          <span className={'flag ' + (v.severity === 'high' ? '' : 'med')}>
                            <i />
                            {v.severity === 'high' ? '高' : '一般'}
                          </span>
                        </td>
                      </>
                    ) : (
                      <>
                        <td>{v.id}</td>
                        <td>{v.title}</td>
                        <td>{v.drive}</td>
                        <td>{v.amount == null ? '—' : cny(v.amount)}</td>
                        <td>{v.action}</td>
                      </>
                    )}
                    <td>
                      {monitor ? (
                        <a
                          href="#monitor"
                          className="link"
                          onClick={(e) => drill(e, v.metric, v.line)}
                        >
                          查看 <ArrowRight size={15} />
                        </a>
                      ) : (
                        <button
                          className="link"
                          onClick={() =>
                            ask('audit', v.id + ' ' + v.drive + ' ' + v.title + '，应该如何复核？')
                          }
                        >
                          查证 <ArrowRight size={15} />
                        </button>
                      )}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}

function Trace({ links, ask, trace }) {
  const [source, target] = useState('')
  const sample = links.find((x) => x.source_id === source) || links[0]
  return (
    <section className="wc-card wc-route" tabIndex={-1} ref={trace}>
      <div className="wc-title">
        <h2>转检凭证追溯</h2>
        {sample && (
          <select
            aria-label="选择转检来源"
            value={sample.source_id}
            onChange={(e) => target(e.target.value)}
          >
            {links.map((x) => (
              <option key={x.source_id} value={x.source_id}>
                {x.line} · {x.reason.split(' · ')[0]} · {x.source_id.split('-').at(-1)}
              </option>
            ))}
          </select>
        )}
      </div>
      {sample ? (
        <>
          <div className="wc-path">
            {[
              ['源记录', sample.source_id.split('-').at(-1)],
              ['拆检工单', sample.job],
              ['盘号', sample.drive],
              ['总账凭证', sample.ref || sample.status],
            ].map(([k, v], idx) => (
              <React.Fragment key={k}>
                {idx > 0 && <ArrowRight size={16} />}
                <div>
                  <span>{k}</span>
                  <b>{v}</b>
                </div>
              </React.Fragment>
            ))}
            <button
              className="link"
              onClick={() => ask('audit', '复核 ' + sample.drive + ' 的费用和凭证')}
            >
              核对 <ArrowUpRight size={15} />
            </button>
          </div>
          <div className="wc-hint">
            {sample.reason}　·　{sample.status} {sample.amount != null && cny(sample.amount)}
          </div>
        </>
      ) : (
        <div className="wc-pending">当前快照没有关联的转检凭证</div>
      )}
      <a className="link" href="#report">
        前往日报复核 <ArrowRight size={16} />
      </a>
    </section>
  )
}

export function Overview({ data, ask, update, busy, canAdvance, drill, night }) {
  const { report: r, audit } = data
  const trace = useRef(null)
  const alerts = r.lines
    .flatMap((l) => l.alerts)
    .sort((a, b) => Number(b.severity === 'high') - Number(a.severity === 'high'))
  const hist = useGet('history?days=14&line=ALL')
  return (
    <div className="dw-overview">
      <Banner time={r.as_of} />
      <Kpis
        history={data.overview_history}
        lines={r.lines}
        audit={audit}
        alerts={alerts}
        drill={drill}
      />
      <div className="frame">
        <div className="chartgrid">
          <LinePanel lines={r.lines} drill={drill} night={night} />
          <BudgetPanel audit={audit} />
        </div>
        <ReviewQueue data={data} alerts={alerts} ask={ask} drill={drill} trace={trace} />
        <div className="chartgrid">
          <Trace links={r.links} ask={ask} trace={trace} />
          <section className="wc-card">
            <div className="wc-title">
              <h2>缺陷构成</h2>
              <a href="#history" className="link">
                追查批次 <ArrowRight size={16} />
              </a>
            </div>
            {hist.value ? (
              <>
                <Distribution result={hist.value} />
                <div className="wc-hint">
                  {hist.value.start_date.slice(5)} — {hist.value.end_date.slice(5)}
                  　·　历史样本，未计入本窗
                </div>
              </>
            ) : (
              <Pending result={hist} />
            )}
          </section>
        </div>
        {!data.watch_seconds && canAdvance && (
          <div className="row wrap wc-play">
            <span>模拟回放　·　{r.as_of}</span>
            <button onClick={() => update('reset')} disabled={busy}>
              <RotateCcw size={15} />
              重置模拟
            </button>
            <button disabled={busy || data.tick >= 48} onClick={() => update('advance')}>
              <FastForward size={15} />
              {data.tick >= 48 ? '回放已结束' : '推进 10 分钟'}
            </button>
          </div>
        )}
      </div>
    </div>
  )
}
function Distribution({ result }) {
  return (
    <div className="wc-pareto">
      <div>
        共 <b>{fmt(result.summary.defects)}</b> 块不良　/　{fmt(result.summary.completed)} 块完检
      </div>
      {result.pareto.map((v) => (
        <div key={v.code}>
          <span>{v.code}</span>
          <span className="wc-track">
            <i style={{ width: (100 * v.count) / result.summary.defects + '%' }} />
          </span>
          <b>{fmt(v.count)}</b>
          <small>{((100 * v.count) / result.summary.defects).toFixed(1)}%</small>
        </div>
      ))}
    </div>
  )
}
function Batch({ id, close }) {
  const info = useGet('history/batches/' + id)
  const dialog = useRef(null)
  const [failed, toggle] = useState(true)
  useEffect(() => {
    dialog.current.showModal()
  }, [])
  const b = info.value
  return (
    <dialog
      ref={dialog}
      className="wc-batch"
      onCancel={close}
      onClick={(e) => {
        if (e.target === dialog.current) close()
      }}
      aria-label="批次追溯"
    >
      <div>
        <div className="wc-title">
          <div>
            <h2>批次追溯</h2>
            <span>{id}</span>
          </div>
          <button className="icon" aria-label="关闭" onClick={close}>
            <X size={17} />
          </button>
        </div>
        {!b ? (
          <Pending result={info} />
        ) : (
          <>
            <div className="wc-hint">
              {b.date}　·　{b.line}　·　{b.device}　·　完检 {b.completed} 块　·　不良 {b.defects} 块
            </div>
            <label>
              <input type="checkbox" checked={failed} onChange={(e) => toggle(e.target.checked)} />
              仅显示不良盘
            </label>
            <div className="wc-scroll">
              <table>
                <thead>
                  <tr>
                    <th>盘号</th>
                    <th>完检时刻</th>
                    <th>工序</th>
                    <th>结果</th>
                  </tr>
                </thead>
                <tbody>
                  {b.units
                    .filter((row) => !failed || row.defect)
                    .map((row) => (
                      <tr key={row.drive}>
                        <td>{row.drive}</td>
                        <td>{row.time.slice(-8)}</td>
                        <td>{row.operation}</td>
                        <td className={row.defect ? 'wc-negative' : ''}>{row.defect || '合格'}</td>
                      </tr>
                    ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </div>
    </dialog>
  )
}
function HistoryGraph({ result: r, night }) {
  const options = axes(
    r.daily.map((d) => d.date.slice(-5).replace('-', '/')),
    night,
  )
  options.xAxis.boundaryGap = true
  options.tooltip.formatter = (points) => {
    const d = r.daily[points[0].dataIndex]
    return (
      d.date +
      '<br/>完检 ' +
      fmt(d.completed) +
      ' 块<br/>不良 ' +
      d.defects +
      ' 块<br/>不良率 ' +
      d.defect_rate +
      '%'
    )
  }
  options.series = [
    {
      type: 'bar',
      barMaxWidth: 32,
      data: r.daily.map((d) => ({
        value: d.defect_rate,
        itemStyle: {
          color:
            d.defect_rate > r.summary.defect_rate
              ? night
                ? '#83d856'
                : '#5aaa36'
              : night
                ? '#475948'
                : '#c4d9c0',
          borderRadius: [3, 3, 0, 0],
        },
      })),
    },
    {
      type: 'line',
      symbol: 'none',
      lineStyle: { width: 1.5, type: 'dashed', color: night ? '#4abde6' : '#008fbc' },
      data: r.daily.map(() => r.summary.defect_rate),
    },
  ]
  return <Chart label="按天汇总不良盘率" options={options} />
}
export function History({ night }) {
  const [days, period] = useState(58)
  const [line, scope] = useState('ALL')
  const [batch, drill] = useState(null)
  const hist = useGet('history?days=' + days + '&line=' + line)
  const r = hist.value
  return (
    <div className="wc-content">
      {head(
        '历史质量分析',
        r
          ? r.start_date + ' — ' + r.end_date + '　/　独立合成完检记录，按完检日统计'
          : '读取历史快照',
        <>
          <select aria-label="历史产线" value={line} onChange={(e) => scope(e.target.value)}>
            <option value="ALL">两条产线</option>
            <option>L01</option>
            <option>L02</option>
          </select>
          <select aria-label="历史范围" value={days} onChange={(e) => period(Number(e.target.value))}>
            {[7, 14, 30, 58].map((v) => (
              <option key={v} value={v}>
                {v === 58 ? '完整 58 天' : '最近 ' + v + ' 天'}
              </option>
            ))}
          </select>
        </>,
      )}
      {!r ? (
        <Pending result={hist} />
      ) : (
        <>
          <div className="wc-facts">
            {[
              ['完检盘数', fmt(r.summary.completed)],
              ['不良盘数', fmt(r.summary.defects)],
              ['加权不良率', r.summary.defect_rate + '%'],
              ['覆盖设备', r.devices.length + ' 台'],
            ].map(([title, value]) => (
              <div key={title}>
                <span>{title}</span>
                <b>{value}</b>
              </div>
            ))}
          </div>
          <div className="wc-grid">
            <section className="wc-card">
              <div className="wc-title">
                <h2>每日不良盘率</h2>
                <span>虚线为所选时段整体不良率 {r.summary.defect_rate}%</span>
              </div>
              <HistoryGraph result={r} night={night} />
              <div className="wc-hint">
                亮绿色表示当日不良率高于所选时段的整体水平，生产预警另按 10 分钟窗口判定。
              </div>
            </section>
            <section className="wc-card">
              <div className="wc-title">
                <h2>缺陷分布</h2>
                <span>按不良盘数排序</span>
              </div>
              <Distribution result={r} />
            </section>
          </div>
          <section className="wc-card wc-data">
            <div className="wc-title">
              <h2>高不良率批次</h2>
              <span>按设备与两小时区间分批　·　前 10 批</span>
            </div>
            <div className="wc-scroll">
              <table>
                <thead>
                  <tr>
                    {['批次', '日期', '产线', '设备', '完检量', '不良数', '不良率', '追溯'].map(
                      (x) => (
                        <th key={x}>{x}</th>
                      ),
                    )}
                  </tr>
                </thead>
                <tbody>
                  {r.top_batches.map((v) => (
                    <tr key={v.batch}>
                      <td>
                        <b>{v.batch}</b>
                      </td>
                      <td>{v.date}</td>
                      <td>{v.line}</td>
                      <td>{v.device}</td>
                      <td>{v.completed}</td>
                      <td>{v.defects}</td>
                      <td>
                        <b className="wc-negative">{v.defect_rate}%</b>
                      </td>
                      <td>
                        <button className="link" onClick={() => drill(v.batch)}>
                          逐盘查看
                          <ArrowRight size={13} />
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
          <div className="wc-hint">
            合成来源　{r.manifest.worker_count} 个进程生成 {fmt(r.manifest.unit_count)}{' '}
            条完检记录　·　{fmt(r.manifest.batch_count)} 个批次　·　Parquet 内容校验通过
          </div>
        </>
      )}
      {batch && <Batch id={batch} close={() => drill(null)} />}
    </div>
  )
}
