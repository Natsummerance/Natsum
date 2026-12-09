// Isolated browser check: no user profile, real services, external network or synthetic task data.
const { chromium } = require('../frontend/gloom-app/node_modules/playwright-core')
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const os = require('node:os')
const path = require('node:path')

async function main() {
  const origin = process.env.NATSUM_TEST_ORIGIN || 'http://127.0.0.1:5188'
  const expected = new URL(origin)
  assert.equal(expected.hostname, '127.0.0.1')
  const profile = await fs.mkdtemp(path.join(os.tmpdir(), 'natsum-browser-'))
  const out = path.resolve(__dirname, '../reports/offline-browser')
  await fs.mkdir(out, { recursive: true })
  const result = { origin, externalRequestsBlocked: 0, apiRequestsBlocked: 0, websocketAttemptsBlocked: 0, consoleErrors: [], pageErrors: [], checks: {} }
  let context
  try {
    context = await chromium.launchPersistentContext(profile, {
      executablePath: '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
      headless: true,
      viewport: { width: 1440, height: 900 },
      locale: 'zh-CN',
      serviceWorkers: 'block',
      args: ['--disable-background-networking', '--no-proxy-server', '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1'],
    })
    await context.route('**/*', async route => {
      const url = new URL(route.request().url())
      if (url.origin !== expected.origin) { result.externalRequestsBlocked++; await route.abort(); return }
      if (url.pathname === '/api' || url.pathname.startsWith('/api/') || url.pathname === '/ws' || url.pathname.startsWith('/ws/')) {
        result.apiRequestsBlocked++; await route.abort(); return
      }
      await route.continue()
    })
    await context.routeWebSocket('**/*', ws => { result.websocketAttemptsBlocked++; ws.close() })
    const page = context.pages()[0] || await context.newPage()
    // Block app scripts only for the initial shell: its original SVG must already be rotated before React mounts.
    const blockScript = route => route.request().resourceType() === 'script' ? route.abort() : route.fallback()
    await page.route('**/*', blockScript)
    await page.goto(origin, { waitUntil: 'domcontentloaded', timeout: 30000 })
    const bootLogo = page.locator('.gloom-boot-loading__logo')
    await bootLogo.waitFor({ state: 'visible' })
    result.checks.startupLogoTransform = await bootLogo.evaluate(node => getComputedStyle(node).transform)
    assert.match(result.checks.startupLogoTransform, /^matrix\(0, 1, -1, 0,/)
    await page.screenshot({ path: path.join(out, 'startup-logo.png') })
    await page.unroute('**/*', blockScript)
    page.on('pageerror', error => { if (result.pageErrors.length < 30) result.pageErrors.push(error.message) })
    page.on('console', message => { if (message.type() === 'error' && result.consoleErrors.length < 30) result.consoleErrors.push(message.text()) })
    await page.goto(origin, { waitUntil: 'domcontentloaded', timeout: 30000 })
    const sidebar = page.getByTestId('sidebar')
    await sidebar.waitFor({ state: 'visible', timeout: 30000 })
    result.checks.gloomSidebarVisible = true
    const homeLogo = page.locator('[data-v4-draft-logo]:visible')
    await homeLogo.waitFor({ state: 'visible' })
    result.checks.homeLogoRotation = await homeLogo.evaluate(node => getComputedStyle(node).rotate)
    assert.equal(result.checks.homeLogoRotation, '90deg')
    const status = page.locator('.natsum-offline-status')
    await status.waitFor({ state: 'visible' })
    result.checks.offlineStatusText = (await status.innerText()).trim()
    assert.equal(result.checks.offlineStatusText, '本机工作区服务未就绪')
    const input = page.locator('[aria-placeholder*="向 Natsum 提问"]')
    await input.waitFor({ state: 'visible' })
    result.checks.inputPlaceholder = await input.getAttribute('aria-placeholder')
    const projectError = page.getByText('项目服务未连接或不可用，无法读取项目。')
    await projectError.waitFor({ state: 'visible' })
    result.checks.projectError = await projectError.innerText()
    assert.equal(await page.getByText('Error: project.service-unavailable').count(), 0)
    const filesNav = page.getByTestId('natsum-files-open')
    const filesPanel = page.getByTestId('natsum-dock-panel-files')
    await filesNav.waitFor({state:'visible'})
    result.checks.filesInitiallyClosed = await filesNav.getAttribute('aria-pressed') === 'false' && await filesPanel.count() === 0
    assert.equal(result.checks.filesInitiallyClosed,true)
    await filesNav.focus()
    await page.keyboard.press('Enter')
    await filesPanel.waitFor({state:'visible'})
    result.checks.keyboardOpen = await filesNav.getAttribute('aria-pressed') === 'true'
    assert.equal(result.checks.keyboardOpen,true)
    result.checks.filesStatus = (await filesPanel.getByRole('status').innerText()).trim()
    assert.equal(result.checks.filesStatus, '文件服务未连接。')
    await page.screenshot({ path: path.join(out, 'desktop-disconnected.png') })
    await page.getByTestId('natsum-dock-close').focus()
    await page.keyboard.press('Enter')
    await filesPanel.waitFor({state:'detached'})
    result.checks.keyboardClose = await filesNav.getAttribute('aria-pressed') === 'false'
    assert.equal(result.checks.keyboardClose, true)
    assert.deepEqual(result.pageErrors, [])
    result.success = true
  } catch (error) {
    result.success = false
    result.failure = error instanceof Error ? error.message : String(error)
    process.exitCode = 1
  } finally {
    if (context) await Promise.race([context.close(), new Promise(resolve => setTimeout(resolve, 5000))])
    await fs.rm(profile, { recursive: true, force: true })
    await fs.writeFile(path.join(out, 'result.json'), JSON.stringify(result, null, 2) + '\n')
    process.stdout.write(JSON.stringify(result, null, 2) + '\n')
  }
}
main().catch(error => { process.stderr.write(String(error) + '\n'); process.exitCode = 1 })
