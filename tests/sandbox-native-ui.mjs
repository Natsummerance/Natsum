// Run only with the isolated service from test_sandbox_native_ui.py.
import { app, BrowserWindow, session } from 'electron';
import { writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { strict as assert } from 'node:assert';
const directory = process.env.NATSUM_ELECTRON_OWNER_FIXTURE;
const { workspace, origin } = JSON.parse(process.env.NATSUM_ELECTRON_OWNER_CONTEXT);
if (!directory?.includes('natsum-electron-owner-') || !workspace?.includes('natsum-native-services-'))
  throw Error('An isolated fixture is required');
const guests = [], errors = [];
const plugin = process.env.NATSUM_MCP_PANEL === '1';
const marker = process.env.NATSUM_SANDBOX_MARKER;
const documentPath = process.env.NATSUM_MCP_TOOL;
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
  if (plugin) {
    await wait('parent history', () => evaluate('document.body.innerText.includes("Open the viewer")'));
    await wait('MCP nav panel', () => evaluate(`(() => {
      const item = document.querySelector('[data-extension-item="e2e-mcp-viewer@inline/panel"]');
      if (item) item.click();
      return !!item;
    })()`));
  } else await wait('Gen UI', () => evaluate('!!document.querySelector(\'[data-gen-ui-phase="ready"]\')'));
  frame = await wait('original sandbox', () => guests.filter(g => !g.isDestroyed())
    .flatMap(g => g.mainFrame.frames).find(f => f.url.startsWith('gloom-sandbox://plugin-')));
  if (plugin) await wait('MCP page', () => frame.executeJavaScript('document.body?.dataset.ready==="1"'));
  await capture('sandbox.png');
  if (documentPath) {
    await frame.executeJavaScript("document.getElementById('read').click()");
    await wait('plugin permission', async() => {
      const replied = await frame.executeJavaScript('document.body.dataset.opened');
      if (replied) throw Error('Unexpected response before explicit permission: ' + replied);
      return evaluate('!!document.querySelector("[data-elicitation-dialog-card]")');
    });
    // Hold across the native one-second retry boundary. A retransmission must
    // keep the original decision pending, never dismiss or duplicate the card.
    await new Promise(resolve => setTimeout(resolve, 1450));
    assert.equal(await frame.executeJavaScript('document.body.dataset.opened === undefined'), true);
    assert.equal(await evaluate('document.querySelectorAll("[data-elicitation-dialog-card]").length'), 1);
    await capture('permission.png');
    await wait('allow once', () => evaluate(`(() => {
      const item = [...document.querySelectorAll('[data-elicitation-dialog-card] [role=option]')].find(n => /允许一次|仅本次|Allow once/i.test(n.innerText));
      if (item) item.click();
      return !!item;
    })()`));
    await evaluate(`document.querySelector('[data-elicitation-dialog-footer] button:last-child:not([disabled])')?.click()`);
    const opened = await wait('approved document', () => frame.executeJavaScript('document.body.dataset.opened'));
    assert.equal(opened, documentPath);
  }
  const send = () => frame.executeJavaScript("document.body.dataset.result='';document.getElementById('follow').click()");
  const confirm = selector => wait('confirmation', () => evaluate(`(() => {
    const box = document.querySelector('[role=dialog] textarea');
    if (box?.value !== ${JSON.stringify(process.env.NATSUM_SANDBOX_PROMPT)}) return false;
    const buttons = [...box.closest('[role=dialog]').querySelectorAll('button')].filter(b => !b.querySelector('svg'));
    if (buttons.length !== 2) return false;
    ${selector}
    return true;
  })()`));
  await send();
  await confirm('buttons[0].click()');
  const cancelled = await wait('cancellation', () => frame.executeJavaScript('document.body.dataset.result'));
  assert.notEqual(cancelled, 'submitted');
  if (process.env.NATSUM_SANDBOX_COMPOSER === '1') {
    assert(!plugin);
    const field='[data-testid="v4-composer-input"][contenteditable="true"]';
    await wait('ordinary composer', () => evaluate(`!!document.querySelector('${field}')`));
    await evaluate(`document.querySelector('${field}').focus()`);
    await window.webContents.insertText(process.env.NATSUM_SANDBOX_PROMPT);
    await capture('follow-up.png');
    window.webContents.sendInputEvent({type:'keyDown',keyCode:'Return'});
    window.webContents.sendInputEvent({type:'keyUp',keyCode:'Return'});
    await wait('composer submission', () => evaluate(`!document.querySelector('${field}')?.innerText.trim() && document.body.innerText.includes(${JSON.stringify(process.env.NATSUM_SANDBOX_PROMPT)})`));
  } else {
  await send();
  await confirm('');
  await capture('follow-up.png');
  await confirm('buttons[1].click()');
  const result = await wait('follow-up acceptance', () => frame.executeJavaScript('document.body.dataset.result'));
  assert.equal(result, 'submitted');
  await wait('Gloom source row', () => evaluate(plugin
    ? `!!document.querySelector('[data-v4-user-input-source-kind="pluginUi"]')`
    : `document.querySelector('[data-v4-user-input-source="genUi"]')?.textContent.includes('Chart')`));
  }
  if (marker) await wait('model response in Gloom', () => evaluate(`[...document.querySelectorAll('[data-conversation-selectable=true]')].at(-1)?.innerText.includes(${JSON.stringify(marker)})`), 120000);
  await capture('ack.png');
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
