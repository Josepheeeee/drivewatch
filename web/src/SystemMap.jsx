import React, { useState } from 'react'
import {
  Factory,
  ClipboardList,
  Workflow,
  Network,
  ArrowRight,
  Calculator,
  ShieldCheck,
  Cpu,
  Link2,
  ChevronRight,
  FileBarChart,
  BellRing,
  UserRoundCheck,
  Database,
  Mail,
  HardDrive,
  Fingerprint,
  CircleDot,
} from 'lucide-react'
import { useGet } from './Workcell'

const money = (v) =>
  Number(v).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
export default function SystemMap({ data, ask, session }) {
  const [tech, setTech] = useState(false)
  const [step, show] = useState(1)
  const [sample, pick] = useState(0)
  const ops = useGet(session?.role === 'operator' ? 'ops' : null)
  const history = useGet('history?days=58&line=ALL')
  const { report: r, audit: a } = data
  const link = r.links[sample] || r.links[0]
  const posted = link && a.records.find((d) => d.id === link.drive)
  const finding = link && a.findings.find((f) => f.drive === link.drive)
  const alert = link && r.lines.flatMap((l) => l.alerts).find((x) => x.id === link.alert_id)
  const circuit = [
    [
      [Factory, '完检记录', '读取产线、盘号和工单', 'CSV · 4 张监控表', '10 分钟窗口 / 两条线'],
      [
        ClipboardList,
        '费用凭证',
        '工时、用料、费率、预算',
        'CSV · 6 张账表',
        '校验主键、日期和控制数',
      ],
    ],
    [
      [Cpu, '判定产线异常', '看单线指标是否越界', 'Python 规则引擎', '按线聚合 / 告警状态机'],
      [
        Calculator,
        '复算单盘成本',
        '用作业当天的费率核对',
        '整数分 + DuckDB',
        '逐笔复算 / SQL 窗口累计',
      ],
    ],
    [
      [
        BellRing,
        '通知与恢复',
        '持续异常只提醒一次',
        'SQLite · 邮件任务',
        '状态去重 / 本机 SMTP 重试',
      ],
      [ShieldCheck, '检查预算', '只重估剩余工作量', 'Python 预算计算', '已入账固定 / 情景试算'],
    ],
    [
      [Network, '监控 Agent', '按需查异常和原始证据', 'LangGraph 监控图', '3 个只读工具'],
      [Workflow, '审计 Agent', '按需查凭证和超支风险', 'LangGraph 审计图', '5 个只读工具'],
    ],
  ]
  const stage = [
    [
      '两份数据各自从哪里来？',
      '工艺侧记录盘在哪条线完成检查、发现了什么问题。财务侧记录为哪张工单付费。历史质量统计只用于回看，不作为财务入账依据。',
    ],
    [
      '这两件事怎么连上？',
      link
        ? '转检单明确记录了来源、工单和盘号。系统核对作业日与产线后才关联，一张已入账凭证只计算一次。'
        : '这个窗口没有经过核对的转检记录。系统保留两条独立流程，不会根据相似编号猜测费用。',
    ],
    [
      '成本变化，什么时候会超支？',
      '已用 ' +
        money(a.spent) +
        ' 元，剩余 ' +
        a.remaining +
        ' 块按每块 ' +
        money(a.price) +
        ' 元试算，预计总支出 ' +
        money(a.forecast) +
        ' 元，预计' +
        (a.headroom < 0 ? '超支 ' : '结余 ') +
        money(Math.abs(a.headroom)) +
        ' 元。改价不会改变已入账金额。',
    ],
    [
      '哪些决定由人来做？',
      '两张图分别查询监控数据和审计凭证。系统可以提示疑点，只有有权限的人员能保存复核结论。每次提交都检查数据版本，旧结论不会覆盖新的复核。',
    ],
  ]
  return (
    <div className="wc-content sys-map">
      <div className="wc-head">
        <div>
          <h1>系统架构</h1>
          <div>工艺监控与成本审计分别计算，通过转检单关联。两个 Agent 只读查证。</div>
        </div>
        <div className="wc-switch" role="group" aria-label="架构视图">
          {['看业务', '看技术'].map((x, i) => (
            <button key={x} aria-pressed={tech === !!i} onClick={() => setTech(!!i)}>
              {x}
            </button>
          ))}
        </div>
      </div>
      <section className="wc-card sys-top">
        <div className="sys-intro">
          <h2>{tech ? '数据处理流程' : '两条业务流程'}</h2>
          <span>
            {tech ? '仅在查询时运行 LangGraph，报表由规则生成' : '选择流程节点，查看对应操作与依据'}
          </span>
        </div>
        <div className="sys-flow">
          {circuit.map((column, i) => (
            <div className={'sys-col ' + (step === i ? 'selected' : '')} key={i}>
              <div className="sys-label">
                <span>0{i + 1}</span>
                {['输入', '校验与计算', '自动处理', '按需查询'][i]}
              </div>
              {column.map(([Icon, name, caption, stack, spec], k) => (
                <div key={name} className={'sys-node ' + (k ? 'finance' : '')}>
                  <button
                    onClick={() => show(i)}
                    aria-pressed={step === i}
                    aria-controls="sys-stage"
                  >
                    <Icon size={20} />
                    <b>{tech ? stack : name}</b>
                    <span>{tech ? spec : caption}</span>
                  </button>
                  {i < 2 && <ArrowRight size={18} className="sys-arrow" />}
                  {i === 2 && (
                    <span className="sys-dots" aria-hidden="true">
                      ···
                    </span>
                  )}
                </div>
              ))}
            </div>
          ))}
          <div className="sys-finish">
            <FileBarChart size={27} />
            <b>晨会日报</b>
            <span>异常与预算</span>
            <span>人工复核</span>
            <span>保存版本</span>
            <a href="#report">
              查看日报 <ArrowRight size={13} />
            </a>
          </div>
        </div>
        <div className="sys-connector">
          <Link2 size={17} />
          转检单关联
          {link ? (
            <span>
              {link.source_id} <ArrowRight size={14} /> {link.job} <ArrowRight size={14} />{' '}
              {link.ref}
            </span>
          ) : (
            <span>本窗口无可核实关联</span>
          )}
        </div>
        {tech && (
          <div className="sys-tech">
            <b>服务与存储</b> FastAPI　·　SQLite WAL　·　DuckDB + Parquet　·　React +
            ECharts　·　XlsxWriter
          </div>
        )}
      </section>
      <div className="sys-explain">
        <section className="wc-card" id="sys-stage">
          <div className="wc-title">
            <h2>{stage[step][0]}</h2>
            <span>{step + 1} / 4</span>
          </div>
          <p>{stage[step][1]}</p>
          {step === 1 && link ? (
            <div className="sys-voucher">
              {r.links.length > 1 && (
                <div className="wc-switch" role="group" aria-label="选择转检记录">
                  {r.links.map((v, i) => (
                    <button key={v.source_id} aria-pressed={i === sample} onClick={() => pick(i)}>
                      {v.line} {v.reason.split(' · ')[0]}
                    </button>
                  ))}
                </div>
              )}
              <div className="sys-item">
                <span>来源</span>
                <b>{link.source_id}</b>
                <small>{alert ? '当前仍在预警' : '保留转检记录'}</small>
              </div>
              <div className="sys-item">
                <span>工单与盘号</span>
                <b>
                  {link.job}　/　{link.drive}
                </b>
              </div>
              {posted && (
                <div className="sys-item">
                  <span>单盘累计</span>
                  <b>¥{money(posted.total)}</b>
                  <small>
                    人工 {money(posted.labor)} ＋ 材料 {money(posted.material)} ＋ 设备{' '}
                    {money(posted.equipment)}
                  </small>
                </div>
              )}
              {finding && (
                <div className="sys-item">
                  <span>待核事项</span>
                  <b>
                    {finding.id}　{finding.title}
                  </b>
                  <button
                    className="link"
                    onClick={() => ask('audit', '复核 ' + link.drive + ' 费用和凭证')}
                  >
                    查证据
                    <ChevronRight size={13} />
                  </button>
                </div>
              )}
            </div>
          ) : (
            <div className="sys-steps">
              {step === 0 && (
                <>
                  <a href="#history">
                    查看工艺历史
                    <ArrowRight size={15} />
                  </a>
                  <a href="#audit">
                    核对入账明细
                    <ArrowRight size={15} />
                  </a>
                </>
              )}
              {step === 2 && (
                <>
                  <a href="#mail">
                    查模拟通知
                    <ArrowRight size={15} />
                  </a>
                  <a href="#audit">
                    换个价格试算
                    <ArrowRight size={15} />
                  </a>
                </>
              )}
              {step === 3 && (
                <>
                  <button onClick={() => ask('monitor', '晨会上有哪些活动告警？')}>
                    监控 Agent 查告警
                  </button>
                  <button onClick={() => ask('audit', '本季度预算还能拆多少块？')}>
                    审计 Agent 查预算
                  </button>
                </>
              )}
            </div>
          )}
          <div className="sys-next">
            <button disabled={!step} onClick={() => show(step - 1)}>
              上一步
            </button>
            <button className="primary" onClick={() => show((step + 1) % 4)}>
              {step === 3 ? '回到输入' : '下一步'}
              <ArrowRight size={14} />
            </button>
          </div>
        </section>
        <section className="wc-card sys-status">
          <div className="wc-title">
            <h2>当前运行依据</h2>
            <span>本机复现</span>
          </div>
          {[
            [
              Database,
              '历史完检盘数',
              history.value
                ? history.value.manifest.unit_count.toLocaleString('zh-CN') + ' 条'
                : history.error
                  ? '校验失败'
                  : '校验中',
            ],
            [HardDrive, '已入账盘数', a.completed.toLocaleString('zh-CN') + ' 块'],
            [CircleDot, '当前查询方式', data.mode === 'model' ? '本机模型' : '离线规则'],
            [UserRoundCheck, '权限模式', session?.controlled ? '受控访问' : '仅本机'],
            [Mail, '邮箱', data.mail.length + ' 条模拟通知'],
            [Fingerprint, '日报版本', r.id],
          ].map(([I, name, value]) => (
            <div className="sys-statusrow" key={name}>
              <I size={15} />
              <span>{name}</span>
              <b>{value}</b>
            </div>
          ))}
          {tech && ops.value && (
            <p>
              本库已有 {ops.value.statements} 份日报、{ops.value.investigations} 条查询、
              {ops.value.decisions} 次复核。后台回放
              {ops.value.watch_seconds ? '间隔 ' + ops.value.watch_seconds + ' 秒' : '未启用'}。
            </p>
          )}
        </section>
      </div>
    </div>
  )
}
