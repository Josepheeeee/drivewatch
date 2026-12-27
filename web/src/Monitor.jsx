import React, { useState, useRef, useEffect } from 'react'
import {
  Activity,
  Workflow,
  BadgeCheck,
  Boxes,
  Coins,
  TriangleAlert,
  CircleCheck,
  ChevronRight,
  ArrowRight,
  ArrowUpRight,
  Sparkles,
} from 'lucide-react'
import './monitor-theme.css'

const icons = {
  progress: Activity,
  process: Workflow,
  quality: BadgeCheck,
  resource: Boxes,
  cost: Coins,
}
const color = 'var(--signal)'
const fmt = (n) => Number(n).toLocaleString('zh-CN', { maximumFractionDigits: 3 })
const shortTime = (s) => s?.match(/\d{2}:\d{2}/)?.[0] || s
const threshold = (m) => (m.direction === 'above' ? '≤ ' : '≥ ') + fmt(m.target) + m.unit

function Spark({ metric: m, warn }) {
  const a = m.history.map((p) => p.value)
  if (!a.length) return null
  const min = Math.min(...a),
    max = Math.max(...a)
  const path = a
    .map(
      (v, i) =>
        (i ? 'L' : 'M') +
        (i * 84) / Math.max(a.length - 1, 1) +
        ',' +
        (max === min ? 17 : 31 - (27 * (v - min)) / (max - min)),
    )
    .join(' ')
  const ink = warn ? 'var(--warning)' : color
  return (
    <svg className="spark" viewBox="0 0 84 36" aria-hidden="true">
      <defs>
        <linearGradient id={'s' + m.id} x2="0" y2="1">
          <stop stopColor={ink} stopOpacity=".19" />
          <stop offset="1" stopColor={ink} stopOpacity="0" />
        </linearGradient>
      </defs>
      <path d={path + ' L84,36 L0,36 Z'} fill={'url(#s' + m.id + ')'} />
      <path
        d={path}
        stroke={ink}
        strokeWidth="1.8"
        fill="none"
        strokeLinejoin="round"
        strokeLinecap="round"
      />
    </svg>
  )
}

