"""Build actual Dumps mode components and exercise their slot host with test data."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

bridge = Path(__file__).resolve().parents[1]
modules = Path(sys.argv[1]).resolve()
with tempfile.TemporaryDirectory(prefix='natsum-modes-vite-') as folder:
    tmp = Path(folder)
    (tmp / 'node_modules').symlink_to(modules)
    (tmp / 'entry.tsx').write_text('''import React from 'react'; import {createRoot} from 'react-dom/client'; import {DumpsModeControls} from %s;
let snapshot:any={connected:false}; const listeners=new Set<()=>void>(); const adapter={getSnapshot:()=>snapshot,subscribe:(f:()=>void)=>{listeners.add(f);return()=>listeners.delete(f)},exitPlan:async(id:string)=>{(window as any).plan=id;return null},selectPermission:async(id:string,value:string)=>{(window as any).permission={id,value};return true},mutateGoal:async(id:string,ref:any,action:string)=>{(window as any).goalAction={id,ref,action};return {ok:true as const}}};
(window as any).connect=()=>{snapshot={connected:true,sessionId:'test',plan:{active:true,pending:false},goal:{id:'g',revision:1,objective:'test goal',phase:'active',maxGoalRounds:3},goalActivation:{id:'g',revision:1,activation:'armed'},permissions:{currentValue:'read-only'},permissionCatalog:{options:[{value:'read-only',name:'Read only'},{value:'workspace-write',name:'Workspace write'},{value:'danger-full-access',name:'danger-full-access'}],defaultOptions:[],defaultPreset:'read-only'}};for(const f of listeners)f()};
(window as any).disconnect=()=>{snapshot={...snapshot,connected:false};for(const f of listeners)f()};
(window as any).defaultMode=()=>{snapshot={...snapshot,connected:true,plan:{active:false,pending:false},goal:null};for(const f of listeners)f()};
createRoot(document.getElementById('app')!).render(<DumpsModeControls adapter={adapter}/>);''' % json.dumps(str(bridge / 'src/mode-controls.tsx')))
    (tmp / 'index.html').write_text('<div id="app"></div><script type="module" src="/entry.tsx"></script>')
    (tmp / 'vite.config.mjs').write_text('''import {createRequire} from 'node:module'; import {realpathSync} from 'node:fs'; import {dumpsFileTreeAliases} from %s; export default {resolve:{alias:dumpsFileTreeAliases(createRequire(import.meta.url))},build:{minify:false},plugins:[{name:'check-one-react',generateBundle(_o,bundle){const ids=new Set();for(const chunk of Object.values(bundle))if(chunk.type==='chunk')for(const id of Object.keys(chunk.modules))if(/\\/react\\/cjs\\/react\\.production\\.js$/.test(id))ids.add(realpathSync(id));if(ids.size!==1)throw Error(`Expected one React core, found ${ids.size}`);console.log('React core instances:',ids.size)}}]}''' % json.dumps((bridge / 'vite.mjs').as_uri()))
    subprocess.run([str(modules / '.bin/vite'), 'build', '--config', str(tmp / 'vite.config.mjs')], cwd=tmp, check=True)
    (tmp / 'test.cjs').write_text('''const {JSDOM}=require('jsdom'); const fs=require('fs'); const path=require('path'); const html=fs.readFileSync('dist/index.html','utf8'); const js=html.match(/src="([^"]+\\.js)"/)[1]; const dom=new JSDOM('<div id="app"></div>',{runScripts:'dangerously',url:'http://localhost'}); dom.window.eval(fs.readFileSync(path.join('dist',js),'utf8')); const d=dom.window.document;
setTimeout(()=>{if(!d.body.textContent.includes('模式服务未连接')){console.error('initial:',d.querySelector('#app').innerHTML);process.exit(1)}dom.window.connect()},100);
setTimeout(()=>{const plan=d.querySelector('button[aria-label="计划模式已开启，按下关闭"]');const goal=d.querySelector('[data-goal-bar]');const perm=d.querySelector('button[aria-label^="访问模式"]');if(!plan||!goal||!perm){console.error(d.querySelector('#app').innerHTML);process.exit(2)}plan.click();const pause=goal.querySelector('button[aria-label="暂停目标"]');if(!pause){console.error(goal.innerHTML);process.exit(5)}pause.click();perm.click()},250);
setTimeout(()=>{const choice=[...d.querySelectorAll('[role="menuitem"],button')].find(e=>e.textContent.includes('Workspace write')||e.textContent.includes('工作区写入'));if(!choice){console.error('menu missing:',d.querySelector('#app').innerHTML);process.exit(7)}choice.click()},330);
setTimeout(()=>{if(dom.window.plan!=='test'||dom.window.goalAction?.ref?.revision!==1||dom.window.goalAction?.action!=='pause'||dom.window.permission?.value!=='workspace-write')process.exit(3);d.querySelector('button[aria-label^="访问模式"]').click()},400);
setTimeout(()=>{const choice=[...d.querySelectorAll('[role="menuitem"],button')].find(e=>e.textContent.includes('完全权限'));if(!choice)process.exit(8);choice.click()},480);
setTimeout(()=>{if(!d.body.textContent.includes('确认启用完全权限')||dom.window.permission?.value!=='workspace-write')process.exit(9);dom.window.disconnect()},550);
setTimeout(()=>{const plan=d.querySelector('button[aria-label="计划模式已开启，按下关闭"]');const perm=d.querySelector('button[aria-label^="访问模式"]');const goal=d.querySelector('fieldset');if(!plan?.disabled||!perm?.disabled||!goal?.disabled)process.exit(4);dom.window.defaultMode()},640);
setTimeout(()=>{if(d.querySelector('[data-goal-bar]')||d.querySelector('button[aria-label="计划模式已开启，按下关闭"]'))process.exit(6);console.log('Native plan, goal and permissions rendered; session/CAS actions, risk gate, default and disconnected disabling passed')},720);''')
    subprocess.run(['node', 'test.cjs'], cwd=tmp, check=True)
