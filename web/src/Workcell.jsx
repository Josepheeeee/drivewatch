import React, { useState, useEffect, useRef, useLayoutEffect } from 'react'
import { init, use, graphic } from 'echarts/core'
import { LineChart, BarChart } from 'echarts/charts'
import { GridComponent, TooltipComponent } from 'echarts/components'
import { SVGRenderer } from 'echarts/renderers'
import {
  Disc3,
  Wrench,
  ChevronRight,
  ArrowRight,
  Clock3,
  Factory,
  CircleCheck,
  X,
  PanelsTopLeft,
  ChartNoAxesCombined,
  Network,
  ShieldCheck,
  Boxes,
  SlidersHorizontal,
  ArrowUpRight,
  FileDown,
  AlarmClock,
  PackageCheck,
  Cpu,
  CalendarDays,
  ChevronDown,
  Sparkles,
  RotateCcw,
  FastForward,
  Layers3,
  TriangleAlert,
  FileSearch,
  Activity,
  Database,
} from 'lucide-react'
use([LineChart, BarChart, GridComponent, TooltipComponent, SVGRenderer])

const fmt = (v) => Number(v).toLocaleString('zh-CN', { maximumFractionDigits: 2 })
const cny = (n) =>
  '¥' + Math.abs(n).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
const textColor = '#61758b'
const sky = '#275ce5',
  marine = '#07867b'
const metricNames = {
  quality: '不良盘率',
  resource: '设备利用率',
  process: '超时工单',
  cost: '抽检均价',
  progress: '完成率',
}
export const desktopTabs = [
  ['overview', '运行总览', PanelsTopLeft],
  ['monitor', '监控看板', Activity],
  ['history', '历史质量', ChartNoAxesCombined],
  ['audit', '成本审计', ShieldCheck],
  ['report', '综合日报', FileSearch],
  ['mail', '模拟收件箱', AlarmClock],
  ['architecture', '系统架构', Network],
]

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
export function Navigation({ data, page, ask, busy, session }) {
  const [opened, toggle] = useState(false)
  const title = desktopTabs.find((t) => t[0] === page)?.[1]
  return (
    <>
      {opened && <button aria-label="关闭菜单" className="wc-shade" onClick={() => toggle(false)} />}
      <aside className={'wc-rail ' + (opened ? 'wc-is-open' : '')}>
        <a href="#overview" className="wc-brand" onClick={() => toggle(false)}>
          <div>
            <Disc3 size={26} />
          </div>
          DriveWatch
        </a>
        <div className="wc-plant">
          <Factory size={17} />
          <div>
            <b>Process 工艺工程部</b>
            <span>硬盘拆检与质量监控</span>
          </div>
        </div>
        {desktopTabs.map(([id, label, Icon], idx) => (
          <React.Fragment key={id}>
            {idx === 0 || idx === 3 || idx === 6 ? (
              <div className="wc-grouplabel">
                {idx === 0 ? '生产管理' : idx === 3 ? '核算与复核' : '系统'}
              </div>
            ) : null}
            <a
              className={'wc-nav ' + (page === id ? 'chosen' : '')}
              href={'#' + id}
              aria-current={page === id ? 'page' : undefined}
              onClick={() => toggle(false)}
            >
              <Icon size={17} />
              {label}
              {id === 'mail' && !!data?.mail.length && <i>{data.mail.length}</i>}
            </a>
          </React.Fragment>
        ))}
        <div className="wc-profile">
          <span>
            <ShieldCheck size={19} />
          </span>
          <div>
            <b>{session?.controlled ? session.user : '本机工作区'}</b>
            <small>
              {session?.controlled
                ? { viewer: '查看权限', reviewer: '复核权限', operator: '操作权限' }[session.role]
                : '合成数据 · 不外发'}
            </small>
          </div>
        </div>
      </aside>
      <div className="wc-bar">
        <div className="wc-crumb">
          <button aria-label="展开导航" className="wc-mobile" onClick={() => toggle(!opened)}>
            <PanelsTopLeft size={17} />
          </button>
          <span>工艺管理</span>
          <ChevronRight size={13} />
          <b>{title}</b>
        </div>
        <div className="wc-bar-tools">
          <span className="wc-health">
            <i />
            {data?.watch_seconds ? '定时采样' : '合成回放'}
          </span>
          <span className="wc-localtime">
            <Clock3 size={14} />
            {data?.monitor.as_of}
          </span>
          {page !== 'report' && page !== 'history' && (
            <button
              className="wc-ask"
              disabled={!data || busy}
              onClick={() => ask(page === 'audit' ? 'audit' : 'monitor')}
            >
              <Sparkles size={15} />
              {page === 'audit' ? '审计' : '监控'} Agent
            </button>
          )}
        </div>
      </div>
    </>
  )
}

