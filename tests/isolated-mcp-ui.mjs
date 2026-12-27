// Run only with the isolated service from test_native_mcp_media_ui.py.
import { app, BrowserWindow, session } from 'electron';
import { writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { createHash } from 'node:crypto';
import { strict as assert } from 'node:assert';
const directory = process.env.NATSUM_ELECTRON_OWNER_FIXTURE;
const { workspace, origin } = JSON.parse(process.env.NATSUM_ELECTRON_OWNER_CONTEXT);
if (!directory?.includes('natsum-electron-owner-') || !workspace?.includes('natsum-native-services-'))
  throw Error('An isolated fixture is required');
const guests = [], errors = [];
const wait = async (name, predicate, timeout=18500) => {
  const end = Date.now() + timeout;
  do {
    const result = await predicate();
    if (result) return result;
    await new Promise(resolve => setTimeout(resolve, 75));
  } while (Date.now() < end);
  throw Error('Waiting for ' + name);
};
app.on('browser-window-created', (_event, window) => {
  window.webContents.on('did-attach-webview', (_event, guest) => guests.push(guest));
  window.webContents.on('console-message', (_event, details) => {
    if (details.level === 'error') errors.push(details.message.slice(0, 250));
  });
});
void app.whenReady().then(() => {
  session.defaultSession.webRequest.onBeforeRequest({urls:['http://*/*','https://*/*','ws://*/*','wss://*/*']},
    (request, callback) => callback({cancel: new URL(request.url).origin !== origin}));
});
await import('../backend/natsum-electron/bootstrap.mjs');
let window, frame;
const evaluate = code => window.webContents.executeJavaScript(code);
const capture = async name => {
  // The guest and permission sheet are composited on separate surfaces.
  await new Promise(resolve=>setTimeout(resolve,330));
  if (window && !window.isDestroyed())
    await writeFile(join(directory,name), (await window.webContents.capturePage()).toPNG());
};
void app.whenReady().then(async () => {
try {
  window = await wait('window', () => BrowserWindow.getAllWindows().find(w =>
    w.webContents.getURL().startsWith(origin + '/assets/electron/natsum.html')));
  await wait('renderer', () => evaluate('!!document.querySelector("[contenteditable=true]")'));
  await wait('parent task', () => evaluate(`(() => {
    const row = [...document.querySelectorAll('[data-task-item-key]')].find(n => n.dataset.taskItemKey.includes('sandbox-card'));
    if (row) row.click();
    return !!row;
  })()`));
  await wait('parent history', () => evaluate('document.body.innerText.includes("Open the viewer")'));
  await wait('MCP nav panel', () => evaluate(`(() => {
    const item = document.querySelector('[data-extension-item="e2e-mcp-viewer@inline/panel"]');
    if (item) item.click();
    return !!item;
  })()`));
  frame = await wait('original sandbox', () => guests.filter(g => !g.isDestroyed())
    .flatMap(g => g.mainFrame.frames).find(f => f.url.startsWith('gloom-sandbox://plugin-')));
  await wait('MCP page', () => frame.executeJavaScript('document.body?.dataset.ready==="1"'));
  await capture('sandbox.png');
  const invoke = id => frame.executeJavaScript('document.getElementById("'+id+'").click()');
  const result = () => wait('plugin response', () => frame.executeJavaScript('document.body.dataset.result'),
    process.env.NATSUM_SANDBOX_LIVE==='1' ? 115000 : 18500);
  if (process.env.NATSUM_MCP_SAMPLE==='1') {
    await invoke('sample');
    assert.equal(await result(),'ok');
    const sample = await frame.executeJavaScript('JSON.parse(document.body.dataset.sample)');
    assert.equal(sample.role,'assistant');
    assert.equal(sample.model,process.env.NATSUM_MCP_MODEL);
    assert.equal(sample.stopReason,'endTurn');
    assert.equal(sample.content.type,'text');
    if (process.env.NATSUM_SANDBOX_LIVE==='1') assert.match(sample.content.text,/61824/);
    else assert.equal(sample.content.text,'fixed native response');
  } else {
    const size=Number(process.env.NATSUM_MCP_WIDTH);
    if (size===256) {
      const png=await frame.executeJavaScript('document.querySelector("canvas").toDataURL().split(",")[1]');
      await writeFile(join(directory,'image.sha256'),createHash('sha256').update(Buffer.from(png,'base64')).digest('hex'));
    }
    await invoke('invalid');
    assert.match(await result(),/unsupported_content|unsupported image mimeType|image\/gif/);
    if (process.env.NATSUM_MCP_CONTEXT==='1') {
      const pending=async () => {
        await invoke('context');
        assert.equal(await result(),'ok');
        await wait('pending context and image', () => evaluate(`!!document.querySelector('[data-testid=plugin-ui-model-context-chip] button')
          && document.querySelectorAll('[data-composer-attachment-kind=image]').length===1
          && !!document.querySelector('[data-composer-attachment-kind=image] img')`));
      };
      await pending();
      await evaluate('document.querySelector("[data-testid=plugin-ui-model-context-chip] button").click()');
      await wait('context removal', () => evaluate('!document.querySelector("[data-composer-attachment-kind=image], [data-testid=plugin-ui-model-context-chip]")'));
      await pending();
      await pending();
      await evaluate('document.querySelector("[data-testid=v4-composer-input][contenteditable=true]").focus()');
      await window.webContents.insertText(process.env.NATSUM_MCP_PROMPT);
      await capture('follow-up.png');
      for(const type of ['keyDown','keyUp'])window.webContents.sendInputEvent({type,keyCode:'Return'});
      await wait('persisted plugin reference', () => evaluate(`!!document.querySelector('[data-testid=plugin-ui-model-context-chip]')
        && !document.querySelector('[data-testid=plugin-ui-model-context-chip] button')
        && !document.body.innerText.includes('# Plugin context:')`));
    } else {
    const confirm = async () => {
      await invoke('follow');
      await wait('image confirmation', async () => {
        const early = await frame.executeJavaScript('document.body.dataset.result');
        if (early) throw Error('No confirmation before plugin reply: '+early);
        return evaluate('document.querySelector("[role=dialog] textarea")?.value==='+JSON.stringify(process.env.NATSUM_MCP_PROMPT));
      });
    };
    await confirm();
    await wait('pending image', () => evaluate('document.querySelector("[data-testid=plugin-ui-follow-up-dialog] img")?.naturalWidth==='+size));
    await evaluate('document.querySelector("[data-testid=plugin-ui-follow-up-dialog] img").click()');
    await wait('pending preview', () => evaluate('document.querySelectorAll("[role=dialog]").length===2'));
    window.webContents.sendInputEvent({type:'keyDown',keyCode:'Escape'});
    window.webContents.sendInputEvent({type:'keyUp',keyCode:'Escape'});
    await wait('confirmation restored', () => evaluate('document.querySelectorAll("[role=dialog]").length===1'));
    await evaluate('document.querySelector("[data-testid=plugin-ui-follow-up-send]").previousElementSibling.click()');
    assert.notEqual(await result(),'ok');
    await confirm();
    await capture('follow-up.png');
    const {x,y}=await evaluate(`(() => {
      const b=document.querySelector("[data-testid=plugin-ui-follow-up-send]").getBoundingClientRect();
      return {x:Math.round(b.x+b.width/2),y:Math.round(b.y+b.height/2)};
    })()`);
    for (const type of ['mouseDown','mouseUp'])
      window.webContents.sendInputEvent({type,x,y,button:'left',clickCount:1});
    assert.equal(await result(),'ok');
    await wait('Gloom plugin source', () => evaluate('!!document.querySelector("[data-v4-user-input-source-kind=pluginUi]")'));
    }
    await wait('original media thumbnail', () => evaluate('document.querySelector("[data-v4-user-input-media-attachment] img")?.naturalWidth==='+size));
    if (process.env.NATSUM_SANDBOX_LIVE==='1')
      await wait('original assistant response', () => evaluate(`[...document.querySelectorAll('[data-conversation-selectable=true]')].at(-1)?.innerText.trim().match(/^[红绿蓝黄]色?[。.!！]?$/)`),115000);
    await capture('ack.png');
    await evaluate('document.querySelector("[data-v4-user-input-media-attachment]").click()');
    await wait('image preview', () => evaluate(`[...document.querySelectorAll("img")].some(img=>img.naturalWidth===${size} && !img.closest("[data-v4-user-input-media-attachment]"))`));
  }
  await capture('sandbox.png');
  await writeFile(join(directory,'done'),'ok');
  app.quit();
} catch (error) {
  await capture('sandbox.png').catch(() => {});
  const body = window ? await evaluate('document.body.innerText.slice(-1000)').catch(() => '') : '';
  const result = frame ? await frame.executeJavaScript('document.body.dataset.result').catch(() => '') : '';
  const windows = BrowserWindow.getAllWindows().map(w => w.webContents.getURL());
  await writeFile(join(directory,'failure.json'), JSON.stringify({error:String(error),result,body,windows,errors:errors.slice(-5)}));
  app.exit(1);
}
});
