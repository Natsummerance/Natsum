// NATSUM_RECENT_UI=1 NATSUM_PROJECT_DIST=<isolated web dist> node tests/projects-browser.cjs
// The runner supplies two temporary workspaces, SQLite history and the local auth test server.
const assert = require('node:assert/strict')
const path = require('node:path')

module.exports = async function checkRecentSessions({ page, info, output, report }) {
  const recent = page.getByTestId('conversation-section')
  const row = id => recent.getByTestId('task-item-' + id)
  const other = row('synthetic-session')
  const current = row('check-loop')
  const signIn = page.getByTestId('natsum-account-sign-in')
  const account = page.getByTestId('login-trigger')
  const reload = () => page.reload({ waitUntil: 'domcontentloaded' })
  const appendFixture = (root, sessionId, started, text = sessionId, answer = sessionId) =>
    page.evaluate(async ({ root, sessionId, started, text, answer }) => {
      const response = await fetch('/natsum-files/v1/natsum/history', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Natsum-Intent': '1', 'X-Natsum-Workspace': encodeURIComponent(root) },
        body: JSON.stringify({ op: 'append', sessionId, expectedTurnCount: 0,
          turn: { id: 'turn-' + sessionId, text, answer, reasoning: '', model: 'fixture-model',
            provider: 'oMLX', started, ended: started + 100, state: 'completedSuccess' },
        }),
      })
      if (!response.ok) throw Error('History fixture failed: ' + response.status)
    }, { root, sessionId, started, text, answer })
  const controllerResult = method => page.waitForResponse(response => {
    if (!response.url().endsWith('/gloom') || response.request().method() !== 'POST') return false
    const request = response.request().postDataJSON()
    return request?.service === 'windowController' && request?.method === method
  }).then(async response => {
    assert(response.ok(), method + ' returned ' + response.status())
    return (await response.json()).value
  })
  const menu = async (id, key, item = row(id)) => {
    await item.hover()
    await item.getByTestId('task-more-menu-' + id).click()
    await page.getByTestId('task-menu-' + key + '-' + id).click()
  }
  await current.waitFor()
  await recent.getByText('最近会话', { exact: true }).first().waitFor()
  assert.equal(await recent.count(), 1)
  assert.equal(await page.getByTestId('project-section').count(), 1)
  assert.equal(await other.count(), 0, 'an unregistered workspace must stay private')
  await signIn.click()
  const dialog = page.getByRole('dialog')
  await dialog.locator('#natsum-deeksuck-username').waitFor()
  await dialog.screenshot({ path: path.join(output, 'sign-in-dialog.png'), animations: 'disabled' })
  await page.locator('#natsum-deeksuck-username').fill('fixture-user')
  await page.getByRole('dialog').locator('input[type=password]').first().fill('synthetic-password')
  await page.getByTestId('natsum-deeksuck-login-submit').click()
  await page.getByTestId('natsum-account-logout').waitFor()
  await page.keyboard.press('Escape')
  await reload()
  await account.getByText('fixture-user', { exact: true }).waitFor()
  await account.getByText('F', { exact: true }).waitFor()
  assert.equal(await signIn.count(), 0)
  await page.screenshot({ path: path.join(output, 'signed-in.png') })
  await account.click()
  await page.getByTestId('profile-menu-name').filter({ hasText: 'fixture-user' }).waitFor()
  await page.getByTestId('natsum-account-open').click()
  await dialog.getByRole('heading', { name: 'fixture-user', exact: true }).waitFor()
  const pocketToggle = dialog.getByRole('switch', { name: 'Pocket 远控' })
  await pocketToggle.and(page.locator(':enabled')).waitFor()
  await dialog.getByTestId('natsum-remote-online').filter({ hasText: '已停用' }).waitFor()
  assert.equal(await dialog.locator('p:not(.sr-only):visible').count(), 0)
  await dialog.screenshot({ path: path.join(output, 'account-dialog.png'), animations: 'disabled' })
  await pocketToggle.click()
  await dialog.getByRole('alert').filter({ hasText: 'DeekSuck' }).waitFor()
  assert.equal(await pocketToggle.isChecked(), false)
  await page.getByTestId('natsum-account-logout').click()
  await signIn.waitFor()
  await current.waitFor()
  report.checks.push('Guest login, Deeksuck session restore, initial avatar and sign-out retain local history')

  // Do not visit the other project first. Its history predates the project registration.
  await page.evaluate(async root => {
    const response = await fetch('/natsum-files/v1/natsum/gloom', {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Natsum-Intent': '1' },
      body: JSON.stringify({ service: 'project', method: 'saveProject', args: [{ name: 'Other project', roots: [root] }] }),
    })
    if (!response.ok) throw Error('Project registration failed: ' + response.status)
  }, info.other)
  await reload()
  await other.waitFor()
  await current.waitFor()
  const ids = await recent.locator('[data-task-item-key]').evaluateAll(nodes => nodes.map(n => n.dataset.testid))
  assert.equal(ids.length, 8)
  assert.equal(new Set(ids).size, ids.length)
  assert.equal(ids.at(-1), 'task-item-synthetic-session')
  await page.screenshot({ path: path.join(output, 'recent.png') })
  const pin = controllerResult('mutateTask')
  await menu('synthetic-session', 'pin')
  await pin
  await reload()
  const pinned = page.getByTestId('project-pinned-tasks').getByTestId('task-item-synthetic-session')
  await pinned.waitFor()
  await other.waitFor()
  assert.equal(await recent.locator('[data-task-item-key]').last().getAttribute('data-testid'), 'task-item-synthetic-session')
  const unpin = controllerResult('mutateTask')
  await menu('synthetic-session', 'pin')
  await unpin
  await pinned.waitFor({ state: 'detached' })
  await menu('synthetic-session', 'rename')
  const edit = page.getByRole('dialog').getByRole('textbox')
  await edit.fill('Renamed in other project')
  assert.equal(await edit.getAttribute('aria-label'), '任务名称')
  assert((await page.getByRole('dialog').boundingBox()).width <= 448)
  await edit.press('Enter')
  await other.filter({ hasText: 'Renamed in other project' }).waitFor()
  await reload()
  await other.filter({ hasText: 'Renamed in other project' }).waitFor()
  await other.click()
  await page.waitForURL(url => url.searchParams.get('workspace') === info.other && url.searchParams.get('session') === 'synthetic-session')
  await page.getByText('Synthetic answer', { exact: true }).first().waitFor()
  // The same task ID may exist in two directories. Never identify a deletion by ID alone.
  await appendFixture(info.other, 'check-codex', 300, 'Duplicate in other', 'Other workspace answer')
  await reload()
  const pending = page.locator('[data-confirm-intent="task-row-delete-session"]')
  const removed = row('check-codex').filter({ hasText: 'Request codex' })
  const retained = row('check-codex').filter({ hasText: 'Duplicate in other' })
  await retained.waitFor()
  await menu('check-codex', 'delete', removed)
  await pending.waitFor()
  await pending.getByRole('button', { name: /取消/ }).click()
  await pending.waitFor({ state: 'hidden' })
  await removed.waitFor()
  await reload()
  await removed.waitFor()
  await menu('check-codex', 'delete', removed)
  const deletion = controllerResult('permanentlyDeleteArchivedTask')
  await pending.getByTestId('confirm-dialog-confirm').click()
  const deletionResult = await deletion
  assert.equal(deletionResult.status, 'deleted')
  assert.equal(deletionResult.sessionId, 'check-codex')
  await removed.waitFor({ state: 'detached' })
  await reload()
  await current.waitFor()
  assert.equal(await removed.count(), 0)
  await page.getByText('Synthetic answer', { exact: true }).first().waitFor()
  await retained.click()
  await page.getByText('Other workspace answer', { exact: true }).first().waitFor()
  report.checks.push('Cancellation preserves the target, confirmation deletes only the intended project copy despite identical task IDs')
  await current.click()
  await page.waitForURL(url => url.searchParams.get('workspace') === info.launch && url.searchParams.get('session') === 'check-loop')
  await page.getByText('Answer loop', { exact: true }).first().waitFor()
  report.checks.push('Recent rows include earlier project history, ordered by time, with durable rename and two-way workspace navigation')
  // The menu acts immediately. Only the inline action asks for a second click.
  const archive = controllerResult('mutateTask')
  await menu('synthetic-session', 'archive')
  await archive
  await other.waitFor({ state: 'detached' })
  await reload()
  await current.waitFor()
  assert.equal(await other.count(), 0)
  await signIn.waitFor()
  report.checks.push('Cross-project archive persists, unrelated workspace and guest actions stay available')

  // Interleave old entries across both project roots. The native project list still pages at five.
  for (let i = 0; i < 15; i++) await appendFixture(i % 2 ? info.launch : info.other, 'page-' + i, 1000 + 200 * i)
  await reload()
  await row('page-14').waitFor()
  const entries = recent.locator('[data-task-item-key]')
  assert.equal(await entries.count(), 20)
  await recent.locator('[data-task-list-show-more]').click()
  await retained.waitFor()
  const ordered = await entries.evaluateAll(nodes => nodes.map(n => n.dataset.testid))
  assert.equal(ordered.length, 22)
  assert.deepEqual(ordered.slice(6, 21), Array.from({ length: 15 }, (_, i) => 'task-item-page-' + (14 - i)))
  assert.equal(ordered.at(-1), 'task-item-check-codex')
  report.checks.push('Show more preserves descending activity across both project roots and the 20-entry boundary')

  await page.addInitScript(() => { if (innerWidth < 500) window.__NATSUM_POCKET__ = true })
  for (const [width, theme, locale] of [[1280, 'gloom-light', 'en-US'], [390, 'gloom-dark', 'zh-CN'], [320, 'gloom-light', 'en-US']]) {
    await page.setViewportSize({ width, height: 810 })
    await page.evaluate(([theme, locale]) => {
      localStorage.setItem('gloom-theme', theme)
      localStorage.setItem('gloom-locale-preference', locale)
    }, [theme, locale])
    await page.goto(info.origin, { waitUntil: 'domcontentloaded' })
    await page.locator('html.theme-' + theme).waitFor()
    if (width < 500) {
      const back = page.getByRole('button', { name: /返回任务首页|Back to task home/ }).first()
      await back.or(current).first().waitFor()
      if (await back.isVisible()) await back.click()
      await page.locator('[data-mobile-page=home]').waitFor()
    }
    await current.waitFor()
    await recent.getByText(locale === 'zh-CN' ? '最近会话' : 'Recent chats', { exact: true }).first().waitFor()
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
    await page.screenshot({ path: path.join(output, 'recent-' + width + '.png') })
  }
  report.checks.push('Native desktop and mobile task home fit both Gloom themes in Chinese and English')
}