function Trend({ metric: m, line, showThreshold }) {
  const host = useRef(null)
  const [width, setWidth] = useState(680)
  const [hover, setHover] = useState(null)
  useEffect(() => {
    const observer = new ResizeObserver(([entry]) =>
      setWidth(Math.max(entry.contentRect.width, 200)),
    )
    observer.observe(host.current)
    return () => observer.disconnect()
  }, [])
  const a = m.history
  if (!a.length)
    return (
      <div className="empty" ref={host}>
        等待首个采样点
      </div>
    )
  const values = [...a.map((p) => p.value), m.target]
  const min = Math.min(...values),
    max = Math.max(...values)
  const span = max - min || Math.max(Math.abs(max) * 0.1, 1)
  const power = Math.pow(10, Math.floor(Math.log10(span / 4)))
  const tickSize =
    [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].map((x) => x * power).find((x) => x >= span / 4) ||
    10 * power
  const step = m.unit === '单' ? Math.ceil(tickSize) : tickSize
  const lo = Math.max(0, Math.floor((min - span * 0.09) / step) * step),
    hi = Math.ceil((max + span * 0.09) / step) * step
  const formatTick = (v) => fmt(+v.toFixed(6)) + (m.unit === '%' ? '%' : '')
  const left = Math.max(39, Math.max(formatTick(lo).length, formatTick(hi).length) * 7 + 12)
  const end = width - 20,
    base = 222
  const x = (i) => left + ((end - left) * i) / Math.max(1, a.length - 1)
  const y = (v) => base - ((base - 13) * (v - lo)) / (hi - lo)
  const path = a.map((p, i) => (i ? 'L' : 'M') + x(i) + ',' + y(p.value)).join(' ')
  const labels = Math.min(a.length, Math.max(2, Math.floor((end - left) / 53) + 1))
  const j = Math.min(hover ?? a.length - 1, a.length - 1),
    p = a[j]
  const pick = (event) => {
    const offset = event.clientX - event.currentTarget.getBoundingClientRect().left
    const index = Math.round(((offset - left) / (end - left)) * (a.length - 1))
    setHover(Math.max(0, Math.min(a.length - 1, index)))
  }
  return (
    <div
      className="trend"
      ref={host}
      tabIndex={0}
      role="slider"
      aria-label={m.name + '采样时间，按左右方向键查看历史值'}
      aria-valuemin={1}
      aria-valuemax={a.length}
      aria-valuenow={j + 1}
      aria-valuetext={shortTime(p.time) + '，' + fmt(p.value) + m.unit}
      onKeyDown={(event) => {
        if (event.key === 'Escape') {
          setHover(null)
          return
        }
        const keys = {
          ArrowLeft: j - 1,
          ArrowDown: j - 1,
          ArrowRight: j + 1,
          ArrowUp: j + 1,
          Home: 0,
          End: a.length - 1,
        }
        if (!Number.isInteger(keys[event.key])) return
        event.preventDefault()
        setHover(Math.max(0, Math.min(a.length - 1, keys[event.key])))
      }}
      onBlur={() => setHover(null)}
    >
      <svg
        viewBox={'0 0 ' + width + ' 255'}
        role="img"
        aria-label={line + m.name + '趋势，当前 ' + m.value + m.unit + '，单线目标 ' + threshold(m)}
        onPointerDown={pick}
        onPointerMove={pick}
        onPointerLeave={(event) => {
          if (event.pointerType !== 'touch') setHover(null)
        }}
      >
        <defs>
          <linearGradient id="area" x2="0" y2="1">
            <stop stopColor={color} stopOpacity=".17" />
            <stop offset="1" stopColor={color} stopOpacity=".015" />
          </linearGradient>
        </defs>
        {Array.from({ length: Math.round((hi - lo) / step) + 1 }, (_, i) => lo + step * i).map(
          (v, i) => (
            <g key={i}>
              <path
                d={'M' + left + ',' + y(v) + ' H' + end}
                stroke="var(--line)"
                strokeDasharray={i ? '3 4' : 'none'}
              />
              <text x={left - 10} y={y(v) + 4} textAnchor="end">
                {formatTick(v)}
              </text>
            </g>
          ),
        )}
        {Array.from({ length: labels }, (_, i) =>
          Math.round((i * (a.length - 1)) / Math.max(1, labels - 1)),
        ).map((i) => (
          <text key={i} x={x(i)} y="247" textAnchor="middle">
            {shortTime(a[i].time)}
          </text>
        ))}
        <path
          d={path + ' L' + x(a.length - 1) + ',' + base + ' L' + left + ',' + base + ' Z'}
          fill="url(#area)"
        />
        {showThreshold && (
          <path
            d={'M' + left + ',' + y(m.target) + ' H' + end}
            stroke="var(--threshold)"
            strokeWidth="1.5"
            strokeDasharray="6 5"
          />
        )}
        <path
          d={path}
          stroke={color}
          strokeWidth="2.6"
          fill="none"
          strokeLinejoin="round"
          strokeLinecap="round"
        />
        {a.map((v, i) => (
          <circle
            key={i}
            cx={x(i)}
            cy={y(v.value)}
            r="3"
            stroke="var(--paper)"
            strokeWidth="1.3"
            fill={color}
          />
        ))}
        {hover !== null && (
          <path d={'M' + x(j) + ',12 V' + base} stroke="var(--secondary)" strokeDasharray="3 4" />
        )}
        <circle cx={x(j)} cy={y(p.value)} r="10" fill={color} opacity=".13" />
        <circle
          cx={x(j)}
          cy={y(p.value)}
          r="5"
          fill={color}
          stroke="var(--paper)"
          strokeWidth="2"
        />
      </svg>
      {hover !== null && (
        <div
          className="tooltip"
          style={{
            left: Math.min(width - 136, Math.max(0, x(j) - 58)),
            top: y(p.value) > 82 ? y(p.value) - 75 : y(p.value) + 16,
          }}
        >
          {shortTime(p.time)}
          <strong>
            {fmt(p.value)} {m.unit}
          </strong>
        </div>
      )}
    </div>
  )
}