function Chart({ options, style, label }) {
  const ref = useRef(null)
  useLayoutEffect(() => {
    const chart = init(ref.current, null, { renderer: 'svg' })
    chart.setOption(options)
    const obs = new ResizeObserver(() => chart.resize({ animation: { duration: 0 } }))
    obs.observe(ref.current)
    return () => {
      obs.disconnect()
      chart.dispose()
    }
  }, [options])
  return <div ref={ref} className="wc-chart" style={style} role="img" aria-label={label} />
}
function axes(stamps) {
  return {
    animation: false,
    grid: { left: 42, top: 17, right: 23, bottom: 26, outerBoundsMode: 'none' },
    textStyle: { fontFamily: '-apple-system, PingFang SC, sans-serif' },
    tooltip: {
      trigger: 'axis',
      confine: true,
      backgroundColor: '#142537',
      textStyle: { color: '#fff', fontSize: 12 },
      borderWidth: 0,
    },
    xAxis: {
      type: 'category',
      data: stamps,
      boundaryGap: false,
      axisTick: { show: false },
      axisLine: { lineStyle: { color: '#e2e7ef' } },
      axisLabel: {
        fontSize: 11,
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
      splitLine: { lineStyle: { color: '#e1e8ef', type: 'dashed' } },
      axisLabel: { fontSize: 11, color: textColor, formatter: (v) => fmt(v) + '%' },
    },
  }
}
function Lines({ lines, metric }) {
  const items = lines.map((s) => s.metrics.find((m) => m.id === metric))
  const m = items[0],
    t = m.history.map((v) => v.time)
  const opts = axes(t)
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
    const color = i ? marine : sky
    return {
      name: lines[i].line,
      data: item.history.map((p) => ({ value: p.value, symbolSize: p.warn ? 8 : 5 })),
      type: 'line',
      symbol: 'circle',
      showAllSymbol: true,
      itemStyle: { color, borderWidth: 1, borderColor: '#fff' },
      lineStyle: { color, width: 2.5 },
      areaStyle: {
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
    itemStyle: { color: '#d7792b' },
    lineStyle: { width: 1.5, type: 'dashed', color: '#d7792b' },
  })
  return (
    <>
      <div className="wc-legend">
        {items.map((x, i) => (
          <span key={i}>
            <i style={{ background: i ? marine : sky }} />
            {lines[i].line}{' '}
            <b>
              {x.value}
              {x.unit}
            </b>
          </span>
        ))}
        <span>
          <em />
          单线目标 {m.direction === 'above' ? '≤' : '≥'} {m.target}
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
function Mini({ values, color }) {
  if (!values?.length) return null
  const min = Math.min(...values),
    max = Math.max(...values)
  const coords = values.map((v, i) => [
    values.length === 1 ? 80 : 1 + (i * 79) / (values.length - 1),
    max === min ? 16 : 28 - (25 * (v - min)) / (max - min),
  ])
  return (
    <svg viewBox="0 0 83 32" className="wc-mini" aria-hidden="true">
      <polygon points={[[1, 31], ...coords, [80, 31]].join(' ')} fill={color} opacity=".09" />
      <polyline
        stroke={color}
        fill="none"
        strokeLinejoin="round"
        strokeLinecap="round"
        strokeWidth="1.85"
        points={coords.join(' ')}
      />
      <circle cx={80} cy={coords.at(-1)[1]} r="2.4" fill={color} />
    </svg>
  )
}
function Kpis({ lines, audit, active, history, drill }) {
  const total = (key) => lines.reduce((s, l) => s + l.counts[key], 0)
  const n = total('completed'),
    d = total('defects'),
    p = total('plan')
  const [open, high] = [active.length, active.filter((a) => a.severity === 'high').length]
  const data = [
    [
      'monitor',
      PackageCheck,
      '计划完成率',
      fmt((100 * n) / p),
      '%',
      '完检 ' + n + ' 块　/　计划 ' + p + ' 块',
      history.progress,
      sky,
    ],
    [
      'monitor',
      Activity,
      '合并不良率',
      fmt((100 * d) / n),
      '%',
      d + ' 块不良　·　按完检量加权',
      history.quality,
      '#bc532a',
    ],
    [
      'report',
      TriangleAlert,
      '活动预警',
      open,
      '项',
      high + ' 项高优先　·　' + (open - high) + ' 项一般',
      null,
      '#c87921',
    ],
    [
      'audit',
      ShieldCheck,
      '季度已用预算',
      fmt((audit.spent / audit.budget) * 100),
      '%',
      '余额 ' + cny(audit.balance) + (audit.balance < 0 ? ' 超支' : ''),
      null,
      marine,
    ],
  ]
  data[2][6] = history.progress.map(
    (_, i) => lines.flatMap((l) => l.metrics).filter((m) => m.history[i].warn).length,
  )
  data[3][6] = audit.trend
  return (
    <div className="wc-kpi">
      {data.map(([link, I, title, num, unit, desc, values, color], idx) => (
        <a
          href={'#' + link}
          key={title}
          onClick={
            link === 'monitor' ? (e) => drill(e, idx ? 'quality' : 'progress', 'ALL') : undefined
          }
        >
          <span className="wc-kpiname">
            <I size={15} color={color} />
            {title}
            <ArrowUpRight size={13} />
          </span>
          <div>
            <b>
              {num}
              <small>{unit}</small>
            </b>
            <span
              title={
                [
                  '双线合计完检量 / 合计计划量',
                  '双线合计不良量 / 合计完检量',
                  '越界项数',
                  '本季累计支出',
                ][idx]
              }
            >
              <Mini color={color} values={values} />
            </span>
          </div>
          <small>{desc}</small>
        </a>
      ))}
    </div>
  )
}
export function Overview({ data, ask, update, busy, canAdvance, drill }) {
  const [metric, pick] = useState('quality')
  const [caseIndex, inspect] = useState(0)
  const { report: r, audit: a } = data
  const lines = r.lines
  const active = lines
    .flatMap((l) => l.alerts)
    .sort((a, b) => Number(b.severity === 'high') - Number(a.severity === 'high'))
  const sample = r.links[caseIndex] || r.links[0]
  const remain = r.reviews.filter((x) => x.state !== 'closed')
  const forecast = a.forecast,
    over = a.headroom < 0
  const current = lines.flatMap((l) => l.alerts).filter((al) => al.metric === metric)
  const currentLine = lines.find((l) => l.line === current[0]?.line)
  const stroke = 2 * Math.PI * 46
  const hist = useGet('history?days=14&line=ALL')
  return (
    <div className="wc-content">
      {head(
        '工艺运行总览',
        '白班　/　双线合并　/　每 10 分钟一个窗口',
        <>
          {!data.watch_seconds && canAdvance && (
            <>
              <button
                title="重置模拟"
                aria-label="重置模拟"
                onClick={() => update('reset')}
                disabled={busy}
              >
                <RotateCcw size={15} />
              </button>
              <button disabled={busy || data.tick >= 48} onClick={() => update('advance')}>
                <FastForward size={15} />
                推进 10 分钟
              </button>
            </>
          )}
          <a className="wc-main" href="#report">
            晨会日报
            <ArrowUpRight size={15} />
          </a>
        </>,
      )}
      <Kpis
        lines={lines}
        history={data.overview_history}
        drill={drill}
        audit={{ ...a, trend: r.daily.map((d) => d.spent) }}
        active={active}
      />
      <div className="wc-grid">
        <section className="wc-card">
          <div className="wc-title">
            <div>
              <h2>产线运行趋势</h2>
              <span>最近 12 个窗口</span>
            </div>
            <select aria-label="选择趋势指标" value={metric} onChange={(e) => pick(e.target.value)}>
              {Object.keys(metricNames).map((id) => (
                <option key={id} value={id}>
                  {metricNames[id]}
                </option>
              ))}
            </select>
          </div>
          <Lines lines={lines} metric={metric} />
          <div className={'wc-callout ' + (current.length ? 'amber' : '')}>
            <Activity size={15} />
            {current.length
              ? current[0].line +
                ' 从 ' +
                current[0].time.slice(-5) +
                ' 起越界，' +
                currentLine.metrics.find((m) => m.id === metric).detail
              : '两条线的' + metricNames[metric] + '均在目标范围内'}
            <a href="#monitor" onClick={(e) => drill(e, metric, currentLine?.line || 'ALL')}>
              查原始记录 <ChevronRight size={13} />
            </a>
          </div>
        </section>
        <section className="wc-card wc-cost">
          <div className="wc-title">
            <div>
              <h2>季度预算</h2>
              <span>{a.quarter}</span>
            </div>
            <a href="#audit">
              核算明细
              <ChevronRight size={14} />
            </a>
          </div>
          <div className="wc-gauge">
            <div className="wc-ring">
              <svg
                viewBox="0 0 108 108"
                role="img"
                aria-label={'预算使用 ' + fmt((100 * a.spent) / a.budget) + '%'}
              >
                <circle cx="54" cy="54" r="46" fill="none" stroke="#e4ebf1" strokeWidth="9" />
                <circle
                  cx="54"
                  cy="54"
                  r="46"
                  fill="none"
                  stroke="#00877b"
                  strokeWidth="9"
                  strokeDasharray={[Math.min(1, a.spent / a.budget) * stroke, stroke].join(' ')}
                  transform="rotate(-90 54 54)"
                />
              </svg>
              <div>
                <b>{fmt((100 * a.spent) / a.budget)}%</b>
                <span>已入账</span>
              </div>
            </div>
            <div className="wc-amounts">
              {[
                ['部门预算', a.budget],
                ['已支出', a.spent],
                ['剩余计划', Math.round((forecast - a.spent) * 100) / 100],
                ['预计总支出', forecast],
              ].map(([title, amount]) => (
                <div key={title}>
                  <span>{title}</span>
                  <b>{cny(amount)}</b>
                </div>
              ))}
            </div>
          </div>
          <div className={'wc-forecast ' + (over ? 'bad' : '')}>
            <div>
              <span>{over ? '预计超支' : '预计结余'}</span>
              <b>{cny(a.headroom)}</b>
            </div>
            <span>
              {a.remaining} 块 × {cny(a.price)} / 块
            </span>
          </div>
          <div className="wc-cap">
            <span>
              {a.price_ceiling == null
                ? '当前余额可拆 ' + a.capacity + ' 块'
                : '保留计划须 ≤ ' + cny(a.price_ceiling) + ' / 块'}
            </span>
            <a href="#audit">
              调整试算 <ArrowRight size={14} />
            </a>
          </div>
        </section>
      </div>
      <div className="wc-grid">
        <section className="wc-card wc-incidents">
          <div className="wc-title">
            <div>
              <h2>待处理事件</h2>
              <span>{remain.length} 项待复核</span>
            </div>
            <a href="#report">
              全部复核 <ChevronRight size={14} />
            </a>
          </div>
          <div className="wc-list">
            {active.map((v) => (
              <button
                key={v.id}
                onClick={(e) => drill(e, v.metric, v.line)}
                className={v.metric === metric ? 'active' : ''}
              >
                <i className={v.severity === 'high' ? 'high' : ''} />
                <b>{v.line}</b>
                <span>{v.title.slice(4)}</span>
                <strong>
                  {lines.find((l) => l.line === v.line).metrics.find((m) => m.id === v.metric).value}
                  {lines[0].metrics.find((m) => m.id === v.metric).unit}
                </strong>
                <small>始于 {v.time.slice(-5)}</small>
                <ChevronRight size={14} />
              </button>
            ))}
            {!active.length && (
              <div className="wc-pending">
                <CircleCheck size={18} />
                本窗口没有工艺预警
              </div>
            )}
          </div>
          {sample && (
            <div className="wc-route">
              <div className="wc-title">
                <h3>转检凭证追溯</h3>
                <select
                  aria-label="选择转检来源"
                  value={sample.job}
                  onChange={(e) => inspect(r.links.findIndex((l) => l.job === e.target.value))}
                >
                  {r.links.map((x) => (
                    <option key={x.job} value={x.job}>
                      {x.line} · {x.reason.split(' · ')[0]}
                    </option>
                  ))}
                </select>
              </div>
              <div className="wc-path">
                {[
                  ['源记录', sample.source_id.split('-').at(-1)],
                  ['拆检工单', sample.job],
                  ['盘号', sample.drive],
                  ['总账凭证', sample.ref],
                ].map(([k, v], i) => (
                  <React.Fragment key={k}>
                    {i > 0 && <ArrowRight size={14} />}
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
                  核对
                  <ArrowUpRight size={14} />
                </button>
              </div>
            </div>
          )}
        </section>
        <section className="wc-card">
          <div className="wc-title">
            <div>
              <h2>缺陷构成</h2>
              <span>此前 14 天</span>
            </div>
            <a href="#history">
              追查批次 <ChevronRight size={14} />
            </a>
          </div>
          {hist.value ? (
            <>
              <Distribution result={hist.value} />
              <div className="wc-hint">
                {hist.value.start_date.slice(5)} — {hist.value.end_date.slice(5)}
                　·　独立合成历史，未计入本窗
              </div>
            </>
          ) : (
            <Pending result={hist} />
          )}
        </section>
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
function HistoryGraph({ result: r }) {
  const options = axes(r.daily.map((d) => d.date.slice(-5).replace('-', '/')))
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
          color: d.defect_rate > r.summary.defect_rate ? '#235dde' : '#adc4ea',
          borderRadius: [3, 3, 0, 0],
        },
      })),
    },
    {
      type: 'line',
      symbol: 'none',
      lineStyle: { width: 1.5, type: 'dashed', color: '#128875' },
      data: r.daily.map(() => r.summary.defect_rate),
    },
  ]
  return <Chart label="按天汇总不良盘率" options={options} />
}
export function History() {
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
              <HistoryGraph result={r} />
              <div className="wc-hint">
                深蓝表示高于所选时段的不良率，生产预警另按 10 分钟窗口判定。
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
