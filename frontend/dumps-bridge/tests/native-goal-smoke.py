"""Run the complete upstream ui-goal apply() on real Cordis with test-only service doubles."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

bridge = Path(__file__).resolve().parents[1]
modules = Path(sys.argv[1]).resolve()
with tempfile.TemporaryDirectory(prefix='natsum-goal-vite-') as folder:
    tmp = Path(folder)
    (tmp / 'node_modules').symlink_to(modules)
    ref = bridge.parent / 'references/dumps'
    (tmp / 'entry.ts').write_text('''import {Context} from '@dumps/cordis'; import {SlotRegistry} from %s; import {activateDumpsGoalPlugin} from %s;
(async()=>{const ctx=new Context(); await ctx.plugin(SlotRegistry).await(); const slots=ctx.get('slots');
slots.register({name:'root',children:{'conversation.input.dock':{kind:'list',scope:'session'},'conversation.chat.node':{kind:'keyed',scope:'session'},'conversation.user.text.node':{kind:'keyed',scope:'session'}}},()=>null);
const projection={goal:{id:'goal-test',revision:7,objective:'test',phase:'active',maxGoalRounds:4}};
ctx.provide('sessions',{binding:()=>({session:{getSnapshot:()=>({running:false}),subscribe:()=>()=>{},projections:{faceOf:()=>({getSnapshot:()=>projection,subscribe:()=>()=>{}})}}})});
let called:any; const goals={pause:async(...args:any[])=>{called=args;return {ok:true,value:{}}}};
ctx.provide('remote',{goals,$on:()=>()=>{}});ctx.provide('remote.goals',goals);
ctx.provide('locale',{register:()=>()=>{}});ctx.provide('uiConversation',{events:{register:()=>()=>{}},userText:{register:()=>()=>{}}});
const result=await activateDumpsGoalPlugin(ctx);if(result.status!=='active')throw Error(JSON.stringify(result));
await new Promise(r=>setTimeout(r,10));const entry=slots.entries('conversation.input.dock')[0];if(!entry?.inject)throw Error('original goal entry missing');
const face=entry.inject('session-test'); await face.onPause();if(called?.[0]!=='session-test'||called?.[1]?.id!=='goal-test'||called?.[1]?.revision!==7)throw Error('wrong goal command');
await result.dispose();await new Promise(r=>setTimeout(r,10));if(slots.entries('conversation.input.dock').length!==0)throw Error('plugin unload leaked slot');
await ctx.fiber.dispose();(window as any).result='Complete upstream goal plugin activated, registered, routed CAS and unloaded'})().catch(e=>{(window as any).failure=String(e)});''' % (json.dumps(str(ref / 'packages/client/ui-renderer/src/client/registry.ts')), json.dumps(str(bridge / 'src/native-goal-plugin.ts'))))
    (tmp / 'index.html').write_text('<script type="module" src="/entry.ts"></script>')
    (tmp / 'vite.config.mjs').write_text('''import {createRequire} from 'node:module';import {dumpsFileTreeAliases} from %s;export default {resolve:{alias:dumpsFileTreeAliases(createRequire(import.meta.url))},build:{minify:false,target:'esnext'}}''' % json.dumps((bridge / 'vite.mjs').as_uri()))
    subprocess.run([str(modules / '.bin/vite'), 'build', '--config', str(tmp / 'vite.config.mjs')], cwd=tmp, check=True)
    (tmp / 'test.cjs').write_text('''const {JSDOM}=require('jsdom');const fs=require('fs'),path=require('path');const html=fs.readFileSync('dist/index.html','utf8');const js=html.match(/src="([^"]+\\.js)"/)[1];const dom=new JSDOM('',{runScripts:'dangerously',url:'http://localhost'});dom.window.eval(fs.readFileSync(path.join('dist',js),'utf8'));setTimeout(()=>{if(!dom.window.result){console.error(dom.window.failure||'plugin did not complete');process.exit(1)}console.log(dom.window.result)},300);''')
    subprocess.run(['node', 'test.cjs'], cwd=tmp, check=True)
