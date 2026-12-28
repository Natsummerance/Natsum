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

async function verifyKernelSuite(env, code) {
  const child = spawn(python, ['-I','-u','-B','-X','utf8',path.join(__dirname,'portable_matrix.py'),code,resources],
    {env, stdio:'inherit', windowsHide:true})
  const status = await new Promise((resolve,reject) => child.once('error',reject).once('close',resolve))
  assert.equal(status,0,'native kernel suite')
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
  const config = {port,workspace:project,deeksuckPort:await freePort()}
  await fs.writeFile(path.join(data,'desktop.json'), JSON.stringify(config), {mode:0o600})
  const digest = async name => (await fs.readFile(path.join(resources,name+'.sha256'),'utf8')).trim().split(/\s+/)[0]
  const version = createHash('sha256').update(await digest('core')+await digest('kernels')).digest('hex')
  const code = path.join(data,'versions',version)
  let app, page, released = false
  try {
    await promisify(execFile)(python,['-I','-B','-X','utf8',path.join(resources,'desktop.py'),'--prepare'],
      {env,timeout:600000,windowsHide:true})
    const {_electron} = require(path.join(code,'backend/natsum-tools/node_modules/playwright-core'))
    const expected = JSON.parse(await fs.readFile(path.join(code,'backend/natsum-version.json'),'utf8')).version
    app = await _electron.launch({executablePath:binary, env, chromiumSandbox:true, args:['--user-data-dir='+profile,'--check-window'], timeout:120000})
    const identity = await app.evaluate(({app})=>({packaged:app.isPackaged,version:app.getVersion(),user:app.getPath('userData')}))
    assert.equal(identity.packaged,true)
    assert.equal(identity.version,expected)
    assert(!path.relative(home,identity.user).startsWith('..'))
    page = await app.firstWindow({timeout:90000})
    const failures = []
    page.on('pageerror',e=>failures.push(e.message.slice(0,300)))
    await page.waitForURL('http://127.0.0.1:'+port+'/assets/electron/natsum.html**',{timeout:60000})
    const executor = page.getByTestId('natsum-executor').first()
    await executor.waitFor({timeout:45000})
    await page.locator('[contenteditable=true]:visible').last().waitFor({timeout:20000})
    const tools = page.getByTestId('natsum-composer-tools').first()
    const menu = page.getByTestId('chat-attachment-button').first()
    console.log('Native composer ready',expected,process.platform,process.arch)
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
    assert.deepEqual(failures,[])
    assert.deepEqual(await page.evaluate(()=>({
      bridge:typeof window.gloom,sandbox:!!window.gloomPluginSandbox,mac:window.__NATSUM_MAC_DESKTOP__,
      node:typeof window.require,loading:!!document.querySelector('.natsum-wait'),
      composer:!!document.querySelector('[contenteditable=true]'),
    })),{bridge:'object',sandbox:true,mac,node:'undefined',loading:false,composer:true})
    if(mac) assert.equal(await fs.readFile(path.join(data,'window-check'),'utf8'),'ready')
    console.log('PASS native Electron, launcher, composer, kernel switching, plan visibility')
    if (withKernelSuite) {
      await app.close()
      app = null
      await verifyKernelSuite(env,code)
    }
  } catch (err) {
    if(page && !page.isClosed())console.error('Renderer path',new URL(page.url()).pathname)
    const log=await fs.readFile(path.join(data,'desktop.log'),'utf8').catch(()=>'')
    if(log)console.error(log.slice(-1000))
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
