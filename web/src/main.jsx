import React, { useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import {
  Mail,
  Clock3,
  RotateCcw,
  FastForward,
  Play,
  Pause,
  Sparkles,
  Send,
  FileText,
  X,
  Loader,
  Database,
  MailOpen,
  ChevronDown,
  Factory,
  ArrowRight,
} from 'lucide-react'
import './style.css'
import './workcell.css'
import './brand.css'
import './cost-theme.css'
import Monitor from './Monitor.jsx'
import Audit from './Audit.jsx'
import Report from './Report.jsx'
import { Navigation, desktopTabs, useTheme } from './Brand'
import { Overview, History, useGet } from './Workcell'
import SystemMap from './SystemMap'

const tabs = desktopTabs
const initial = { line: 'ALL', remaining: 320 }
const prompts = {
  monitor: '请生成晨会简报，汇总最新指标、预警和处置建议。',
  audit: '请分析本季度预算，比较新旧单盘成本的影响，说明预计结余或超支及待复核事项。',
}
const modeLabel = (mode) => (mode === 'model' ? '模型模式' : '规则模式')
async function api(url, options) {
  const response = await fetch('/api/' + url, options)
  const body = await response.json().catch(() => null)
  if (!response.ok || !body)
    throw new Error(
      typeof body?.detail === 'string' ? body.detail : '请求失败，请检查本地服务后重试。',
    )
  return body
}

function Agent({ role, question, close, data, params }) {
  const ref = useRef(null)
  const [message, set] = useState(question || '')
  const [pending, wait] = useState(false)
  const [answer, show] = useState(null)
  const [input, edit] = useState('')
  const [error, fail] = useState('')
  async function run(q) {
    if (!q.trim()) return
    set(q)
    wait(true)
    show(null)
    fail('')
    edit('')
    try {
      show(
        await api('agent', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ role, question: q, ...params, tick: data.tick }),
        }),
      )
    } catch (e) {
      fail(e.message)
    } finally {
      wait(false)
    }
  }
  useEffect(() => {
    ref.current.showModal()
    if (question) run(question)
  }, [])
  return (
    <dialog
      ref={ref}
      onCancel={close}
      aria-label="Agent 助手"
      onClick={(e) => {
        if (e.target === ref.current) close()
      }}
    >
      <div className="drawer">
        <div className="row spread">
          <h2 className="row">
            <Sparkles size={19} />
            {role === 'monitor' ? '监控' : '审计'} Agent
          </h2>
          <button className="icon" aria-label="关闭" onClick={close}>
            <X size={18} />
          </button>
        </div>
        <div className="subtle">
          {modeLabel(answer?.mode || data.mode)} · {data.report.source} ·{' '}
          {role === 'monitor' ? data.monitor.as_of : data.audit.quarter}
        </div>
        <div className="conversation" aria-live="polite">
          {message ? (
            <div className="question">{message}</div>
          ) : (
            <button className="suggest" onClick={() => run(prompts[role])}>
              {prompts[role]}
              <ArrowRight size={18} />
            </button>
          )}
          {pending && (
            <p className="row">
              <Loader size={16} className="spin" />
              正在核对数据…
            </p>
          )}
          {error && (
            <p role="alert">
              {error} <button onClick={() => run(message)}>重试</button>
            </p>
          )}
          {answer && (
            <>
              <div className="reply">{answer.answer}</div>
              {answer.trace.length > 0 && (
                <h3 className="row">
                  <Database size={16} />
                  工具调用与证据
                </h3>
              )}
              {answer.trace.map((t, i) => (
                <details className="trace" key={i} open={i === 0}>
                  <summary>
                    {t.label} <ChevronDown size={14} />
                  </summary>
                  <small>
                    {t.tool}{' '}
                    {Object.entries(t.args || {})
                      .map(([key, value]) => key + '=' + value)
                      .join(' · ')}
                  </small>
                  <pre>{t.result}</pre>
                </details>
              ))}
              <div className="run-note">
                {answer.attempts?.some((t) => t.status === 'rejected') && (
                  <div>已拦截越权或无效的工具调用</div>
                )}
                <a target="_blank" rel="noreferrer" href={'/api/investigations/' + answer.run_id}>
                  查询记录 {answer.run_id?.slice(0, 8)} ↗
                </a>
              </div>
            </>
          )}
        </div>
        <form
          className="row query"
          onSubmit={(e) => {
            e.preventDefault()
            run(input)
          }}
        >
          <input
            aria-label="输入问题"
            maxLength="600"
            placeholder="输入要核实的问题…"
            value={input}
            onChange={(e) => edit(e.target.value)}
          />
          <button className="primary" disabled={pending || !input.trim()} aria-label="发送问题">
            <Send size={17} />
          </button>
        </form>
      </div>
    </dialog>
  )
}

