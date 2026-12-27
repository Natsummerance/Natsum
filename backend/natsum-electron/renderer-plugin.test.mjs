import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {createRequire} from 'node:module';
import {transformOriginalElectronSource} from './source-policy.mjs';
import {natsumOriginalDesktopPlatformPlugin} from './renderer-plugin.mjs';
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