export default function Monitor({ monitor, ask, initialMetric = 'quality' }) {
  const [selected, select] = useState(initialMetric)
  const { metrics, alerts } = monitor
  const m = metrics.find((item) => item.id === selected) || metrics[0]
  const all = monitor.line === 'ALL'
  const line = all ? '双线汇总' : monitor.line
  // 超时工单按线相加，双线总数不能与单线上限直接比较。
  const showThreshold = !(all && m.id === 'process')
  const activeAlert = alerts.find((alert) => alert.metric === m.id) || alerts[0]
  return (
    <>
      <div className="metrics" role="group" aria-label="选择趋势指标">
        {metrics.map((item) => {
          const Icon = icons[item.id] || Activity
          const affected = alerts.filter((a) => a.metric === item.id).length
          const warn = all ? affected > 0 : item.status === 'warn'
          return (
            <button
              key={item.id}
              className={'panel metric ' + (m === item ? 'current' : '')}
              aria-pressed={m === item}
              onClick={() => select(item.id)}
            >
              <span className="row metric-label">
                <Icon size={18} />
                {item.name}
              </span>
              <span className={'status ' + (warn ? 'warn' : '')}>
                <i />
                {warn ? (all ? affected + ' 线预警' : '预警') : '正常'}
              </span>
              <span className="row spread metric-num">
                <strong>
                  {fmt(item.value)}
                  <small className={item.unit === '%' ? 'percent' : ''}>{item.unit}</small>
                </strong>
                <Spark metric={item} warn={warn} />
              </span>
              <span className="target">
                <span>单线</span>目标 {threshold(item)}
              </span>
            </button>
          )
        })}
      </div>
      <div className="split">
        <section className="panel plot">
          <div className="row spread wrap">
            <h2>{m.name}趋势</h2>
            <span className="plot-range">最近 {m.history.length} 个采样点</span>
          </div>
          <div className="legend row wrap">
            <span className="row">
              <i />
              {line}{' '}
              <strong>
                {fmt(m.value)}
                {m.unit}
              </strong>
            </span>
            <span className="row">
              {showThreshold && <b />}
              单线{m.direction === 'above' ? '上限' : '下限'} {fmt(m.target)}
              {m.unit}
            </span>
          </div>
          <Trend metric={m} key={m.id + line} line={line} showThreshold={showThreshold} />
          <div className="detail row">
            <Activity size={16} />
            <span>
              {m.detail}
              {!showThreshold && '。预警按各线工单数分别判断。'}
            </span>
            <button
              className="link"
              onClick={() =>
                ask('monitor', '请核对' + line + '的' + m.name + '，列出计算依据和单线预警情况。')
              }
            >
              核对明细 <ArrowRight size={16} />
            </button>
          </div>
        </section>
        <section className="panel warnings">
          <div className="row spread">
            <h2 className="row">
              产线预警<span className="count">{alerts.length}</span>
            </h2>
            <button
              className="link"
              onClick={() => ask('monitor', '请按影响排序分析产线预警，列出依据和下一步排查建议。')}
            >
              <Sparkles size={15} />
              分析预警
            </button>
          </div>
          {alerts.length ? (
            <div className="warnlist">
              {alerts.map((a) => (
                <details key={a.id} open={a === activeAlert} data-priority={a.severity}>
                  <summary>
                    <TriangleAlert size={17} />
                    <span>
                      {a.title}
                      <small>
                        {a.severity === 'high' ? '高优先级' : '一般'}　·　首次触发{' '}
                        {shortTime(a.time)}
                      </small>
                    </span>
                    <ChevronRight size={15} />
                  </summary>
                  <div className="warning-body">
                    <p>{a.reason}</p>
                    <p>
                      <b>建议</b>　{a.action}
                    </p>
                    <details className="proof">
                      <summary>
                        原始记录（{a.evidence.length}）<ChevronRight size={14} />
                      </summary>
                      {a.evidence.map((ev, k) => (
                        <div key={k} className="evidence">
                          {ev}
                        </div>
                      ))}
                    </details>
                    <button
                      className="link"
                      onClick={() => ask('monitor', a.title + '，请核实相关证据和处置建议。')}
                    >
                      查看分析
                      <ArrowUpRight size={15} />
                    </button>
                  </div>
                </details>
              ))}
            </div>
          ) : (
            <div className="empty">
              <CircleCheck size={36} />
              当前没有预警
            </div>
          )}
        </section>
      </div>
    </>
  )
}
