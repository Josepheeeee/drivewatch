import React, { useRef, useState } from 'react'
import {
  ArrowRight,
  CalendarRange,
  ChartNoAxesCombined,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  CircleCheck,
  CircleDollarSign,
  ReceiptText,
  Search,
  Wallet,
} from 'lucide-react'

const money = (n) =>
  (n < 0 ? '−¥' : '¥') +
  Math.abs(n).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })

const outcome = (remaining) => (remaining < 0 ? '预计超支' : '预计结余')
const tone = (remaining) => (remaining < 0 ? 'ca-loss' : 'ca-positive')

function CostSummary({ audit: a }) {
  const metrics = [
    [CalendarRange, '季度预算', a.budget, a.quarter],
    [ReceiptText, '已支出', a.spent, '已入账 ' + a.completed.toLocaleString('zh-CN') + ' 块'],
    [Wallet, '当前余额', a.balance, a.balance < 0 ? '账面已超预算' : '预算减已支出'],
    [ChartNoAxesCombined, '预计总支出', a.forecast, '按新单价预测季末支出'],
    [CircleDollarSign, outcome(a.headroom), Math.abs(a.headroom), '剩余 ' + a.remaining + ' 块 × ' + money(a.price)],
  ]
  return (
    <div className="metrics costs" aria-live="polite">
      {metrics.map(([Icon, name, amount, foot], i) => (
        <div key={name} className="panel metric">
          <span><Icon size={17} strokeWidth={1.7} aria-hidden />{name}</span>
          <strong className={i === 4 ? tone(a.headroom) : amount < 0 ? 'ca-loss' : ''}>
            {money(amount)}
          </strong>
          <div className="target">{foot}</div>
        </div>
      ))}
    </div>
  )
}

function Budget({ audit: a, recalc, busy }) {
  const form = useRef(null)
  const extra = a.unposted
  const ceiling = a.price_ceiling
  const hasKitPrice = Number.isFinite(a.old_material_price) && Number.isFinite(a.material_price)
  const fixedPrice = a.fixed_price ?? (hasKitPrice ? Math.round((a.price - a.material_price) * 100) / 100 : 30)
  const minPrice = Math.max(30, fixedPrice)
  const scale = Math.max(a.budget, a.forecast)
  const canRestore = a.old_price >= minPrice && a.old_price <= 90 && a.old_price !== a.price
  return (
    <section className="panel ca-trial">
      <div className="ca-head">
        <h2>季度预算试算</h2>
        {canRestore && (
          <button
            className="link"
            type="button"
            disabled={busy}
            onClick={() => {
              // Reuse the number of units currently in the form and its validation.
              form.current.elements.namedItem('price').value = a.old_price.toFixed(2)
              form.current.requestSubmit()
            }}
          >
            按原价测算 <ArrowRight size={15} />
          </button>
        )}
      </div>
      <form
        key={a.price + '-' + a.remaining}
        ref={form}
        className="budget"
        onSubmit={(event) => {
          event.preventDefault()
          const f = new FormData(event.currentTarget)
          recalc({ price: Number(f.get('price')), remaining: Number(f.get('remaining')) })
        }}
      >
        <label>
          新单盘成本（元）
          <input type="number" min={minPrice} max="90" step=".01" name="price" inputMode="decimal"
            defaultValue={a.price.toFixed(2)} required />
        </label>
        <label>
          剩余量（块）
          <input type="number" min="0" max="1200" step="1" name="remaining" inputMode="numeric"
            defaultValue={a.remaining} required />
        </label>
        <button className="primary" disabled={busy}>
          重新测算 <ArrowRight size={16} />
        </button>
      </form>
      {hasKitPrice && (
        <div className="kv ca-kit">
          <span>每套材料单价 · 原价 → 试算价</span>
          <b>{money(a.old_material_price)} → {money(a.material_price)}</b>
        </div>
      )}
      <div className="ca-comparison">
        <div className="kv">
          <span>原方案 · {money(a.old_price)} / 块</span>
          <b>{money(a.old_forecast)}</b>
        </div>
        <div className="kv">
          <span>新方案 · {money(a.price)} × {a.remaining} 块 ＋ 已支出</span>
          <b>{money(a.forecast)}</b>
        </div>
        <div className="kv">
          <span>相较原方案</span>
          <b className={a.delta === 0 ? '' : tone(-a.delta)}>
            {a.delta > 0 ? '+' : ''}{money(a.delta)}
          </b>
        </div>
      </div>
      <div className="ca-utilization">
        <div className="bar" aria-hidden="true">
          <i style={{ width: (Math.min(a.spent, a.budget) / scale) * 100 + '%' }} />
          <i style={{ width: (Math.max(0, Math.min(a.forecast, a.budget) - a.spent) / scale) * 100 + '%' }} />
          {a.headroom < 0 && <i style={{ width: (-a.headroom / scale) * 100 + '%' }} />}
        </div>
        <div className="ca-labels">
          <span>已使用 <b>{((100 * a.spent) / a.budget).toFixed(1)}%</b></span>
          <span>预计使用 <b className={a.headroom < 0 ? 'ca-loss' : ''}>{((100 * a.forecast) / a.budget).toFixed(1)}%</b></span>
        </div>
      </div>
      <div className="kv ca-limit">
        <span>按新价最多可拆 · 假设无其他新增支出</span>
        <b>{a.capacity.toLocaleString('zh-CN')} 块</b>
      </div>
      {a.balance < 0 ? (
        <div className="ca-loss">已超预算 {money(-a.balance)}，无法用当前余额安排新增拆检。</div>
      ) : ceiling != null && (
        <div className="kv ca-limit">
          <span>维持剩余 {a.remaining} 块的单盘成本上限</span>
          <b>{money(ceiling)}</b>
        </div>
      )}
      {!!extra?.items.length && (
        <div className="wc-reserve">
          <h3>若另行预留未入账工单</h3>
          <p>仅当这 {extra.items.length} 单在剩余 {a.remaining} 块之外时加计。按作业日费率复算，暂不入账。</p>
          <div className="kv">
            <span>额外预留 {money(extra.amount)}</span>
            <strong className={tone(extra.headroom)}>{outcome(extra.headroom)} {money(Math.abs(extra.headroom))}</strong>
          </div>
          <div className="kv">
            <span>按新价最多可拆 {extra.capacity} 块</span>
            {extra.price_ceiling != null && <b>单盘上限 {money(extra.price_ceiling)}</b>}
          </div>
          <details>
            <summary>核对 {extra.items.length} 张工单 <ChevronDown size={16} /></summary>
            {extra.items.map((x) => (
              <div className="kv" key={x.job}>
                <span>{x.job} · {x.drive}</span>
                <b>{money(x.estimate)}</b>
              </div>
            ))}
          </details>
        </div>
      )}
    </section>
  )
}

