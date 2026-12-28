// Native packaged Main and renderer smoke test. Uses the bundled Playwright
// driver, not a globally installed browser or a copy of the project UI.
const assert = require('node:assert/strict')
const fs = require('node:fs/promises')
const os = require('node:os')
const path = require('node:path')
const net = require('node:net')
const {execFile, spawn} = require('node:child_process')
const {promisify} = require('node:util')
const {setTimeout: delay} = require('node:timers/promises')
const {createHash} = require('node:crypto')

const resources = path.resolve(process.argv[2])
const withKernelSuite = process.argv.includes('--kernel-suite')
const win = process.platform === 'win32'
const mac = process.platform === 'darwin'
// Rosetta may translate the renderer and initialize the private browser
// profile on the first launch. Log both stages and wait on the real UI.
const coldIntel = mac && process.arch === 'x64'
const elapsed = start => ((Date.now()-start)/1000).toFixed(1)+' s'
const binary = path.resolve(resources, mac ? '../MacOS/Natsum' : win ? '../Natsum.exe' : '../natsum')
const python = path.resolve(resources, win ? 'python/python.exe' : 'python/bin/python3.13')
const names = {dsh:/DSH|DeepSeek/i, loop:/^Loop\b/i, zcode:/ZCode/i, pi:/^Pi\b/i,
  opencode:/OpenCode/i, codex:/Codex/i, claude:/Claude/i}

async function freePort() {
  const server = net.createServer()
  await new Promise((ok,no) => server.once('error',no).listen(0,'127.0.0.1',ok))
  const {port} = server.address()
  await new Promise(ok => server.close(ok))
  return port
}

// Like live_browser_research.py, use a local private address. Accept a
// request only from the same interface and exact temporary host.
async function verifyBrowserImport(origin) {
  const proof=require('node:crypto').randomUUID()
  const cookie='owned='+require('node:crypto').randomUUID()
  const requests=[]
  const addr=Object.values(os.networkInterfaces()).flat().find(v=>v && !v.internal &&
    v.family==='IPv4' && /^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)/.test(v.address))?.address
  assert(addr,'A private interface is required for the packaged intranet check')
  const server=require('node:http').createServer((req,res)=>{
    if(req.socket.remoteAddress!==addr || req.headers.host!==addr+':'+server.address().port || !['/start','/paper'].includes(req.url)){
      res.writeHead(404).end()
      return
    }
    if(req.url==='/start'){
      requests.push('session')
      res.writeHead(302,{'Set-Cookie':cookie+'; HttpOnly; Path=/; SameSite=Lax',Location:'/paper'}).end()
      return
    }
    if(req.headers.cookie!==cookie){res.writeHead(401).end();return}
    requests.push('read')
    res.writeHead(200,{'Content-Type':'text/html; charset=utf-8','Cache-Control':'no-store'})
    res.end('<title>Sample</title><main>独立资料 '+proof+'<input type="password" value="NOT_FOR_EXPORT"><div hidden>NOT_FOR_EXPORT</div></main>')
  })
  await new Promise((ok,no)=>server.once('error',no).listen(0,addr,ok))
  async function rpc(op,params={}){
    const r=await fetch(origin+'/natsum-files/v1/natsum/knowledge',{method:'POST',headers:{
      Origin:origin,'Content-Type':'application/json','X-Natsum-Intent':'1'},signal:AbortSignal.timeout(65000),
      body:JSON.stringify({sessionId:'shelf-'+proof,op,...params})})
    const result=await r.json()
    if(!r.ok) throw Error(op+' '+r.status+' '+result.error?.message)
    return result.value
  }
  try {
    assert((await rpc('browser')).enabled)
    const book=(await rpc('create',{name:'Screen test'})).id
    const url='http://'+addr+':'+server.address().port
    const item=await rpc('browserImport',{book,url:url+'/start'})
    const passage=JSON.stringify(await rpc('read',{source:item.id,seq:0}))
    assert(passage.includes(proof) && !passage.includes('NOT_FOR_EXPORT') && !passage.includes(cookie))
    assert((await rpc('browserImport',{book,source:item.id})).duplicate)
    assert.deepEqual(requests,['session','read','read'])
    console.log('Built-in browser reused the isolated login, imported only visible text')
  } catch(error) {
    console.error('Isolated browser requests',requests)
    throw error
  } finally {
    server.closeAllConnections()
    await new Promise(resolve=>server.close(resolve))
  }
}


