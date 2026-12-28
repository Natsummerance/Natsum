import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {createRequire} from 'node:module';
import {transformOriginalElectronSource} from './source-policy.mjs';
import {natsumOriginalDesktopPlatformPlugin} from './renderer-plugin.mjs';
import {natsumAboutArtwork} from './host-platform.mjs';
test('Electron-only build selects the unchanged original platform behind the actual preload',async()=>{
 const url=new URL('../../frontend/gloom-app/packages/web/src/natsum-native-platform.ts',import.meta.url);
 const source=await readFile(url,'utf8'),plugin=natsumOriginalDesktopPlatformPlugin();
 const transformed=plugin.transform(source,url.pathname).code;
 assert.match(transformed,/createOriginalNatsumDesktopPlatform/);assert.match(transformed,/"gloom" in window/);
 assert.ok(transformed.includes(source.slice(source.indexOf('  const port=window.__NATSUM_NATIVE_PORT__;'))));
 assert.equal(plugin.transform(source,'/unrelated.ts'),undefined);
 assert.throws(()=>plugin.transform(source.replace('export function createNatsumNativePlatform','export function changedEntry'),url.pathname),/Review/);
 assert.equal(await readFile(url,'utf8'),source);
});
test('Original Host owns the attachment connection but keeps Natsum device history',async()=>{
 const url=new URL('../../frontend/gloom-app/packages/desktop/src/host/index.ts',import.meta.url);
 const ts=createRequire(url)('typescript');
 const raw=await readFile(url,'utf8');
 const source=transformOriginalElectronSource(ts,raw,url.pathname);
 assert.match(source,/services\.register\(ISourceServerManagementService, sourceServerManagementService\)/);
 assert.match(source,/sourceServerConnectionManager\?\.getOnlineConnection\(scope\.sourceServerId\)/);
 assert.doesNotMatch(source,/createDeviceSyncStateService\(/);
 assert.throws(()=>transformOriginalElectronSource(ts,raw.replaceAll('createDeviceSyncStateService','changedService'),url.pathname),/sync-state-owner/);
});
test('Reveal in Finder or Explorer never conflates files with the original Open action',async()=>{
 const url=new URL('../../frontend/gloom-app/packages/desktop/src/main/desktopMainIpcHelpers.ts',import.meta.url);
 const ts=createRequire(url)('typescript'),raw=await readFile(url,'utf8');
 const source=transformOriginalElectronSource(ts,raw,url.pathname);
 assert.match(source,/await natsumRevealPath\(shell, target\)/);
 assert.doesNotMatch(source,/return openDarwinPathInFileManager\(target, logger\)/);
 assert.match(source,/await confirmExecutableOpen\(/);
 assert.throws(()=>transformOriginalElectronSource(ts,raw.replaceAll('openPathInFileManager','changedAction'),url.pathname),/Review file manager/);
});
test('Natsum desktop update owner keeps the original IPC state and shell, without the Gloom feed or its polling loop',async()=>{
 const root=new URL('../../frontend/gloom-app/packages/desktop/src/main/',import.meta.url);
 const ts=createRequire(root)('typescript');
 const transform=async file=>{
  const url=new URL(file,root);
  return transformOriginalElectronSource(ts,await readFile(url,'utf8'),url.pathname);
 };
 const source=await transform('autoUpdater.ts');
 assert.match(source,/createNatsumUpdates/);
 assert.match(source,/publish: setAutoUpdaterMenuState/);
 assert.match(source,/PlatformChannels\.UpdateStateChanged/);
 assert.match(source,/natsumUpdates\.initialize\(options.settingService\)/);
 assert.match(source,/natsumUpdates\.manual/);
 assert.doesNotMatch(source,/ensureAutoUpdatePollInterval\(\);/);
 assert.doesNotMatch(source,/ipcMain.handle\(PlatformChannels.DownloadUpdate/);
 for(const file of ['desktopApplicationMenu.ts','desktopCommandHandlers.ts','desktopTray.ts']){
  const menu=await transform(file);
  assert.match(menu,/DesktopCommandIds.CheckForUpdates/);
  assert.doesNotMatch(menu,/GLOOM_PRODUCT_FLAVOR === "production"/);
 }
 const main=await transform('index.ts');
 assert.match(main,/feedback_use_external_form: false/);
 assert.match(main,/GLOOM_PRODUCT_FLAVOR === "production" && !skipForceUpdateForLocalDevRuntime/);
});
test('Natsum About and tray use the app name and version, preserving Gloom attribution',async()=>{
 const root=new URL('../../frontend/gloom-app/packages/desktop/src/main/',import.meta.url);
 const ts=createRequire(root)('typescript');
 const transform=async file=>{
  const url=new URL(file,root);
  return transformOriginalElectronSource(ts,await readFile(url,'utf8'),url.pathname);
 };
 for(const file of ['desktopApplicationMenu.ts','desktopTray.ts']){
  const result=await transform(file);
  assert.match(result,/getLabel\(desktopMenuMessageIds.helpAbout\)\.replaceAll\("Gloom", "Natsum"\)/);
  if(file==='desktopTray.ts')assert.match(result,/trayOpenGloom\)\.replaceAll\("Gloom", "Natsum"\)/);
 }
 const about=await transform('about.ts');
 assert.match(about,/ABOUT_APPLICATION_NAME = "Natsum"/);
 assert.match(about,/appVersion: app\.getVersion\(\)/);
 assert.equal(JSON.parse(about.match(/aboutTitle: ("[^"]+")/)[1]),'关于 Natsum');
 assert.match(about,/Copyright © \$\{year\} Gloom\./);
 assert.match(about,/await natsumAboutArtwork\(createCustomAboutDialogHtml/);
 const raw=await readFile(new URL('aboutWindow.ts',root),'utf8');
 const js=ts.transpileModule(raw,{compilerOptions:{target:ts.ScriptTarget.ESNext,module:ts.ModuleKind.ESNext}}).outputText;
 const module=await import('data:text/javascript;base64,'+Buffer.from(js).toString('base64'));
 const html=module.createCustomAboutDialogHtml({applicationName:'Natsum',appVersion:'0.2.19',copyright:'Gloom',
  optimizationLine:'',versionLabel:'版本',okButtonLabel:'确定'});
 const image=await natsumAboutArtwork(html,new URL('../../frontend/gloom-app/packages/desktop/build/icon.png',import.meta.url));
 assert.match(image,/data:image\/png;base64,/);
 assert.match(image,/Natsum/);
 assert.match(image,/0\.2\.19/);
 assert.match(image,/Gloom/);
});
test('release notes and Rosetta guidance never send the user to an upstream download page',async()=>{
 const root=new URL('../../frontend/gloom-app/packages/desktop/src/main/',import.meta.url);
 const ts=createRequire(root)('typescript');
 for(const file of ['desktopCommandHandlers.ts','desktopArchitectureGuard.ts']){
  const url=new URL(file,root);
  const result=transformOriginalElectronSource(ts,await readFile(url,'utf8'),url.pathname);
  assert.match(result,/https:\/\/github\.com\/Natsummerance\/Natsum\/releases/);
  assert.doesNotMatch(result,/\/cn\/changelog|\/en\/changelog/);
  if(file==='desktopArchitectureGuard.ts'){
   assert.match(result,/Natsum\/releases\/latest/);
   assert.match(result,/if \(platform !== "darwin"\)/);
  }
 }
});
test('Natsum Electron keeps native inline update UI and truthful labels, no dead preview setting',async()=>{
 const root=new URL('../../frontend/gloom-app/packages/',import.meta.url),plugin=natsumOriginalDesktopPlatformPlugin();
 const transform=async file=>{
  const url=new URL(file,root);
  return plugin.transform(await readFile(url,'utf8'),url.pathname).code;
 };
 const platform=await transform('web/src/natsum-native-platform.ts');
 assert.match(platform,/openUpdateStatusWindow:undefined/);
 assert.match(await transform('ui/src/lib/desktopUpdateMenu.ts'),/return true;/);
 assert.match(await transform('ui/src/lib/productDocs.ts'),/github\.com\/Natsummerance\/Natsum#readme/);
 for(const file of ['ui/src/settingsPageHelpers.tsx','ui/src/settings-search/settingsSearchIndex.ts']){
  const code=await transform(file);
  assert.doesNotMatch(code,/"settings.receivePreviewUpdates"/);
  assert.match(code,/"settings.autoDownloadAndInstallUpdates"/);
 }
 for(const lang of ['zh-CN','en-US','es-ES','hi-IN','id-ID','ja-JP','ko-KR','pt-BR','ru-RU','tr-TR']){
  const locale=await transform('ui/src/i18n/locales/'+lang+'.ts');
  assert.match(locale,/export default \{\.\.\./);
  if(lang==='zh-CN')assert.match(locale,/"updateDialog.restartToUpdate":"显示安装包"/);
 }
});
