// Render the real JSX offline. No server, build artifacts or browser account required.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { transformWithEsbuild } from 'vite'

const source = readFileSync(new URL('../src/Audit.jsx', import.meta.url), 'utf8')
const { code } = await transformWithEsbuild(source, 'Audit.jsx', {
  format: 'cjs',
  jsx: 'automatic',
})
const jsx = { exports: {} }
new Function('module', 'exports', 'require', code)(jsx, jsx.exports, createRequire(import.meta.url))

const base = {
  quarter: '2026 Q2',
  budget: 100000,
  spent: 86600,
  balance: 13400,
  capacity: 297,
  price_ceiling: 41.87,
  completed: 640,
  price: 45,
  old_price: 40,
  remaining: 320,
  forecast: 101000,
  old_forecast: 99400,
  old_material_price: 14,
  material_price: 19,
  delta: 1600,
  headroom: -1000,
  breakdown: [{ name: '人工费', amount: 11520 }],
  findings: [],
  booked: 25600,
  other: 61000,
  records: [
    {
      id: 'HD-X',
      job: 'JC-A / RJ-A',
      line: 'L02',
      date: '2026-05-01',
      labor: 18,
      equipment: 8,
      labor_minutes: 15,
      equipment_minutes: 10,
      material: 14,
      total: 40,
    },
  ],
}
function audit(overrides = {}) {
  const html = renderToStaticMarkup(
    React.createElement(jsx.exports.default, {
      audit: { ...base, ...overrides },
    }),
  )
  assert.doesNotMatch(html, /NaN|Infinity|undefined/)
  return html.replace(/<[^>]*>/g, ' ')
}

test('dual prices, exact affordability, labor and equipment durations, empty review', () => {
  const text = audit()
  for (const term of [
    '¥14.00',
    '¥19.00',
    '297 块',
    '¥41.87',
    '15 分钟',
    '10 分钟',
    'JC-A / RJ-A',
    '未发现待复核差异',
    '¥11,520.00',
  ]) {
    assert.ok(text.includes(term), term)
  }
})

test('overspent balance remains negative, affordable quantity does not', () => {
  const text = audit({ budget: 86590, balance: -10, capacity: 0, price_ceiling: null, headroom: -14410 })
  assert.match(text, /−¥10\.00/)
  assert.match(text, /最多可拆.*\s0 块/)
  assert.match(text, /账面已超预算/)
  assert.doesNotMatch(text, /单盘成本上限/)
})

test('zero remaining, previous snapshots without material prices and empty rows', () => {
  const text = audit({
    old_material_price: undefined,
    material_price: undefined,
    remaining: 0,
    price_ceiling: null,
    records: [],
    findings: [{ id: 'F1', drive: 'HD-N', title: '未知工单', reason: '工单缺失' }],
  })
  assert.match(text, /未知工单/)
  assert.match(text, /暂无已入账记录/)
  assert.doesNotMatch(text, /未发现待复核差异|每套材料单价|单盘成本上限/)
})
