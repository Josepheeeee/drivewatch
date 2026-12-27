import React, { useRef, useLayoutEffect } from 'react'
import { init, use, graphic, color as colors } from 'echarts/core'
import { LineChart } from 'echarts/charts'
import { GridComponent, TooltipComponent, MarkLineComponent } from 'echarts/components'
import { SVGRenderer } from 'echarts/renderers'
use([LineChart, GridComponent, TooltipComponent, MarkLineComponent, SVGRenderer])

// The PDF is always light, even when the browser is showing the night theme.
const paper = {
  signal: '#50982e',
  signal2: '#0087b0',
  subtle: '#535a5f',
  line: '#dce1dc',
  paper: '#fff',
  threshold: '#d77840',
}
function screenPalette(element) {
  const css = getComputedStyle(element)
  return Object.fromEntries(
    Object.entries(paper).map(([key, fallback]) => [
      key,
      css.getPropertyValue('--' + key).trim() || fallback,
    ]),
  )
}
const fmt = (n) => Number(n).toLocaleString('zh-CN', { maximumFractionDigits: 2 })
const amount = (n) =>
  '¥' + Number(n).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
const faded = (color) =>
  new graphic.LinearGradient(0, 0, 0, 1, [
    { offset: 0, color: colors.modifyAlpha(color, 0.22) },
    { offset: 1, color: colors.modifyAlpha(color, 0.01) },
  ])
function Chart({ name, build, daily = false }) {
  const container = useRef(null)
  const preview = useRef(null)
  useLayoutEffect(() => {
    const el = container.current
    const chart = init(el, null, { renderer: 'svg' })
    const resize = () => chart.resize({ animation: { duration: 0 } })
    const paint = () => chart.setOption(build(screenPalette(el)), true)
    paint()
    const theme = new MutationObserver(paint)
    theme.observe(document.body, { attributes: true, attributeFilter: ['class'] })
    const observer = new ResizeObserver(resize)
    observer.observe(el)
    // Chrome takes the print snapshot before a screen resize observer has fired.
    // Render a second, fixed-size, vector-only chart for the A4 columns.
    const options = build(paper)
    const staticChart = init(null, null, {
      renderer: 'svg',
      ssr: true,
      width: daily ? 304 : 354,
      height: daily ? 112 : 134,
    })
    staticChart.setOption({
      ...options,
      tooltip: { show: false },
      grid: { ...options.grid, left: daily ? 40 : 36, right: 17, top: 8, bottom: 21 },
      xAxis: { ...options.xAxis, axisLabel: { ...options.xAxis.axisLabel, fontSize: 9, margin: 7 } },
      yAxis: { ...options.yAxis, axisLabel: { ...options.yAxis.axisLabel, fontSize: 9, margin: 6 } },
    })
    preview.current.src =
      'data:image/svg+xml;charset=UTF-8,' + encodeURIComponent(staticChart.renderToSVGString())
    staticChart.dispose()
    window.addEventListener('afterprint', resize)
    return () => {
      theme.disconnect()
      observer.disconnect()
      window.removeEventListener('afterprint', resize)
      chart.dispose()
    }
  }, [build, daily])
  return (
    <>
      <div role="img" aria-label={name} ref={container} className="dw-chart" />
      <img className="dw-paper-chart" ref={preview} alt={name} />
    </>
  )
}