function Inbox({ mail }) {
  const [chosen, choose] = useState(null)
  const current = mail.find((m) => m.id === chosen) || mail[0]
  if (!current)
    return (
      <section className="panel empty">
        <MailOpen size={36} />
        暂无模拟邮件，推进时间查看后续通知。
      </section>
    )
  return (
    <section className="panel inbox">
      <div className="letters">
        {mail.map((m) => (
          <button
            key={m.id}
            className={current.id === m.id ? 'active' : ''}
            onClick={() => choose(m.id)}
          >
            <span className="row">
              <Mail size={15} />
              {m.time}
            </span>
            <b>{m.subject}</b>
          </button>
        ))}
      </div>
      <article>
        <h2>{current.subject}</h2>
        <p className="subtle">模拟通知 · {current.time}</p>
        <div className="reply">{current.body}</div>
      </article>
    </section>
  )
}

function tabFromUrl() {
  return tabs.find(([id]) => window.location.hash === '#' + id)?.[0] || 'overview'
}

function App() {
  const [night, choose] = useTheme()
  const [page, go] = useState(tabFromUrl)
  const [monitorMetric, focusMetric] = useState('quality')
  const drill = async (e, metric, line) => {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return
    e.preventDefault()
    if (busy) return
    if (params.line !== line && !(await update('dashboard', { line }))) return
    if (tabFromUrl() !== 'overview') return
    focusMetric(metric)
    window.location.hash = 'monitor'
  }
  const session = useGet('session').value
  const canAdvance = session?.role === 'operator'
  const canReview = canAdvance || session?.role === 'reviewer'
  useEffect(() => {
    window.scrollTo(0, 0)
  }, [page])
  useEffect(() => {
    const sync = () => {
      play(false)
      open(null)
      go(tabFromUrl())
    }
    window.addEventListener('hashchange', sync)
    return () => window.removeEventListener('hashchange', sync)
  }, [])
  const [data, set] = useState(null)
  const [params, configure] = useState(initial)
  const [busy, load] = useState(false)
  const [playing, play] = useState(false)
  const [error, fail] = useState('')
  const [agent, open] = useState(null)
  const ask = (role, question) => {
    play(false)
    open({ role, question, data, params: page === 'monitor' ? params : { ...params, line: 'ALL' } })
  }
  async function update(action = 'dashboard', changes = {}) {
    if (busy) return
    load(true)
    fail('')
    const next = { ...params, ...changes }
    try {
      const result = await api(action + '?' + new URLSearchParams(next), {
        method: action === 'dashboard' ? 'GET' : 'POST',
      })
      set(result)
      if (result.tick >= 48 || action === 'reset') play(false)
      configure({ ...next, price: result.audit.price })
      return true
    } catch (e) {
      fail(e.message)
      play(false)
      if (e.message.includes('数据校验失败')) {
        set(null)
        configure(initial)
      }
    } finally {
      load(false)
    }
  }
  useEffect(() => {
    update()
  }, [])
  useEffect(() => {
    if (!playing || busy || page !== 'monitor' || !data || data.tick >= 48) return
    const timer = setTimeout(() => update('advance'), 5000)
    return () => clearTimeout(timer)
  }, [playing, busy, page, data, params])
  useEffect(() => {
    if (
      !data?.watch_seconds ||
      busy ||
      agent ||
      error ||
      page === 'report' ||
      page === 'history' ||
      page === 'audit'
    )
      return
    const timer = setTimeout(() => update(), Math.min(data.watch_seconds, 5) * 1000)
    return () => clearTimeout(timer)
  }, [data, busy, page, agent, error])
  const auditing = page === 'audit'
  const role = auditing ? 'audit' : 'monitor'
  return (
    <>
      <Navigation page={page} data={data} ask={ask} busy={busy} night={night} choose={choose} />
      <main className="frame" data-view={page} data-review={canReview ? 'active' : 'locked'}>
        {error && (
          <div className="row error" role="alert">
            {error}
            <button onClick={() => update()}>重新加载</button>
          </div>
        )}
        {!data && !error && (
          <div className="empty">
            <Loader size={24} className="spin" />
            正在载入数据…
          </div>
        )}
        {data && (
          <>
            {!!data.watch_seconds && (
              <div className="row spread watch-bar">
                <span>
                  后台回放 · 每 {data.watch_seconds} 秒采样一次 · {data.monitor.as_of}{' '}
                  {data.tick >= 48
                    ? '已到最后一帧'
                    : auditing || page === 'report'
                      ? '当前页保留打开时的快照'
                      : ''}
                </span>
                <button disabled={busy} onClick={() => update()}>
                  刷新快照
                </button>
              </div>
            )}
            {['monitor', 'mail', 'audit'].includes(page) && (
              <div className="heading row spread wrap">
                <div>
                  <span className="brand-label">
                    {auditing
                      ? 'COST AUDIT'
                      : page === 'mail'
                        ? 'NOTIFICATIONS'
                        : 'PROCESS MONITORING'}
                  </span>
                  <h1>{auditing ? '季度成本审计' : page === 'mail' ? '模拟收件箱' : '工艺监控'}</h1>
                  <div className="row subtle wc-localtime">
                    <Clock3 size={14} />
                    {auditing ? data.audit.as_of : data.monitor.as_of}
                    <span className="separator" />
                    {auditing
                      ? '全部产线 · ' + data.audit.quarter
                      : page === 'mail'
                        ? '仅供预览，不会对外发送'
                        : '每 10 分钟采样'}
                  </div>
                </div>
                <div className="row wrap actions">
                  {page === 'monitor' && (
                    <label className="select row">
                      <Factory size={15} />
                      <select
                        aria-label="选择产线"
                        value={params.line}
                        onChange={(e) => update('dashboard', { line: e.target.value })}
                        disabled={busy}
                      >
                        <option value="ALL">全部产线</option>
                        <option>L01</option>
                        <option>L02</option>
                      </select>
                      <ChevronDown size={14} />
                    </label>
                  )}
                  {!auditing && canAdvance && !data.watch_seconds && (
                    <>
                      <button
                        className="icon"
                        aria-label="重置模拟"
                        title="重置模拟"
                        disabled={busy}
                        onClick={() => update('reset')}
                      >
                        <RotateCcw size={16} />
                      </button>
                      <button disabled={busy || data.tick >= 48} onClick={() => update('advance')}>
                        <FastForward size={16} />
                        {data.tick >= 48 ? '回放已结束' : '推进 10 分钟'}
                      </button>
                    </>
                  )}
                  {page === 'monitor' && canAdvance && !data.watch_seconds && (
                    <button
                      className="playback"
                      disabled={data.tick >= 48}
                      aria-pressed={playing}
                      title="每 5 秒推进 10 分钟"
                      onClick={() => play(!playing)}
                    >
                      {playing ? <Pause size={16} /> : <Play size={16} />}
                      {playing ? '暂停回放' : '自动回放'}
                    </button>
                  )}
                  {page !== 'mail' && (
                    <button
                      className="primary"
                      disabled={busy}
                      onClick={() => ask(role, prompts[role])}
                    >
                      <FileText size={16} />
                      {auditing ? '预算分析' : '生成晨会简报'}
                    </button>
                  )}
                </div>
              </div>
            )}
            {page === 'overview' ? (
              <Overview
                night={night}
                drill={drill}
                data={data}
                ask={ask}
                busy={busy}
                update={update}
                canAdvance={canAdvance}
              />
            ) : page === 'architecture' ? (
              <SystemMap data={data} ask={ask} session={session} />
            ) : page === 'history' ? (
              <History night={night} />
            ) : page === 'report' ? (
              <Report
                data={data}
                refresh={() => update()}
                ask={ask}
                recalc={(changes) => update('dashboard', changes)}
                busy={busy}
              />
            ) : page === 'monitor' ? (
              <Monitor initialMetric={monitorMetric} monitor={data.monitor} ask={ask} />
            ) : auditing ? (
              <Audit
                audit={data.audit}
                recalc={(changes) => update('dashboard', changes)}
                busy={busy}
                ask={ask}
              />
            ) : (
              <Inbox mail={data.mail} />
            )}

            <footer className="row spread wrap">
              <span>
                DriveWatch　/　{data.report.source === '外部快照' ? '已导入快照' : data.report.source}{' '}
                · 本地通知
              </span>
              {session?.controlled && (
                <span>
                  {session.user} ·{' '}
                  {{ viewer: '查看权限', reviewer: '复核权限', operator: '操作权限' }[session.role]}
                </span>
              )}
              <span>
                {page === 'overview'
                  ? '每 10 分钟采样　·　双线汇总'
                  : page === 'monitor' && params.line === 'ALL'
                    ? '指标显示汇总值，预警按产线判断'
                    : '工艺工程部　·　硬盘拆检'}
              </span>
            </footer>
            {agent && <Agent {...agent} close={() => open(null)} />}
          </>
        )}
      </main>
    </>
  )
}
createRoot(document.getElementById('root')).render(<App />)
