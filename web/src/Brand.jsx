import React, { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { ArrowRight, Bell, CalendarDays, Menu, Moon, Sparkles, Sun, X } from 'lucide-react'

import mark from './drivewatch.svg'

export const desktopTabs = [
  ['overview', '运行总览'],
  ['monitor', '工艺监控'],
  ['audit', '成本审计'],
  ['history', '历史质量'],
  ['architecture', '系统架构'],
  ['report', '晨会日报'],
  ['mail', '模拟收件箱'],
]

export function useTheme() {
  const [night, choose] = useState(() => {
    try {
      return localStorage.getItem('drivewatch.theme') === 'night'
    } catch {
      return false
    }
  })
  useLayoutEffect(() => {
    document.body.classList.toggle('night', night)
    try {
      localStorage.setItem('drivewatch.theme', night ? 'night' : 'day')
    } catch {
      /* Storage may be disabled. */
    }
  }, [night])
  return [night, choose]
}

export function Navigation({ data, page, ask, busy, night, choose }) {
  const [opened, toggle] = useState(false)
  const nav = useRef(null)
  const menu = useRef(null)
  useEffect(() => {
    document.title = desktopTabs.find(([id]) => id === page)[1] + ' · DriveWatch'
    toggle(false)
  }, [page])
  useEffect(() => {
    if (!opened) return
    const away = (e) => {
      if (!nav.current.contains(e.target)) toggle(false)
    }
    const escape = (e) => {
      if (e.key === 'Escape') {
        toggle(false)
        menu.current.focus()
      }
    }
    document.addEventListener('keydown', escape)
    document.addEventListener('pointerdown', away)
    document.addEventListener('focusin', away)
    return () => {
      document.removeEventListener('keydown', escape)
      document.removeEventListener('pointerdown', away)
      document.removeEventListener('focusin', away)
    }
  }, [opened])
  const agent = page === 'audit' ? '审计 Agent' : '监控 Agent'
  const count = data?.mail.length || 0
  const mode = night ? '切换到日间模式' : '切换到深色模式'
  return (
    <header className="brandbar" ref={nav}>
      <div className="frame">
        <a className="brand-home" href="#overview" onClick={() => toggle(false)}>
          <img src={mark} width="37" height="37" alt="" />
          DriveWatch
        </a>
        <div className="brand-tools">
          {!['history', 'report'].includes(page) && (
            <button
              className="wc-ask"
              disabled={busy || !data}
              title={agent}
              aria-label={agent}
              onClick={() => {
                toggle(false)
                ask(page === 'audit' ? 'audit' : 'monitor')
              }}
            >
              <Sparkles size={17} />
              <span>{agent}</span>
            </button>
          )}
          <button title={mode} aria-label={mode} onClick={() => choose(!night)}>
            {night ? <Sun size={20} /> : <Moon size={20} />}
          </button>
          <a
            href="#mail"
            className="brand-mail"
            aria-current={page === 'mail' ? 'page' : undefined}
            title="模拟收件箱"
            aria-label={'模拟收件箱，' + count + ' 封邮件'}
            onClick={() => toggle(false)}
          >
            <Bell size={19} />
            {count > 0 && <i>{count}</i>}
          </a>
          <a
            href="#report"
            className="brand-report"
            aria-current={page === 'report' ? 'page' : undefined}
            onClick={() => toggle(false)}
          >
            晨会日报 <ArrowRight size={18} />
          </a>
          <button
            className="brand-menu"
            ref={menu}
            aria-label={opened ? '关闭导航' : '展开导航'}
            aria-expanded={opened}
            aria-controls="main-navigation"
            onClick={() => toggle(!opened)}
          >
            {opened ? <X size={22} /> : <Menu size={22} />}
          </button>
        </div>
        <nav id="main-navigation" aria-label="主导航" className={opened ? 'open' : ''}>
          {desktopTabs
            .filter(([id]) => id !== 'mail')
            .map(([id, name]) => (
              <a
                key={id}
                href={'#' + id}
                aria-current={id === page ? 'page' : undefined}
                onClick={() => toggle(false)}
              >
                {name}
              </a>
            ))}
        </nav>
      </div>
    </header>
  )
}

export function Banner({ time }) {
  const canvas = useRef(null)
  useLayoutEffect(() => {
    const element = canvas.current
    const render = () => drawWave(element)
    const observer = new ResizeObserver(render)
    observer.observe(element)
    return () => observer.disconnect()
  }, [])
  const [date, hour] = time.split(' ')
  const [y, m, d] = date.split('-').map(Number)
  return (
    <section className="hero">
      <canvas ref={canvas} aria-hidden="true" />
      <div className="frame intro">
        <div className="eyebrow">PROCESS ENGINEERING</div>
        <h1>产线运行总览</h1>
        <div className="date">
          <span>
            <CalendarDays size={16} />
            {y} 年 {m} 月 {d} 日
          </span>
          <i />
          <span>白班</span>
          <i />
          <span className="wc-localtime">{hour} 更新</span>
        </div>
      </div>
    </section>
  )
}
function drawWave(c) {
  const W = c.clientWidth,
    H = c.clientHeight,
    r = Math.min(window.devicePixelRatio || 1, 2)
  c.width = W * r
  c.height = H * r
  const g = c.getContext('2d')
  g.scale(c.width / 1500, c.height / 205)
  const bg = g.createRadialGradient(1180, 100, 0, 1180, 100, 540)
  bg.addColorStop(0, '#0a190e')
  bg.addColorStop(0.57, '#07110a')
  bg.addColorStop(1, '#030403')
  g.fillStyle = bg
  g.fillRect(0, 0, 1500, 205)
  g.globalCompositeOperation = 'screen'
  const b = (p, a, u, v, x, y, s) => p.bezierCurveTo(a, u, v, x, y, s)
  const tints = [
    ['#52dbe3', '#1c807d', '#1c8d75', '#0ab290', '#78fb58'],
    ['#80ea6a', '#339a44', '#46c045', '#78ef53', '#368934'],
    ['#c4ef59', '#51bf2c', '#ceff54', '#66ee61', '#c1fa5f'],
  ]
  function curve(p, i, t, rev) {
    const points = [
      [
        [330, 142 + 68 * t],
        [693, 114 - 175 * t],
        [837, 50 + 174 * t],
        [1035, 110 + 62 * t],
        [1230, 148 - 55 * t],
        [1330 + 110 * t, 60 + 100 * t],
        [1570, -45 + 178 * t],
      ],
      [
        [330, 225 - 90 * t],
        [640, 218 - 150 * t],
        [756, 44 + 247 * t],
        [944, 123 + 33 * t],
        [1130, 212 - 107 * t],
        [1230, -120 + 241 * t],
        [1570, 115 + 145 * t],
      ],
      [
        [360, 104 + 37 * t],
        [675, 244 - 75 * t],
        [690, 138 + 100 * t],
        [898, 51 + 126 * t],
        [1074, -24 + 120 * t],
        [1147, 226 + 61 * t],
        [1364, 65 + 90 * t],
        [1457, -3 + 123 * t],
        [1530, -45 + 35 * t],
        [1610, -29 - 120 * t],
      ],
    ][i]
    if (rev) {
      points.reverse()
      p.lineTo(...points[0])
    } else p.moveTo(...points[0])
    for (let k = 1; k < points.length; k += 3) b(p, ...points[k], ...points[k + 1], ...points[k + 2])
  }
  for (let i = 0; i < 3; i++) {
    const fill = g.createLinearGradient(400, 40, 1500, 30)
    tints[i].forEach((v, j) => fill.addColorStop(j / 4, v))
    for (const [t, opacity] of [
      [1, 0.095],
      [0.8, 0.06],
      [0.58, 0.065],
      [0.38, 0.055],
      [0.2, 0.05],
      [0.09, 0.04],
    ]) {
      g.globalAlpha = opacity * (i === 2 ? 1.14 : 0.87)
      g.beginPath()
      curve(g, i, 0, false)
      curve(g, i, t, true)
      g.closePath()
      g.fillStyle = fill
      g.fill()
    }
    const n = [21, 26, 29][i]
    for (let k = 0; k <= n; k++) {
      const t = k / n
      g.globalAlpha = (i === 2 ? 0.58 : 0.38) * (0.12 + 0.88 * (1 - t) ** 1.15)
      g.beginPath()
      curve(g, i, t, false)
      g.strokeStyle = fill
      g.lineWidth = k === 0 ? 1.4 : 0.86
      g.stroke()
    }
  }
  g.globalCompositeOperation = 'source-over'
  g.globalAlpha = 1
  const shade = g.createLinearGradient(0, 0, 920, 0)
  shade.addColorStop(0, '#030403')
  shade.addColorStop(0.46, '#030403')
  shade.addColorStop(0.62, W < 740 ? '#030403fa' : '#03040393')
  shade.addColorStop(1, W < 740 ? '#03040380' : '#03040300')
  g.fillStyle = shade
  g.fillRect(0, 0, 920, 205)
}