async function verifyImportedPassage(page) {
  // Exercise the installed Electron renderer, not only the web build. Use the
  // in-app browser's actual import from this same disposable desktop.
  await page.locator('[data-composer-action-menu] button:visible').first().click({timeout:15000})
  await page.getByTestId('chat-composer-session-action-knowledge').first().click()
  const dialog=page.getByTestId('knowledge-dialog')
  const field=dialog.getByTestId('knowledge-search')
  await field.fill('独立资料')
  await field.press('Enter')
  const hit=dialog.getByTestId('knowledge-hit').first()
  assert.equal(await hit.locator('mark').first().innerText({timeout:15000}),'独立资料')
  await hit.click()
  assert.equal(await dialog.getByTestId('knowledge-passage').locator('mark').first().innerText(),'独立资料')
  await dialog.getByTestId('knowledge-back').click()
  await dialog.getByRole('button',{name:'清除',exact:true}).click()
  await dialog.getByRole('button',{name:'检索方式'}).click()
  await page.getByRole('menuitem',{name:'文风',exact:true}).click()
  assert.match(await dialog.getByTestId('knowledge-style').innerText(),/样本\s+1\s+段/)
  // The Radix menu retains the keyboard until its exit animation is over.
  // Require the library to own focus again before testing its Escape action.
  await page.waitForFunction(() => {
    const el=document.querySelector('[data-testid="knowledge-dialog"]')
    return el && !el.hasAttribute('aria-hidden') && el.contains(document.activeElement)
  },undefined,{timeout:10000})
  await page.keyboard.press('Escape')
  await dialog.waitFor({state:'hidden'})
  console.log('Packaged knowledge UI opened the original, highlighted the match and showed style statistics')
}


async function verifyKernelSuite(env, code) {
  const child = spawn(python, ['-I','-u','-B','-X','utf8',path.join(__dirname,'portable_matrix.py'),code,resources],
    {env, stdio:'inherit', windowsHide:true})
  const status = await new Promise((resolve,reject) => child.once('error',reject).once('close',resolve))
  assert.equal(status,0,'native kernel suite')
}

// Reorder only the initial live requests. Use the actual service response,
// including any restored plan and permissions. Never inject session data.
async function verifyFirstSwitch(page, executor) {
  await page.addInitScript(()=>{
    const send=window.fetch.bind(window)
    const gate=new Promise(resolve=>{window.releaseInitialRuns=resolve})
    window.fetch=async (input,init)=>{
      if(typeof input==='string' && input.endsWith('/natsum/runs') &&
          typeof init?.body==='string' && JSON.parse(init.body).watch) {
        window.waitingForInitialRuns=true
        await gate
      }
      return send(input,init)
    }
  })
  await page.reload({waitUntil:'domcontentloaded'})
  try {
    await page.waitForFunction(()=>window.waitingForInitialRuns===true)
    await page.locator('[data-testid="natsum-composer-tools"][data-effective-permission]').first().waitFor()
    await executor.waitFor()
    assert(await executor.isDisabled(),'Kernel menu opened before session restore finished')
  } finally {
    await page.evaluate(()=>window.releaseInitialRuns())
  }
  await executor.click()
  await page.getByRole('option',{name:names.dsh}).first().click()
  await page.locator('[data-testid="natsum-composer-tools"][data-effective-executor="dsh"]').first().waitFor()
  assert.match(await executor.innerText(),names.dsh)
  assert.equal(await page.getByText('当前无法切换内核，请稍后重试',{exact:true}).count(),0)
  console.log('PASS first switch after delayed session restore')
}