function Findings({ audit: a, ask, locate }) {
  const [expanded, expand] = useState(null)
  const posted = new Set(a.records.map((row) => row.id))
  return (
    <section className="panel ca-findings">
      <div className="ca-head">
        <h2>待复核账单</h2>
        <span>{a.findings.length} 项</span>
      </div>
      {!a.findings.length && (
        <div className="empty"><CircleCheck size={28} />当前快照未发现待复核差异</div>
      )}
      {a.findings.map((f) => {
        const missing = f.title === '关联工单不存在'
        const pending = missing ? [] : a.unposted?.items.filter((r) => r.drive === f.drive) ?? []
        const hasRecord = !missing && posted.has(f.drive)
        const direct = hasRecord && !pending.length
        const isOpen = expanded === f.id
        return (
          <div className="finding" key={f.id}>
            <div className="ca-finding-title">
              <b>{f.title}</b>
              <span>{f.id}</span>
              <button
                type="button"
                className="link"
                aria-expanded={direct ? undefined : isOpen}
                aria-controls={direct ? 'ledger' : 'cost-evidence-' + f.id}
                title={direct ? '定位已入账明细' : pending.length ? '核对未入账工单' : '查看缺少的核算依据'}
                onClick={() => {
                  expand(isOpen || direct ? null : f.id)
                  if (direct) locate(f.drive)
                }}
              >
                {f.drive}
                {direct ? <ChevronRight size={15} /> : <ChevronDown size={15} />}
              </button>
            </div>
            <p>{f.reason}</p>
            {!direct && (
              <div hidden={!isOpen} className="ca-evidence" id={'cost-evidence-' + f.id}>
                {pending.length ? (
                  <>
                    {pending.map((row) => (
                      <div key={row.job}>{row.job} 未入账，按作业日费率复算 <b>{money(row.estimate)}</b>。</div>
                    ))}
                    <div>仅在剩余计划之外另行预留。</div>
                    {hasRecord && (
                      <button className="link" onClick={() => locate(f.drive)}>查看同盘已入账工单 <ArrowRight size={14} /></button>
                    )}
                  </>
                ) : (
                  <div>{missing ? '缺少原工单，无法复算。' : '没有匹配的已入账明细。'}{f.action}</div>
                )}
              </div>
            )}
            <button className="link ca-advice" title={f.action}
              onClick={() => ask('audit', f.id + ' ' + f.drive + ' ' + f.title + '，应该如何复核？')}>
              查看复核建议 <ArrowRight size={15} />
            </button>
          </div>
        )
      })}
    </section>
  )
}

