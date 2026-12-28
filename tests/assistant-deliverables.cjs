// Actual Gloom timeline plus Natsum Host. Run against an owned, disposable project only.
'use strict'
const assert = require('node:assert/strict')
const path = require('node:path')
const {chromium} = require('../frontend/gloom-app/node_modules/playwright-core')
const {origin, sid, portrait, headerSamples, mobile = false, live = false} = JSON.parse(process.argv[2])
assert.equal(new URL(origin).hostname, '127.0.0.1')
assert.equal(new URL(origin).origin, origin)
assert.equal(sid, 'owned-output-fixture')

async function checkHeaderReads(samples) {
  const {open} = require('node:fs/promises')
  const {previewDimensions} = await import('../backend/natsum-core/src/media-dimensions.mjs')
  for(const file of samples) {
    const handle = await open(file,'r')
    let requested = 0
    try {
      const dimensions = await previewDimensions({async readFileRange({path,offset,length}) {
        assert.equal(path,file)
        requested += length
        assert(requested<=2048,'Preflight read past 2 KiB')
        const {buffer,bytesRead} = await handle.read(Buffer.alloc(length),0,length,offset)
        return buffer.subarray(0,bytesRead)
      }},file)
      assert.deepEqual(dimensions,{width:320,height:180})
      assert(requested<(await handle.stat()).size)
      if(file.endsWith('.png')) assert.equal(requested,24)
    } finally {
      await handle.close()
    }
  }
}

