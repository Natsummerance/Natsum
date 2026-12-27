// Build the editable DSH Pocket adaptation; no package installation or network access.
import {createRequire} from 'node:module';
import {mkdir,readFile} from 'node:fs/promises';
import {fileURLToPath} from 'node:url';
const root=new URL('./',import.meta.url);
const require=createRequire(new URL('../../frontend/gloom-app/package.json',root));
const {build}=require('esbuild');
await mkdir(new URL('dist/',root),{recursive:true});
await build({entryPoints:{main:fileURLToPath(new URL('main.ts',root)),gateway:fileURLToPath(new URL('src/host/gateway.ts',root))},
 outdir:fileURLToPath(new URL('dist/',root)),outExtension:{'.js':'.mjs'},bundle:true,platform:'node',format:'esm',target:'node24',sourcemap:true,
 banner:{js:'import {createRequire as natsumRequire} from "node:module";import {fileURLToPath as pocketFilePath} from "node:url";import {dirname as pocketDirname} from "node:path";const require=natsumRequire(import.meta.url);const __filename=pocketFilePath(import.meta.url);const __dirname=pocketDirname(__filename);'}});
if(process.argv.includes('--bundle-only')){
 console.log('Natsum Pocket gateway built from source');
}else{
await mkdir(new URL('assets/',root),{recursive:true});
const icon=await readFile(new URL('../../frontend/gloom-app/packages/ui/src/assets/natsum-app-icon.png',root));
const artwork='<img src="data:image/png;base64,'+icon.toString('base64')+'" />';
const {chromium}=require('playwright-core');
const browser=await chromium.launch({executablePath:process.env.NATSUM_CHROME||'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true});
try{
 for(const [name,size] of [['apple-touch-icon.png',180],['icon-192.png',192],['icon-512.png',512]]){
  const page=await browser.newPage({viewport:{width:size,height:size}});
  await page.setContent('<style>html,body{margin:0;background:#161616}img{display:block;width:100vw;height:100vh}</style>'+artwork);
  await page.screenshot({path:fileURLToPath(new URL('assets/'+name,root))});await page.close();
 }
}finally{await browser.close();}
console.log('Natsum Pocket source build complete');
}
