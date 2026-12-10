// Call after an isolated QA turn has settled. No requests are sent by this check.
const assert = require('node:assert/strict')

module.exports = async function checkComposerPerformance(page, { expectSpeed = false } = {}) {
  const dock = page.locator('[data-natsum-composer-stats]').last()
  await dock.waitFor()
  const activity = dock.locator('[data-composer-stat=activity]')
  const usage = dock.locator('[data-composer-stat=usage]')
  assert.match(await dock.locator('[data-composer-stat=elapsed]').innerText(), /秒|分/)
  assert.match(await activity.innerText(), /轮.*步/)
  if (expectSpeed) assert.match(await activity.innerText(), /[\d.]+ tok\/s/)
  assert.match(await usage.innerText(), /[\d.]+[KM]? tok/)
  assert.doesNotMatch(await dock.innerText(), /number\.|message\.|context\./)
  await activity.getByRole('button').click()
  const details = page.locator('[data-session-stats-details]')
  await details.waitFor()
  if (expectSpeed) assert.match(await details.innerText(), /TPS/)
  await page.keyboard.press('Escape')
  await details.waitFor({state: 'hidden'})
  // DSH 分组：用量胶囊是纯文本读数，不再带弹窗；总用量与缓存命中的聚合值
  // 进入上面的会话统计弹窗（数据缺席时行不渲染，这里只断言无按钮）。
  assert.equal(await usage.locator('button').count(), 0)
}
