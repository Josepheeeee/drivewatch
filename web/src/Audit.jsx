import React, { useState } from 'react'
import {
  ChevronLeft,
  ChevronRight,
  Calculator,
  Search,
  ClipboardCheck,
  CircleCheck,
} from 'lucide-react'

const money = (n) =>
  (n < 0 ? '−¥' : '¥') +
  Math.abs(n).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })

export default function Audit({ audit: a, recalc, busy, ask }) {
  const [page, setPage] = useState(0)
  const [search, setSearch] = useState('')
  const results = a.records.filter((r) =>
    [r.id, r.line, r.date, r.job].join(' ').toLowerCase().includes(search.toLowerCase().trim()),
  )
  const pages = Math.ceil(results.length / 10)
  const activePage = Math.min(page, Math.max(0, pages - 1))
  const extra = a.unposted
  const capacity = a.capacity
  const ceiling = a.price_ceiling
  const hasKitPrice = Number.isFinite(a.old_material_price) && Number.isFinite(a.material_price)
  const minPrice = hasKitPrice
    ? Math.max(30, Math.round((a.price - a.material_price) * 100) / 100)
    : 30
  const searchFor = (value) => {
    setPage(0)
    setSearch(value)
  }
  return (
    <>
      <div className="metrics costs">
        {[
          ['季度预算', a.budget, a.quarter],
          ['已支出', a.spent, '已入账 ' + a.completed + ' 块'],
          ['当前余额', a.balance, a.balance < 0 ? '账面已超预算' : '预算减已支出'],
          ['预计总支出', a.forecast, '按新单价预测'],
          [
            a.headroom < 0 ? '预计超支' : '预计结余',
            Math.abs(a.headroom),
            '剩余 ' + a.remaining + ' 块',
          ],
        ].map(([name, note, foot], i) => (
          <div key={name} className="panel metric">
            <span>{name}</span>
            <strong
              className={i === 4 ? (a.headroom < 0 ? 'orange' : 'green') : note < 0 ? 'orange' : ''}
            >
              {money(note)}
            </strong>
            <div className="target">{foot}</div>
          </div>
        ))}
      </div>
      <div className="split equal">
        <section className="panel">
          <h2 className="row">
            <Calculator size={18} />
            季度预算试算
          </h2>
          <form
            key={a.price + '-' + a.remaining}
            className="budget"
            onSubmit={(event) => {
              event.preventDefault()
              const f = new FormData(event.currentTarget)
              recalc({ price: Number(f.get('price')), remaining: Number(f.get('remaining')) })
            }}
          >
            <label>
              新单盘成本（元）
              <input
                type="number"
                min={minPrice}
                max="90"
                step=".01"
                name="price"
                defaultValue={a.price.toFixed(2)}
                required
              />
            </label>
            <label>
              剩余量（块）
              <input
                type="number"
                min="0"
                max="1200"
                step="1"
                name="remaining"
                defaultValue={a.remaining}
                required
              />
            </label>
            <button className="primary" disabled={busy}>
              重新测算
            </button>
          </form>
          {hasKitPrice && (
            <div className="kv wrap">
              <span>每套材料单价 · 原价 → 试算价</span>
              <b>
                {money(a.old_material_price)} → {money(a.material_price)}
              </b>
            </div>
          )}
          <div className="kv">
            <span>原方案 · {money(a.old_price)} / 块</span>
            <b>{money(a.old_forecast)}</b>
          </div>
          <div className="kv">
            <span>
              新方案 · {money(a.price)} × {a.remaining} 块 ＋ 已支出
            </span>
            <b>{money(a.forecast)}</b>
          </div>
          <div className="kv">
            <span>相较原方案</span>
            <b className={a.delta > 0 ? 'orange' : 'green'}>
              {a.delta > 0 ? '+' : ''}
              {money(a.delta)}
            </b>
          </div>
          <div className="bar">
            <i style={{ width: Math.min(100, (a.spent / a.budget) * 100) + '%' }} />
            <i
              style={{
                width: (Math.max(0, Math.min(a.forecast, a.budget) - a.spent) / a.budget) * 100 + '%',
              }}
            />
          </div>
          <div className="row spread subtle">
            <span>已使用 {((100 * a.spent) / a.budget).toFixed(1)}%</span>
            <span>预计使用 {((100 * a.forecast) / a.budget).toFixed(1)}%</span>
          </div>
          <div className="kv wrap">
            <span>按新价最多可拆 · 假设无其他新增支出</span>
            <b>{capacity.toLocaleString('zh-CN')} 块</b>
          </div>
          {a.balance < 0 ? (
            <div className="orange">已超预算 {money(-a.balance)}，无法用当前余额安排新增拆检。</div>
          ) : (
            ceiling !== null && (
              <div className="kv wrap">
                <span>维持剩余 {a.remaining} 块的单盘成本上限</span>
                <b className={a.headroom < 0 ? 'orange' : ''}>{money(ceiling)}</b>
              </div>
            )
          )}
          {!!extra?.items.length && (
            <div className="wc-reserve">
              <h3>若另行预留未入账工单</h3>
              <p>
                只有这 {extra.items.length} 单在剩余 {a.remaining}{' '}
                块之外时才加计。按作业日费率复算，暂不入账。
              </p>
              <div className="row spread wrap">
                <span>额外预留 {money(extra.amount)}</span>
                <strong className={extra.headroom < 0 ? 'orange' : 'green'}>
                  预计{extra.headroom < 0 ? '超支' : '结余'} {money(Math.abs(extra.headroom))}
                </strong>
              </div>
              <div className="row spread wrap">
                <span>按新价最多可拆 {extra.capacity} 块</span>
                {extra.price_ceiling != null && <b>单盘上限 {money(extra.price_ceiling)}</b>}
              </div>
              <details>
                <summary>核对 {extra.items.length} 张工单</summary>
                {extra.items.map((x) => (
                  <div className="row spread wrap" key={x.job}>
                    <span>
                      {x.job} · {x.drive}
                    </span>
                    <b>{money(x.estimate)}</b>
                  </div>
                ))}
              </details>
            </div>
          )}
        </section>
        <section className="panel">
          <div className="row spread">
            <h2 className="row">
              <ClipboardCheck size={18} />
              待复核账单
            </h2>
            <span className={a.findings.length ? 'count' : 'status'}>{a.findings.length}</span>
          </div>
          {!a.findings.length && (
            <div className="empty">
              <CircleCheck size={28} />
              当前快照未发现待复核差异
            </div>
          )}
          {a.findings.map((f) => (
            <div className="finding" key={f.id}>
              <div className="row spread">
                <b>{f.title}</b>
                <button
                  className="link"
                  onClick={() => {
                    searchFor(f.drive)
                    document.getElementById('ledger').scrollIntoView({ behavior: 'smooth' })
                  }}
                >
                  {f.drive}
                  <ChevronRight size={14} />
                </button>
              </div>
              <p>{f.reason}</p>
              <button
                className="link"
                title={f.action}
                onClick={() =>
                  ask('audit', f.id + ' ' + f.drive + ' ' + f.title + '，应该如何复核？')
                }
              >
                查看复核建议
              </button>
            </div>
          ))}
        </section>
      </div>
      <section className="panel ledger" id="ledger">
        <div className="row spread wrap">
          <h2>本季入账拆检明细</h2>
          <label className="row search">
            <Search size={16} />
            <input
              placeholder="搜索盘号、工单或产线"
              aria-label="搜索盘号、工单或产线"
              value={search}
              type="search"
              onChange={(e) => searchFor(e.target.value)}
            />
          </label>
        </div>
        <div className="row wrap subtotals">
          {[
            ...a.breakdown,
            { name: '拆检合计', amount: a.booked },
            { name: '其他支出', amount: a.other },
          ].map((x) => (
            <span key={x.name}>
              {x.name} <b>{money(x.amount)}</b>
            </span>
          ))}
        </div>
        <div className="scroll">
          <table>
            <thead>
              <tr>
                {['盘号', '工单', '日期', '产线', '人工费', '材料费', '设备费', '合计'].map((x) => (
                  <th key={x}>{x}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {!results.length && (
                <tr>
                  <td colSpan={8}>{search ? '未找到匹配的已入账记录' : '本季暂无已入账记录'}</td>
                </tr>
              )}
              {results.slice(activePage * 10, activePage * 10 + 10).map((r) => (
                <tr key={r.id + ':' + r.job}>
                  <td>
                    <button
                      className="link"
                      onClick={() => ask('audit', '请复核 ' + r.id + ' 的单盘费用与对应凭证。')}
                    >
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
          <span>共 {results.length} 条</span>
          <div className="row">
            <button
              disabled={!activePage}
              aria-label="上一页"
              onClick={() => setPage(activePage - 1)}
            >
              <ChevronLeft size={16} />
            </button>
            {pages ? activePage + 1 : 0} / {pages}
            <button
              disabled={activePage + 1 >= pages}
              aria-label="下一页"
              onClick={() => setPage(activePage + 1)}
            >
              <ChevronRight size={16} />
            </button>
          </div>
        </div>
      </section>
    </>
  )
}
