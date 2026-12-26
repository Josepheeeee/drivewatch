// Run only against a new loopback instance and a disposable database.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { once } = require('node:events')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { resolve, join } = require('node:path')
const { setTimeout: delay } = require('node:timers/promises')
const assert = require('node:assert/strict')
const root = resolve(__dirname, '../..')
async function run() {
  const db = mkdtempSync(join(tmpdir(), 'dw-browser-'))
  const env = {
    PATH: process.env.PATH,
    HOME: process.env.HOME,
    PYTHONPATH: 'src',
    PROCESS_DB: join(db, 'pilot.db'),
    DRIVEWATCH_LEDGER_DIR: join(root, 'data/large-ledger'),
    DRIVEWATCH_REFERRALS: join(root, 'data/large-referrals.csv'),
    LANGSMITH_TRACING: 'false',
    LANGCHAIN_TRACING_V2: 'false',
  }
  const app = spawn(
    process.env.PYTHON || join(root, '.venv/bin/python'),
    [
      '-c',
      `
import socket, uvicorn
with socket.socket() as sock:
    sock.bind(('127.0.0.1',0))
    print(sock.getsockname()[1],flush=True)
    uvicorn.Server(uvicorn.Config('processlab.server:app',log_level='warning')).run(sockets=[sock])
`,
    ],
    { cwd: root, env, stdio: ['ignore', 'pipe', 'inherit'] },
  )
  let browser
  try {
    const port = await Promise.race([
      once(app.stdout, 'data').then(([buf]) => Number(buf.toString().trim())),
      once(app, 'exit').then(() => 0),
      once(app, 'error').then(([err]) => {
        throw err
      }),
    ])
    assert(port > 0)
    const url = 'http://127.0.0.1:' + port
    for (let i = 0; i < 80; i++) {
      if (app.exitCode !== null) throw Error('server exited')
      if (
        await fetch(url + '/health/ready')
          .then((r) => r.ok)
          .catch(() => false)
      )
        break
      await delay(200)
    }
    browser = await chromium.launch({
      channel: process.env.CHROME_CHANNEL || 'chrome',
      headless: true,
    })
    const p = await browser.newPage({ viewport: { width: 1440, height: 960 } })
    const failures = []
    p.on('pageerror', (e) => failures.push(e.message))
    p.on('response', (resp) => {
      if (resp.status() >= 400) failures.push([resp.status(), resp.url()])
    })
    p.setDefaultTimeout(8000)
    const go = async (view) => {
      await p.goto(url + '/#' + view)
      await p.locator('main[data-view="' + view + '"] footer').waitFor()
    }
    const text = (s) => p.getByText(s, { exact: true }).first()
    const label = (s) => p.getByLabel(s, { exact: true })
    await go('overview')
    await text('10.94%').waitFor()
    await p.locator('.wc-list button').filter({ hasText: '设备利用率' }).click()
    await p.locator('.plot h2').filter({ hasText: '设备利用率' }).waitFor()
    assert.equal(await label('选择产线').inputValue(), 'L02')
    await go('overview')
    await text('10.94%').waitFor()
    await p.locator('.wc-ask').click()
    const payload = p.waitForRequest((r) => r.url().endsWith('/api/agent'))
    await label('输入问题').fill('本窗不良盘率是多少？')
    await label('输入问题').press('Enter')
    assert.equal((await payload).postDataJSON().line, 'ALL')
    await p.locator('dialog .reply').filter({ hasText: '10.94' }).waitFor()
    await p.keyboard.press('Escape')
    await text('核对').click()
    await p.locator('dialog .reply').filter({ hasText: '37.84' }).waitFor()
    await p.keyboard.press('Escape')
    await go('architecture')
    await text('看技术').click()
    await text('Python 规则引擎').waitFor()
    await text('下一步').click()
    await text('成本变化，什么时候会超支？').waitFor()
    await go('history')
    await text('168,910').waitFor()
    await label('历史产线').selectOption('L02')
    await label('历史范围').selectOption('14')
    await p.locator('tr').filter({ hasText: 'B260522-L02-23' }).getByRole('button').click()
    await p.locator('.wc-batch tbody tr').first().waitFor()
    assert.equal(await p.locator('.wc-batch tbody tr').count(), 19)
    await label('仅显示不良盘').uncheck()
    assert.equal(await p.locator('.wc-batch tbody tr').count(), 98)
    await p.keyboard.press('Escape')
    await go('audit')
    await p.locator('.wc-reserve summary').click()
    await text('¥51.75').waitFor()
    await p.locator('input[name=price]').fill('43.05')
    await text('重新测算').click()
    await p.locator('.wc-reserve').filter({ hasText: '¥2.36' }).waitFor()
    await p.locator('input[name=price]').fill('45')
    await text('重新测算').click()
    await p.locator('.wc-reserve').filter({ hasText: '¥621.64' }).waitFor()
    await go('report')
    assert.equal(await p.locator('.dw-review').count(), 9)
    const link = await text('导出 Excel').getAttribute('href')
    const excel = await p.request.get(new URL(link, url).href)
    assert.equal(excel.status(), 200)
    assert.equal((await excel.body()).subarray(0, 2).toString(), 'PK')
    await text('复核').click()
    await p.locator('.dw-edit textarea').fill('合成数据验收，待补充设备履历')
    await text('保存复核').click()
    await p.locator('.dw-note').filter({ hasText: '合成数据验收' }).waitFor()
    assert.notEqual(await text('导出 Excel').getAttribute('href'), link)
    await go('monitor')
    for (const [time, count] of [
      ['08:10', '4'],
      ['08:20', '5'],
    ]) {
      await text('推进 10 分钟').click()
      await p.locator('.wc-localtime').filter({ hasText: time }).waitFor({ state: 'attached' })
      assert.equal(await p.locator('a[href="#mail"] i').textContent(), count)
    }
    await go('mail')
    await p.locator('.letters').filter({ hasText: '已恢复' }).waitFor()
    for (const width of [1440, 1120, 390]) {
      await p.setViewportSize({ width, height: 844 })
      for (const view of [
        'overview',
        'architecture',
        'history',
        'audit',
        'monitor',
        'report',
        'mail',
      ]) {
        await go(view)
        await p.evaluate(() => document.fonts.ready)
        await p.waitForTimeout(180)
        const measured = await p.evaluate(() => document.body.scrollWidth)
        assert(measured <= width, view + ' overflows ' + width + 'px: ' + measured)
      }
    }
    assert.deepEqual(failures, [])
    console.log(
      'Pilot UI OK: line drill-down, both agents, 19/98 units, reserve, review, export, alert and recovery, 7 views at 3 widths.',
    )
  } finally {
    if (browser) await browser.close()
    if (app.pid && app.exitCode === null && !app.signalCode) {
      const stopped = once(app, 'exit')
      app.kill('SIGTERM')
      await stopped
    }
    rmSync(db, { recursive: true, force: true })
  }
}
run().catch((e) => {
  console.error(e)
  process.exitCode = 1
})