async function verify() {
  const home = await fs.realpath(await fs.mkdtemp(path.join(os.tmpdir(),'natsum-ui-')))
  const data = path.join(home, mac?'Library/Application Support':win?'Local':'data','Natsum')
  const profile = path.join(home,'chrome')
  const project = path.join(home, '中文 workspace')
  const port = await freePort()
  const env = Object.fromEntries(Object.entries(process.env).filter(([key])=>
    /^(SystemRoot|windir|comspec|pathext|systemdrive|programfiles|programdata|username|userdomain|processor_architecture|number_of_processors|TMPDIR|TEMP|TMP|DISPLAY|WAYLAND_DISPLAY|XAUTHORITY|XDG_RUNTIME_DIR|DBUS_SESSION_BUS_ADDRESS)$/i.test(key)))
  Object.assign(env, {HOME:home,USERPROFILE:home,CFFIXED_USER_HOME:home,
    APPDATA:path.join(home,'Roaming'), LOCALAPPDATA:path.join(home,'Local'),
    XDG_DATA_HOME:path.join(home,'data'),XDG_CONFIG_HOME:path.join(home,'.config'),
    PATH:win?path.join(process.env.SystemRoot,'System32'):'/usr/bin:/bin', LANG:'zh_CN.UTF-8'})
  await fs.mkdir(data,{recursive:true,mode:0o700})
  await fs.mkdir(project)
  if(win){
    const pointer=path.join(env.LOCALAPPDATA,'Natsum.Desktop')
    await fs.mkdir(pointer,{recursive:true})
    await fs.mkdir(path.join(home,'Plugins'))
    await fs.writeFile(path.join(pointer,'locations.json'),JSON.stringify({
      application:path.dirname(resources), runtime:data, data:path.join(home,'.natsum'), plugins:path.join(home,'Plugins')
    }))
  }
  const config = {port,workspace:project,deeksuckPort:await freePort()}
  await fs.writeFile(path.join(data,'desktop.json'), JSON.stringify(config), {mode:0o600})
  const digest = async name => (await fs.readFile(path.join(resources,name+'.sha256'),'utf8')).trim().split(/\s+/)[0]
  const version = createHash('sha256').update(await digest('core')+await digest('kernels')).digest('hex')
  const code = path.join(data,'versions',win?version.slice(0,16):version)
  const failures = [], notes = []
  let app, page, released = false, ranSuite = false
  try {
    await promisify(execFile)(python,['-I','-B','-X','utf8',path.join(resources,'desktop.py'),'--prepare'],
      {env,timeout:600000,windowsHide:true})
    const {_electron} = require(path.join(code,'backend/natsum-tools/node_modules/playwright-core'))
    const expected = JSON.parse(await fs.readFile(path.join(code,'backend/natsum-version.json'),'utf8')).version
    const launchTime=Date.now()
    app = await _electron.launch({executablePath:binary, env, chromiumSandbox:true, args:['--user-data-dir='+profile,'--check-window','--no-proxy-server'], timeout:120000})
    const identity = await app.evaluate(({app})=>({packaged:app.isPackaged,version:app.getVersion(),user:app.getPath('userData')}))
    assert.equal(identity.packaged,true)
    assert.equal(identity.version,expected)
    assert(!path.relative(home,identity.user).startsWith('..'))
    page = await app.firstWindow({timeout:90000})
    page.on('pageerror',e=>failures.push((e.stack || e.message).slice(0,600)))
    page.on('response',r=>{
      if(r.status()>=400)notes.push([r.status(),new URL(r.url()).pathname])
    })
    page.on('requestfailed',r=>notes.push([r.failure()?.errorText,new URL(r.url()).pathname]))
    page.on('console',m=>{ if(m.type()==='error')notes.push(m.text().slice(0,300)) })
    await page.waitForURL('http://127.0.0.1:'+port+'/assets/electron/natsum.html**',{timeout:60000})
    console.log('Native window URL ready in',elapsed(launchTime))
    const executor = page.getByTestId('natsum-executor').first()
    await executor.waitFor({timeout:coldIntel?180000:45000})
    await page.locator('[contenteditable=true]:visible').last().waitFor({timeout:45000})
    const tools = page.getByTestId('natsum-composer-tools').first()
    const menu = page.getByTestId('chat-attachment-button').first()
    console.log('Native composer ready',expected,process.platform,process.arch,elapsed(launchTime))
    if(win||mac){
      assert.equal(await page.evaluate(()=>window.__NATSUM_DESKTOP_PLATFORM__),process.platform)
      await page.getByTestId('task-settings-button').first().click({timeout:15000})
      if(win){
        await page.getByTestId('settings-section-nav-general').first().click({timeout:12000})
        for(const location of [path.dirname(resources),path.join(home,'.natsum'),path.join(home,'Plugins')]){
          await page.getByText(location,{exact:true}).first().waitFor({timeout:15000})
        }
      }
      await page.getByTestId('settings-section-nav-computerUse').first().click({timeout:12000})
      const control=page.getByTestId('computer-control-toggle')
      await control.waitFor({timeout:12000})
      for(const enabled of [true,false]){
        await control.click()
        await page.waitForFunction(next=>document.querySelector('[data-testid=computer-control-toggle]')?.getAttribute('aria-checked')===String(next),enabled,{timeout:15000})
      }
      await page.getByTestId('settings-section-nav-browser').first().click({timeout:12000})
      const browser=page.getByRole('switch',{name:/^(启用浏览器控制|Enable browser control)$/i}).first()
      await browser.waitFor({timeout:12000})
      const label=await browser.getAttribute('aria-label')
      for(const enabled of [true,false]){
        await browser.click({timeout:15000})
        await page.waitForFunction(({label,next})=>{
          const el=[...document.querySelectorAll('[role="switch"]')].find(s=>s.getAttribute('aria-label')===label)
          return el?.getAttribute('aria-checked')===String(next)&&!el.disabled
        },{label,next:enabled},{timeout:15000})
        if(enabled)await verifyBrowserImport('http://127.0.0.1:'+port)
      }
      assert(!/安装扩展|安装插件|install (?:the )?(?:chrome )?extension|chrome:\/\/extensions/i.test(await page.locator('body').innerText()))
      await page.getByText(/^(返回工作区|Back to workspace)$/i).first().click({timeout:15000})
      console.log('Device settings',process.platform,'browser + desktop control',win?'Windows storage roots':'')
      await verifyImportedPassage(page)
    }
    for (const [key,pattern] of Object.entries(names)) {
      await executor.click()
      const option = page.getByRole('option',{name:pattern}).first()
      assert(await option.isEnabled(),key)
      // Claude is the separately licensed, opt-in SDK. Don't download it
      // just because someone opened the application or a test inspected it.
      if(key==='claude' && !withKernelSuite){await page.keyboard.press('Escape'); continue}
      if (key==='claude') {
        console.log('Checking first selection with the bundled npm and locked Claude SDK')
        const [response] = await Promise.all([
          page.waitForResponse(r=>new URL(r.url()).pathname.endsWith('/kernels'),{timeout:920000}),
          option.click()
        ])
        assert.equal(response.status(),200,'Claude SDK preparation failed')
      } else await option.click()
      await page.waitForFunction(id =>
        document.querySelector('[data-testid=natsum-composer-tools]')?.dataset.effectiveExecutor===id,
        key,{timeout:25000})
      assert.match(await executor.innerText(),pattern)
      await menu.click()
      const plan=page.getByTestId('chat-composer-session-action-plan')
      if (key!=='pi') await plan.first().waitFor({timeout:8000})
      else assert.equal(await plan.count(),0)
      await page.keyboard.press('Escape')
      await plan.first().waitFor({state:'hidden',timeout:6000})
      console.log('Native switch',key,await tools.getAttribute('data-native-mode'))
    }
    await verifyFirstSwitch(page,executor)
    assert.deepEqual(failures,[])
    assert.deepEqual(await page.evaluate(()=>({
      bridge:typeof window.gloom,sandbox:!!window.gloomPluginSandbox,mac:window.__NATSUM_MAC_DESKTOP__,
      node:typeof window.require,loading:!!document.querySelector('.natsum-wait'),
      composer:!!document.querySelector('[contenteditable=true]'),
    })),{bridge:'object',sandbox:true,mac,node:'undefined',loading:false,composer:true})
    await assert.doesNotReject(async()=>{
      const end=Date.now()+5000
      while(Date.now()<end) {
        const ready=await fs.readFile(path.join(data,'window-check'),'utf8').catch(()=>undefined)
        if(ready==='ready')return
        await delay(100)
      }
      throw Error('Missing renderer readiness acknowledgement')
    })
    console.log('PASS native Electron, launcher, composer, kernel switching, plan visibility')
    if (withKernelSuite) {
      await app.close()
      app = null
      ranSuite = true
      await verifyKernelSuite(env,code)
    }
  } catch (err) {
    if(page && !page.isClosed()){
      console.error('Startup in private profile', await page.evaluate(()=>({
        path:location.pathname, width:innerWidth, height:innerHeight,
        gloom:typeof window.gloom,plugin:typeof window.gloomPluginSandbox,
        editor:!!document.querySelector('[contenteditable=true]'),mac:window.__NATSUM_MAC_DESKTOP__,
        initial:document.body.innerText.slice(0,500),alerts:Array.from(document.querySelectorAll('[role=alert]')).map(e=>e.textContent.slice(0,180))
      })).catch(()=>null),failures.slice(0,4),notes.slice(-12))
    }
    const log=await fs.readFile(path.join(data,'desktop.log'),'utf8').catch(()=>'')
    if(log)console.error(log.slice(-1000))
    // A failed GUI assertion must still be reported. Collect the separate
    // kernel results in this same disposable installation when possible.
    if(withKernelSuite && !ranSuite && page){
      console.error('The window check failed. Running the independent kernel checks.',err.message)
      await app?.close().catch(()=>{})
      app = null
      await verifyKernelSuite(env,code).catch(e=>console.error(e.message))
    }
    throw err
  } finally {
    await app?.close().catch(()=>{})
    for(let i=0;i<65;i++){
      try {await fetch('http://127.0.0.1:'+port+'/',{signal:AbortSignal.timeout(500)})}
      catch {released=true;break}
      await delay(150)
    }
    if(released) await fs.rm(home,{recursive:true,force:true,maxRetries:10,retryDelay:150})
    else throw Error('Desktop owner remained live after an idle exit')
  }
}
verify().catch(error=>{console.error(error);process.exitCode=1})
