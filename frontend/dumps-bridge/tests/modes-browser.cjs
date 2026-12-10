// Isolated UI smoke: no user profile or real backend; blocks all non-origin and API traffic.
const { chromium } = require('../../gloom-app/node_modules/playwright-core')
const assert = require('node:assert/strict')

async function main() {
  const origin = process.env.NATSUM_TEST_ORIGIN || 'http://127.0.0.1:5188'
  assert.equal(new URL(origin).hostname, '127.0.0.1')
  const expectedOrigin = new URL(origin).origin
  const browser = await chromium.launch({
    headless: true,
    executablePath: process.env.NATSUM_CHROME_PATH || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    args: ['--disable-background-networking', '--no-proxy-server', '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1'],
  })
  try {
    const page = await browser.newPage({ serviceWorkers: 'block' })
    const errors = []
    page.on('pageerror', error => errors.push(error.message))
    await page.route('**/*', route => {
      const url = new URL(route.request().url())
      if (url.origin !== expectedOrigin || url.pathname === '/api' || url.pathname.startsWith('/api/') || url.pathname === '/ws') return route.abort()
      return route.continue()
    })
    await page.goto(origin, { waitUntil: 'domcontentloaded', timeout: 30000 })
    const panel = page.getByTestId('natsum-dumps-sidebar')
    await panel.waitFor({ state: 'visible', timeout: 30000 })
    await panel.locator('summary').click()
    await panel.getByText('模式服务未连接', { exact: true }).waitFor({ state: 'visible', timeout: 15000 })
    assert.equal(await panel.locator('[data-goal-bar]').count(), 0)
    assert.equal(await panel.getByRole('button', { name: '计划模式已开启，按下关闭' }).count(), 0)
    assert.deepEqual(errors, [])
    console.log('Natsum plugin panel shows disconnected mode service; no fabricated plan/goal and no page errors')
  } finally {
    await browser.close()
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