async function main() {
  if(headerSamples) await checkHeaderReads(headerSamples)
  const browser = await chromium.launch({executablePath:process.env.NATSUM_CHROME || (process.platform === 'darwin'
    ? path.join(__dirname, 'chrome-mac-fixture.sh') : undefined), headless:true,
    args:['--disable-background-networking','--no-proxy-server','--disable-breakpad']})
  const context = await browser.newContext({isMobile:mobile, hasTouch:mobile, locale:'zh-CN', serviceWorkers:'block',
    viewport:mobile ? {width:390,height:844} : {width:1330,height:930}})
  if(mobile) await context.addInitScript(() => { window.__NATSUM_POCKET__ = true })
  const page = await context.newPage()
  page.setDefaultTimeout(14000)
  const errors = [], requests = [], ranges = []
  const leases = new Map()
  page.on('pageerror', e => errors.push(e.message))
  page.on('response', async response => {
    if(response.url().includes('/media/')) ranges.push(response.status())
    if(!response.url().endsWith('/gloom') || response.request().method()!=='POST') return
    const data=response.request().postDataJSON()
    if(data?.service!=='mediaPreview' || data.method!=='prepare') return
    const preview=(await response.json().catch(()=>null))?.value
    if(preview?.previewId) leases.set(new URL(preview.url,origin).href,{endpoint:response.url(),
      id:preview.previewId,workspace:response.request().headers()['x-natsum-workspace']})
  })
  let dropWorkspace = !mobile && !live
  let dropped = 0
  let startPreview, startStreaming
  const previews = new Promise(resolve => { startPreview = resolve })
  const streams = new Promise(resolve => { startStreaming = resolve })
  const delayed = new Map([portrait, '海报 (终版).png', '变更图.png', '短片 成果.mp4'].map(name=>{
    let reached
    const arrival = new Promise(resolve => { reached = resolve })
    return [name, {arrival,reached}]
  }))
  await page.route('**/*', async route => {
    const u = new URL(route.request().url())
    if (dropWorkspace && u.origin === origin && u.pathname.endsWith('/workspace/info')) {
      dropWorkspace = false
      dropped++
      return route.fulfill({status:503,json:{error:{code:'warming_up'}}})
    }
    if(u.origin !== origin || (!live && /\/(chat|kernels)$/.test(u.pathname))) {
      requests.push(u.pathname)
      return route.abort()
    }
    if(!live && u.pathname.endsWith('/gloom') && route.request().method()==='POST') {
      const request = route.request().postDataJSON()
      const name = request?.args?.[0]?.path
      const pending = typeof name==='string' && delayed.get(path.basename(name))
      if(pending && ((request?.service==='file' && request.method==='readMediaPreview') ||
         (request?.service==='mediaPreview' && request.method==='prepare'))) {
        pending.reached()
        await previews
      }
    }
    if(!live && u.pathname.includes('/natsum/media/')) await streams
    return route.continue()
  })
  const card = title => page.locator('[data-preview-card-title="'+title+'"]')
  const image = card('海报 (终版).png').locator('img[data-markdown-image]')
  const video = card('短片 成果.mp4').locator('video')
  const audio = card('测 试.wav').locator('audio')
  const geometry = async () => page.locator('[data-inline-result]').evaluateAll(async cards => {
    const boxes = {}
    await Promise.allSettled(cards.flatMap(card => card.getAnimations().map(a => a.finished)))
    for(const item of cards) {
      const title = item.dataset.previewCardTitle
      if(item.dataset.inlineResult==='audio' || title==='图文.png') continue
      const group = item.closest('[data-markdown-image-gallery]').getBoundingClientRect()
      const controls = item.lastElementChild.querySelectorAll('button')
      if(controls.length!==2) throw Error('Missing open or menu action for ' + title)
      for(const [key,node] of Object.entries({frame:item.firstElementChild,open:controls[0],menu:controls[1]})) {
        const {left,top,width,height} = node.getBoundingClientRect()
        boxes[title+' '+key] = [left-group.left,top-group.top,width,height]
      }
    }
    return boxes
  })
  const unchanged = async (before, stage) => {
    const after = await geometry()
    for(const [name,box] of Object.entries(before)) {
      assert(after[name]?.every((value,i) => Math.abs(value-box[i])<=1),
        JSON.stringify({name,stage,before:box,after:after[name]}))
    }
  }
  const verify = async () => {
    await page.getByText('Output ready.',{exact:true}).first().waitFor()
    await card('海报 (终版).png').scrollIntoViewIfNeeded()
    await image.waitFor()
    const upright=card(portrait).locator('img[data-markdown-image]')
    await upright.scrollIntoViewIfNeeded()
    await upright.waitFor()
    await card('变更图.png').locator('img[data-markdown-image]').waitFor()
    await card('短片 成果.mp4').scrollIntoViewIfNeeded()
    await video.waitFor()
    await card('测 试.wav').scrollIntoViewIfNeeded()
    await audio.waitFor()
    await page.waitForFunction(() => {
      const media = [...document.querySelectorAll('[data-preview-card-title] :is(audio,video)')]
      const images = [...document.querySelectorAll('img[data-markdown-image]')]
      return media.length===2 && media.every(el => el.readyState >= 1 && el.controls && el.paused) &&
        images.length===4 && images.every(el => el.naturalWidth > 0)
    })
    assert.equal(await card('海报 (终版).png').count(),1)
    const [left,right] = await Promise.all(['海报 (终版).png','变更图.png'].map(name=>card(name).boundingBox()))
    assert(mobile ? left.y+left.height<=right.y : left.x+left.width<=right.x)
    for(const file of ['失效.png','越界.png','示例.png','outside.png','not-a-local.mp4'])
      assert.equal(await card(file).count(),0,file)
    assert(await video.evaluate(el => el.playsInline && el.videoWidth === 320))
    for (const item of [image,video,audio,upright]) {
      const box = await item.boundingBox()
      assert(box && box.x >= 0 && box.x + box.width <= page.viewportSize().width + 1)
      const layout=await item.evaluate(e=>{
        const parent=e.closest('[data-preview-card-title]')
        const {width,height,left}=parent.getBoundingClientRect()
        const css=getComputedStyle(parent)
        return {width,height,left,kind:parent.dataset.inlineResult,
          border:css.borderLeftWidth,padding:css.paddingTop,bg:css.backgroundColor,
          overflow:parent.scrollWidth-parent.clientWidth,
          natural:e.videoWidth?e.videoWidth/e.videoHeight:e.naturalWidth/e.naturalHeight}
      })
      assert.equal(layout.border,'0px')
      assert.equal(layout.padding,'0px')
      assert.equal(layout.bg,'rgba(0, 0, 0, 0)')
      assert(layout.overflow<=1,JSON.stringify(layout))
      if(layout.kind==='audio'){
        assert(layout.height<=44 && layout.width<=449,JSON.stringify(layout))
      }else{
        assert(Math.abs(box.x-layout.left)<1,JSON.stringify(layout))
        assert(layout.height-box.height<=33,JSON.stringify(layout))
        assert(layout.width-box.width<=20,JSON.stringify(layout))
        assert(Math.abs(box.width/box.height-layout.natural)<0.02,JSON.stringify(layout))
        if(layout.kind==='image')assert(box.width<=480 && box.height<=200)
        else assert(box.width<=380 && box.height<=320)
      }
    }
    const [audioBox,videoBox]=await Promise.all([audio.boundingBox(),video.boundingBox()])
    assert(audioBox.y+audioBox.height<=videoBox.y || videoBox.y+videoBox.height<=audioBox.y)
  }
  try {
    if(live) await page.emulateMedia({reducedMotion:'reduce'})
    await page.goto(origin+'/?session='+sid,{waitUntil:'domcontentloaded'})
    if(live) {
      const actor = page.getByTestId('natsum-executor').first()
      await actor.click()
      await page.getByRole('option',{name:'Pi · Agent Loop',exact:true}).first().click()
      await page.locator('[contenteditable=true]:visible').last().click()
      await page.keyboard.insertText('Show the isolated fixture.')
      const accepted = page.waitForResponse(r => r.url().endsWith('/chat'))
      accepted.catch(()=>{})
      await page.keyboard.press('Enter')
      const mark = page.locator('[data-chat-loading-icon] svg:visible').last()
      await mark.waitFor()
      const coords = await mark.locator('circle').evaluateAll(dots => dots.filter(d=>+d.getAttribute('opacity')>0.99)
        .map(dot => [dot.cx.baseVal.value,dot.cy.baseVal.value]))
      assert.equal(coords.length,29)
      for(const [axis,expected] of [[0,10],[1,12]]) {
        const nums = coords.map(point=>point[axis])
        assert.equal(Math.max(...nums)-Math.min(...nums),expected)
      }
      if(process.env.DBG) await page.screenshot({path:process.env.DBG+'/running.png'})
      console.log('N confirmed')
      const response = await accepted
      assert.equal(response.status(),200)
      assert.equal(response.headers()['x-natsum-executor'],'pi')
      await card('现场验证.png').locator('img[data-markdown-image]').waitFor()
      await page.reload({waitUntil:'domcontentloaded'})
      await card('现场验证.png').locator('img[data-markdown-image]').waitFor()
      assert.deepEqual(errors,[])
      assert.deepEqual(requests,[])
      return
    }
    // Pause both the Host calls and the player's first byte request, without
    // mocking responses. Compare positions relative to the gallery as it scrolls.
    // In a narrow gallery not all rows intersect at once. Wait for each real
    // lazy request rather than treating a scroll as a completed network event.
    for(const [name, pending] of delayed) {
      await card(name).scrollIntoViewIfNeeded()
      let timeout
      try {
        await Promise.race([pending.arrival,new Promise((_,reject) => {
          timeout=setTimeout(()=>reject(Error('No delayed request for '+name)),8000)
        })])
      } finally {
        clearTimeout(timeout)
      }
    }
    await page.waitForFunction(() => document.querySelector('img[data-markdown-image]')?.naturalWidth > 0)
    const reserved = await geometry()
    for (const [title, ratio] of [[portrait,9/16],['海报 (终版).png',16/9],['变更图.png',16/9],['短片 成果.mp4',16/9]]) {
      const [, , width,height] = reserved[title+' frame']
      assert(width>0 && height>0 && Math.abs(width/height-ratio)<0.02, JSON.stringify({title,width,height,ratio}))
    }
    assert.equal(await image.count(),0)
    assert.equal(await video.count(),0)
    startPreview()
    await video.waitFor()
    await image.waitFor()
    assert.equal(await video.evaluate(el=>el.videoWidth),0)
    await unchanged(reserved,'image decoded, video waiting for metadata')
    startStreaming()
    await verify()
    await unchanged(reserved,'all decoded')
    if(process.env.DBG) await page.screenshot({path:process.env.DBG+'/cards'+mobile+'.png'})
    const source = await video.evaluate(el => el.currentSrc)
    assert(source.startsWith(origin+'/natsum-files/v1/natsum/media/'))
    const range = await page.request.get(source,{headers:{Range:'bytes=4-7'}})
    assert.equal(range.status(),206)
    assert.equal((await range.body()).toString(),'ftyp')
    await video.evaluate(async el => { el.muted=true; await el.play(); el.currentTime=1 })
    await page.waitForFunction(() => document.querySelector('[data-preview-card-title] video')?.currentTime>1)
    await video.evaluate(el => el.pause())
    // A retired Host lease must not leave a stale player after Pocket reconnects.
    const lease=leases.get(source)
    assert(lease)
    const release=await page.evaluate(async ({endpoint,id,workspace})=>(await fetch(endpoint,{
      method:'POST',headers:{'Content-Type':'application/json','X-Natsum-Intent':'1',
        ...(workspace ? {'X-Natsum-Workspace':workspace} : {})},
      body:JSON.stringify({service:'mediaPreview',method:'release',args:[{previewId:id}]})
    })).status,lease)
    assert.equal(release,200)
    await video.evaluate(el=>el.load())
    await page.waitForFunction(old=>{
      const player=document.querySelector('[data-preview-card-title] video')
      return player?.readyState>=1 && player.currentSrc!==old
    },source)
    assert(await video.evaluate(el=>el.paused))
    await unchanged(reserved,'renewed playback lease')
    await image.click()
    await page.getByRole('dialog').first().waitFor()
    if(process.env.DBG) await page.screenshot({path:process.env.DBG+'/open'+mobile+'.png'})
    await page.keyboard.press('Escape')
    await page.getByRole('dialog').first().waitFor({state:'hidden'})
    if(!mobile && !live){
      assert.equal(dropped,1,'cold start automatically retried the handshake')
      const editor=page.locator('[contenteditable=true]:visible').last()
      await editor.fill('Draft survives a failed model refresh')
      dropWorkspace=true
      const failed=page.waitForResponse(r=>r.url().endsWith('/workspace/info') && r.status()===503)
      await page.evaluate(()=>window.dispatchEvent(new Event('focus')))
      await failed
      const healthy=page.waitForResponse(r=>r.url().endsWith('/workspace/info') && r.ok())
      await page.evaluate(()=>window.dispatchEvent(new Event('online')))
      await healthy
      assert.match(await editor.innerText(),/Draft survives/)
      assert.equal(dropped,2)
      await editor.fill('')
    }
    await page.reload({waitUntil:'domcontentloaded'})
    await verify()
    assert.notEqual(await video.evaluate(el => el.currentSrc), source)
    await card('短片 成果.mp4').locator('button[aria-label]').first().click()
    await page.getByTestId('preview-pane').locator('video').first().waitFor()
    if(process.env.DBG) await page.screenshot({path:process.env.DBG+'/side'+mobile+'.png'})
    assert(ranges.includes(206))
    assert.deepEqual(errors,[])
    assert.deepEqual(requests,[])
  } catch (error) {
    if(process.env.DBG) await page.screenshot({path:process.env.DBG+'/debug'+mobile+'.png'})
    console.error({mobile,errors,requests,ranges,
      cards:await page.locator('[data-preview-card-title]').evaluateAll(nodes=>nodes.map(n=>n.dataset.previewCardTitle)),
      images:await page.locator('img[data-markdown-image]').count()})
    throw error
  } finally {
    startPreview()
    startStreaming()
    await browser.close()
  }
}
main().catch(error=>{console.error(error);process.exitCode=1})