const mouse = {
  trigger: 'axis',
  confine: true,
  backgroundColor: '#151815',
  extraCssText: 'border-radius:0;box-shadow:0 4px 14px #0002;',
  textStyle: { fontSize: 12, color: '#fff' },
  borderWidth: 0,
  padding: [9, 13],
  axisPointer: { type: 'line', lineStyle: { color: '#878f8a', type: 'dashed' } },
}
function axes(times, palette, small = false) {
  return {
    animation: false,
    grid: { top: 13, bottom: 25, left: small ? 49 : 47, right: 23, outerBoundsMode: 'none' },
    textStyle: { fontFamily: 'Helvetica Neue, Arial, PingFang SC, Microsoft YaHei, sans-serif' },
    xAxis: {
      type: 'category',
      boundaryGap: false,
      data: times,
      axisTick: { show: false },
      axisLine: { lineStyle: { color: palette.line } },
      axisLabel: {
        color: palette.subtle,
        fontSize: 12,
        hideOverlap: true,
        margin: 10,
        showMaxLabel: true,
        showMinLabel: true,
        interval: small ? Math.max(0, Math.floor(times.length / 4) - 1) : 'auto',
      },
    },
    yAxis: {
      type: 'value',
      min: 0,
      splitNumber: 4,
      splitLine: { lineStyle: { color: palette.line, type: 'dashed' } },
      axisLabel: { fontSize: 12, margin: 9, color: palette.subtle },
    },
  }
}
function shiftOptions(items, palette) {
  const m = items[0]
  const times = m.history.map((p) => p.time)
  const opts = axes(times, palette)
  if (m.id === 'process') opts.yAxis.minInterval = 1
  const max = Math.max(m.target, ...items.flatMap((it) => it.history.map((p) => p.value)))
  if (m.id === 'progress' || m.id === 'resource') {
    const min = Math.min(m.target, ...items.flatMap((it) => it.history.map((p) => p.value)))
    opts.yAxis.min = Math.max(0, Math.floor((min - 8) / 10) * 10)
    opts.yAxis.max = Math.max(100, Math.ceil(max / 10) * 10)
  } else if (m.id === 'cost') {
    const min = Math.min(m.target, ...items.flatMap((it) => it.history.map((p) => p.value)))
    opts.yAxis.min = Math.max(0, Math.floor((min - 10) / 10) * 10)
  }
  opts.yAxis.axisLabel.formatter = (v) => fmt(v) + (m.unit === '%' ? '%' : '')
  opts.tooltip = {
    ...mouse,
    formatter: (pts) =>
      '<strong>' +
      pts[0].axisValue +
      '　' +
      m.name +
      '</strong><br/>' +
      pts
        .map(
          (p) =>
            p.marker +
            ' ' +
            p.seriesName +
            '　' +
            fmt(p.value) +
            m.unit +
            (items[p.seriesIndex].history[p.dataIndex].warn ? '　越界' : ''),
        )
        .join('<br/>') +
      '<br/>目标　' +
      (m.direction === 'above' ? '≤ ' : '≥ ') +
      m.target +
      m.unit,
  }
  opts.series = items.map((it, i) => {
    const color = i === 0 ? palette.signal : palette.signal2
    return {
      name: i === 0 ? 'L01' : 'L02',
      type: 'line',
      data: it.history.map((p, idx) => ({
        value: p.value,
        symbolSize: idx === times.length - 1 ? 10 : p.warn ? 8 : 6,
      })),
      color,
      symbol: 'circle',
      showAllSymbol: true,
      lineStyle: { width: 2.6 },
      itemStyle: { color, borderWidth: 1.5, borderColor: palette.paper },
      areaStyle: { color: faded(color), opacity: 1 },
      markLine:
        i === 0
          ? {
              silent: true,
              animation: false,
              symbol: ['none', 'none'],
              lineStyle: { color: palette.threshold, type: 'dashed', width: 1.5 },
              label: { show: false },
              data: [{ yAxis: m.target }],
            }
          : undefined,
    }
  })
  return opts
}

export function ShiftTrend({ items }) {
  return (
    <Chart
      name={items[0].name + '两条产线最近十二个窗口趋势'}
      build={(palette) => shiftOptions(items, palette)}
    />
  )
}

function ledgerOptions(daily, budget, palette) {
  const opts = axes(
    daily.map((d) => d.date.slice(5).replace('-', '/')),
    palette,
    true,
  )
  opts.yAxis.max = Math.ceil(Math.max(budget, daily.at(-1).spent) / 4) * 4
  opts.yAxis.interval = opts.yAxis.max / 4
  opts.yAxis.axisLabel.formatter = (v) => (v >= 10000 ? fmt(v / 10000) + '万' : fmt(v))
  opts.tooltip = {
    ...mouse,
    formatter: (pts) => {
      const d = daily[pts[0].dataIndex]
      return (
        '<strong>' +
        d.date +
        '</strong><br/>累计已用　' +
        amount(d.spent) +
        '<br/>当日拆检　' +
        amount(d.day_booked) +
        '<br/>当日其他　' +
        amount(d.day_other)
      )
    },
  }
  opts.series = ['booked', 'other'].map((key, i) => ({
    type: 'line',
    name: i ? '其他支出' : '拆检入账',
    stack: 'total',
    step: 'end',
    data: daily.map((d) => d[key]),
    color: i ? palette.signal2 : palette.signal,
    showSymbol: daily.length === 1,
    symbol: 'circle',
    symbolSize: 7,
    lineStyle: { width: 2 },
    areaStyle: { opacity: i ? 0.38 : 0.65 },
  }))
  return opts
}

export function LedgerTrend({ daily, budget }) {
  return (
    <Chart
      daily
      name={'本季按入账日累计支出 ' + daily.at(-1).spent + ' 元'}
      build={(palette) => ledgerOptions(daily, budget, palette)}
    />
  )
}
