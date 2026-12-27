// Drive the original Gloom controls. The owner, CLI, file reads, renderer and history are real.
const {chromium} = require('../frontend/gloom-app/node_modules/playwright-core')
const fs = require('node:fs')
const path = require('node:path')
const assert = require('node:assert/strict')
const {setTimeout: delay} = require('node:timers/promises')
const {origin, work, report} = JSON.parse(process.argv[2])

async function main() {
  const browser = await chromium.launch({
    executablePath: process.env.NATSUM_CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    args:['--disable-background-networking', '--no-proxy-server', '--disable-crashpad-for-testing', '--disable-breakpad']
  })
  const page = await browser.newPage({viewport:{width:1240, height:860}, locale:'zh-CN', serviceWorkers:'block'})
  const errors = []
  const trigger = page.locator('[data-summary-group-trigger]:visible').last()
  const history = page.locator('[data-testid^="chat-assistant-history-trigger-"]:visible').last()
  const summary = history.locator('[data-history-actions]')
  const group = page.locator('[data-consecutive-summary-group]:visible').last()
  const shot = async name => {
    if (!report) return
    fs.mkdirSync(report, {recursive:true})
    await page.screenshot({animations:'disabled', path:path.join(report, 'fold-' + name + '.png')})
  }
  const settings = async data => {
    const r = await page.request.post(origin + '/natsum-files/v1/natsum/settings',
      {headers:{'Origin':origin,'X-Natsum-Intent':'1'}, data})
    assert(r.ok(), 'settings ' + r.status())
    return (await r.json()).value
  }
  const checkpoint = async name => {
    const deadline = Date.now() + 20000
    while (!fs.existsSync(path.join(work, name + '.ready')) && Date.now() < deadline) await delay(40)
    assert(fs.existsSync(path.join(work, name + '.ready')), 'Pi did not reach ' + name)
  }
  const go = async (session, answer) => {
    await page.goto(origin + '/?session=' + session, {waitUntil:'domcontentloaded'})
    await page.getByText(answer, {exact:true}).last().waitFor()
  }
  const expectGroup = async (open, count) => {
    await page.locator('[data-summary-group-trigger][aria-expanded="' + open + '"]:visible').last().waitFor()
    const rows = group.locator('[data-conversation-work-items="group"] > [data-row-id]')
    if (open) await rows.nth(count - 1).waitFor()
    else await group.locator('[data-summary-group-scroll]').waitFor({state:'detached'})
    assert.equal(await rows.count(), open ? count : 0)
  }
  try {
    page.setDefaultTimeout(7000)
    page.on('pageerror', e => errors.push(String(e)))
    await page.route('**/*', route=>new URL(route.request().url()).origin === origin ? route.continue() : route.abort())
    await page.addInitScript(()=>{
      if (innerWidth < 500) window.__NATSUM_POCKET__ = true
      window.disclosureAnimations = []
      document.addEventListener('animationstart', event=>{
        if (event.target.matches('[data-consecutive-summary-group] > [data-slot="collapsible-content"]'))
          window.disclosureAnimations.push(event.animationName)
      })
    })
    await go('live', 'Start a batch')
    await page.locator('[contenteditable=true]:visible').last().click()
    await page.keyboard.insertText('Read the three test files.')
    const sent = page.waitForResponse(r=>r.url().endsWith('/chat'))
    await page.keyboard.press('Enter')
    const response = await sent
    assert.equal(response.status(), 200)
    assert.equal(response.request().postDataJSON().executor, 'pi')
    await checkpoint('continue')
    await page.locator('[data-natsum-work-mode="detailed"] [data-group-running="true"] [data-summary-group-trigger]').last().waitFor()
    await expectGroup(false, 2)
    await trigger.getByText('two.txt', {exact:true}).first().waitFor()
    await shot('live')
    await trigger.focus()
    await page.keyboard.press('Enter')
    await expectGroup(true, 2)
    fs.writeFileSync(path.join(work, 'continue'), '')
    await checkpoint('finish')
    await expectGroup(true, 3)
    await shot('appended')
    fs.writeFileSync(path.join(work, 'finish'), '')
    await page.getByText('All three files read.', {exact:true}).last().waitFor({timeout:15000})
    await history.waitFor()
    assert.equal(await summary.innerText(), '读取 3 个文件')
    await shot('history')
    await history.click()
    assert.equal(await summary.count(), 0)
    await expectGroup(true, 3)
    assert.match(await trigger.innerText(), /已查阅 3 项/)
    for (const name of ['one.txt', 'two.txt', 'three.txt']) assert((await group.innerText()).includes(name))
    // Reopening the outer process or another view should not reset an explicit inner choice.
    await history.click()
    await trigger.waitFor({state:'hidden'})
    await history.click()
    await expectGroup(true, 3)
    await page.getByTestId('natsum-view-tab-trajectory').first().click()
    await trigger.waitFor({state:'hidden'})
    await page.getByTestId('natsum-view-tab-conversation').first().click()
    await expectGroup(true, 3)
    await trigger.focus()
    await page.keyboard.press('Space')
    await expectGroup(false, 3)
    const motions = await page.evaluate(()=>window.disclosureAnimations)
    for (const name of ['collapsible-down','collapsible-up']) assert(motions.includes(name), motions)
    await shot('settled')

    await go('plan', 'Plan ready')
    const plan = page.getByRole('button',{name:'在侧边栏查看计划'})
    await plan.getByText('Read project').waitFor()
    await history.click()
    await expectGroup(false, 2)
    assert.match(await trigger.innerText(), /已查阅 2 项/)
    assert.equal(await group.getByText('Read project').count(), 0)
    await plan.press('Enter')
    await page.locator('[data-plan-detail-tool-call-id="plan-card"]').waitFor()

    await go('failed','Partial result')
    await expectGroup(true, 2)
    assert.match(await trigger.innerText(), /失败 1 项/)
    assert.doesNotMatch(await trigger.innerText(), /已执行/)
    await shot('failed-call')
    await trigger.click()
    await expectGroup(false, 2)
    await page.getByTestId('natsum-view-tab-trajectory').first().click()
    await trigger.waitFor({state:'hidden'})
    await page.getByTestId('natsum-view-tab-conversation').first().click()
    await expectGroup(false, 2)
    await history.click()
    assert.equal(await summary.innerText(), '失败 1 项，读取 1 个文件')
    await go('incomplete', 'Partial output')
    await expectGroup(true, 3)
    await history.click()
    assert.equal(await summary.innerText(), '失败 1 项，取消 1 项，未完成 1 项')

    for (const [width, theme] of [[1240,'gloom-dark'], [390,'gloom-light']]) {
      await page.setViewportSize({width,height:844})
      await page.emulateMedia({reducedMotion: width < 500 ? 'reduce' : 'no-preference'})
      await page.evaluate(theme=>localStorage.setItem('gloom-theme', theme),theme)
      await go('auto','Automatic routing')
      assert.equal(await summary.innerText(), '读取 3 个文件，修改 2 处')
      const outer = await history.boundingBox()
      assert(outer && outer.x >= 0 && outer.x + outer.width <= width + 1 && outer.height <= 33)
      await shot(theme + '-summary')
      await go('tools','Plugin results')
      await page.locator('html.theme-' + theme).waitFor()
      await history.click()
      await expectGroup(false, 3)
      assert.match(await trigger.innerText(), /已查阅 1 项，已执行 2 命令/)
      const size = await trigger.boundingBox()
      assert(size && size.x >= 0 && size.x + size.width <= width + 1 && size.height <= 33)
      await shot(theme)
      await trigger.click()
      await expectGroup(true, 3)
      await shot(theme + '-open')
      await trigger.click()
      await expectGroup(false, 3)
    }
    await page.setViewportSize({width:1240, height:860})
    await page.evaluate(()=>localStorage.setItem('gloom-locale-preference','en-US'))
    await go('auto','Automatic routing')
    assert.equal(await summary.innerText(), 'Read 3 files, made 2 edits')
    await page.evaluate(()=>localStorage.setItem('gloom-locale-preference','zh-CN'))
    for (const mode of ['compact', 'standard', 'verbose']) {
      const {revision} = await settings({})
      await settings({patch:{transcriptView:mode}, expectedRevision:revision})
      await go('tools', 'Plugin results')
      const flow = page.locator('[data-natsum-work-mode="' + mode + '"]')
      await flow.first().waitFor()
      if (mode === 'verbose') {
        await flow.locator('[data-conversation-work-items] > [data-row-id]').nth(2).waitFor()
        assert.equal(await flow.locator('[data-summary-group-trigger]').count(), 0)
      } else {
        await history.click()
        await expectGroup(false, 3)
        await trigger.click()
        await expectGroup(true, 3)
      }
    }
    assert.deepEqual(errors, [])
    console.log(JSON.stringify({piReads:3, disclosure:'live, history, tabs, keyboard, four policies',
      pluginTools:3, planOutside:true, motions:[...new Set(motions)], errors}))
  } catch (error) {
    await shot('failure')
    console.error(errors, (await page.locator('body').innerText()).slice(-560))
    throw error
  } finally {
    fs.writeFileSync(path.join(work, 'continue'), '')
    fs.writeFileSync(path.join(work, 'finish'), '')
    await browser.close()
  }
}
main().catch(error=>{console.error(error);process.exitCode=1})