export default function Audit({ audit: a, recalc, busy, ask }) {
  const [page, setPage] = useState(0)
  const [search, setSearch] = useState('')
  const [exact, setExact] = useState(false)
  const ledger = useRef(null)
  const needle = search.toLowerCase().trim()
  const results = a.records.filter((r) => exact ? r.id === search :
    [r.id, r.line, r.date, r.job].join(' ').toLowerCase().includes(needle),
  )
  const pages = Math.ceil(results.length / 10)
  const activePage = Math.min(page, Math.max(0, pages - 1))
  const searchFor = (value, matchDrive = false) => {
    setPage(0)
    setSearch(value)
    setExact(matchDrive)
  }
  const locate = (id) => {
    searchFor(id, true)
    ledger.current?.focus({ preventScroll: true })
    const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    ledger.current?.scrollIntoView({ behavior: reduceMotion ? 'auto' : 'smooth' })
  }
  const pending = needle && !results.length && a.unposted?.items.find((row) =>
    [row.job, row.drive].some((key) => key.toLowerCase() === needle),
  )
  const unknown = needle && !results.length && a.findings.some((f) => f.drive.toLowerCase() === needle && f.title === '关联工单不存在')
  return (
    <div className="cost-audit">
      <CostSummary audit={a} />
      <div className="split equal">
        <Budget audit={a} recalc={recalc} busy={busy} />
        <Findings audit={a} ask={ask} locate={locate} />
      </div>
      <section className="panel ledger" id="ledger" ref={ledger} tabIndex={-1} aria-labelledby="ca-ledger-title">
        <div className="ca-head">
          <h2 id="ca-ledger-title">本季入账拆检明细</h2>
          <div className="ca-search">
            {!!search && <button className="link" onClick={() => searchFor('')}>清除筛选</button>}
            <label className="row search">
              <Search size={16} />
              <input placeholder="搜索盘号、工单或产线" aria-label="搜索盘号、工单或产线" value={search}
                type="search" onChange={(e) => searchFor(e.target.value)} />
            </label>
          </div>
        </div>
        <div className="row wrap subtotals" aria-label="本季全部入账汇总">
          {!!needle && <span className="ca-total-label">全季汇总（不随筛选变化）</span>}
          {[
            ...a.breakdown,
            { name: '拆检合计', amount: a.booked },
            { name: '其他支出', amount: a.other },
          ].map((x) => (
            <span key={x.name}>{x.name} <b>{money(x.amount)}</b></span>
          ))}
        </div>
        <div className="scroll">
          <table aria-label="已入账盘号与工单">
            <thead>
              <tr>
                {['盘号', '工单', '日期', '产线', '人工费', '材料费', '设备费', '合计'].map((x) => (
                  <th key={x} scope="col">{x}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {!results.length && (
                <tr>
                  <td colSpan={8}>
                    {pending ? pending.job + ' 尚未入账，复算金额 ' + money(pending.estimate) + '。'
                      : unknown ? '关联工单不存在，请核对盘号并补齐原工单。'
                        : search ? '未找到匹配的已入账记录' : '本季暂无已入账记录'}
                  </td>
                </tr>
              )}
              {results.slice(activePage * 10, activePage * 10 + 10).map((r) => (
                <tr key={r.id + ':' + r.job}>
                  <td>
                    <button className="link" onClick={() => ask('audit', '请复核 ' + r.id + ' 的单盘费用与对应凭证。')}>
                      {r.id}
                    </button>
                  </td>
                  <td>{r.job}</td>
                  <td>{r.date}</td>
                  <td>{r.line}</td>
                  {['labor', 'material', 'equipment', 'total'].map((k) => (
                    <td key={k}>
                      {money(r[k])}
                      {Number.isFinite(r[k + '_minutes']) && (
                        <div className="subtle">{r[k + '_minutes']} 分钟</div>
                      )}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="row spread pages">
          <span aria-live="polite">共 {results.length} 条</span>
          <div className="row">
            <button disabled={!activePage} aria-label="上一页" onClick={() => setPage(activePage - 1)}>
              <ChevronLeft size={16} />
            </button>
            {pages ? activePage + 1 : 0} / {pages}
            <button disabled={activePage + 1 >= pages} aria-label="下一页" onClick={() => setPage(activePage + 1)}>
              <ChevronRight size={16} />
            </button>
          </div>
        </div>
      </section>
    </div>
  )
}
