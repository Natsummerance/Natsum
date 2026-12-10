"""Build and exercise the real file tree with host-provided dependencies.

Usage: python3 tests/smoke.py /absolute/path/to/host/node_modules
The fixture entries are test data; production supplies real workspace entries.
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

bridge = Path(__file__).resolve().parents[1]
modules = Path(sys.argv[1]).resolve()
with tempfile.TemporaryDirectory(prefix='natsum-dumps-vite-') as folder:
    tmp = Path(folder)
    (tmp / 'node_modules').symlink_to(modules)
    (tmp / 'entry.tsx').write_text('''import React from 'react'; import {createRoot} from 'react-dom/client'; import {DumpsWorkspaceTree} from %s;
const service = { readdir: async ({path}:{path:string}) => path === '/project' ? [{path:'/project/src',name:'src',type:'directory' as const},{path:'/project/readme.md',name:'readme.md',type:'file' as const}] : [{path:'/project/src/main.ts',name:'main.ts',type:'file' as const}] };
const app=createRoot(document.getElementById('app')!); app.render(<DumpsWorkspaceTree/>);
setTimeout(()=>app.render(<DumpsWorkspaceTree root="/project" service={service} onOpen={entry=>{(window as any).opened=entry.path}}/>),30);''' % json.dumps(str(bridge / 'src/workspace-tree.tsx')))
    (tmp / 'index.html').write_text('<div id="app"></div><script type="module" src="/entry.tsx"></script>')
    (tmp / 'vite.config.mjs').write_text('''import {createRequire} from 'node:module'; import {realpathSync} from 'node:fs'; import {dumpsFileTreeAliases} from %s;
export default {resolve:{alias:dumpsFileTreeAliases(createRequire(import.meta.url))},build:{minify:false},plugins:[{name:'check-one-react',generateBundle(_o,bundle){const ids=new Set();for(const chunk of Object.values(bundle))if(chunk.type==='chunk')for(const id of Object.keys(chunk.modules))if(/\\/react\\/cjs\\/react\\.production\\.js$/.test(id))ids.add(realpathSync(id));if(ids.size!==1)throw Error(`Expected one React core, found ${ids.size}: ${[...ids]}`);console.log('React core instances:',ids.size)}}]}''' % json.dumps((bridge / 'vite.mjs').as_uri()))
    subprocess.run([str(modules / '.bin/vite'), 'build', '--config', str(tmp / 'vite.config.mjs')], cwd=tmp, check=True)
    (tmp / 'test.cjs').write_text('''const {JSDOM}=require('jsdom'); const fs=require('fs'); const path=require('path'); const html=fs.readFileSync('dist/index.html','utf8'); const js=html.match(/src="([^"]+\\.js)"/)[1]; const dom=new JSDOM('<div id="app"></div>',{runScripts:'dangerously',url:'http://localhost'}); dom.window.eval(fs.readFileSync(path.join('dist',js),'utf8')); setTimeout(()=>{const d=dom.window.document;if(!d.body.textContent.includes('文件服务未连接')||d.querySelector('[data-files-path]'))process.exit(3)},15);setTimeout(()=>{ const d=dom.window.document; const rows=d.querySelectorAll('[data-files-path]'); if(rows.length!==2) {console.error('Unexpected output:',d.body.innerHTML);process.exit(1)}; d.querySelector('[data-files-path="/project/readme.md"] button').click(); d.querySelector('[data-files-path="/project/src"] button').click(); if(dom.window.opened!='/project/readme.md') process.exit(2);setTimeout(()=>{if(!d.querySelector('[data-files-path="/project/src/main.ts"]'))process.exit(4);console.log('Real Cordis + renderer + Dumps FileTree: disconnected, listing, open and expand passed')},50); },150);''')
    subprocess.run(['node', 'test.cjs'], cwd=tmp, check=True)
