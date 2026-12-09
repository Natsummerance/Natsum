import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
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
