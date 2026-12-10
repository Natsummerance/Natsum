// native-cc-switch.mjs 的 runner 侧单测：选择解析与 profile 物化。
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {mkdtemp,rm,writeFile,mkdir,readFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {ccSwitchTarget,ccSwitchProfile} from '../backend/native-cc-switch.mjs';

async function state(dir,selections,custom={}){
 await mkdir(join(dir,'native-sessions'),{recursive:true});
 await writeFile(join(dir,'cc-switch.json'),JSON.stringify({version:1,selections,custom}));
 return join(dir,'cc-switch.json');
}

test('ccSwitchTarget defaults to the relay without a state file',async()=>{
 const dir=await mkdtemp(join(tmpdir(),'natsum-cc-')),previous=process.env.NATSUM_CC_SWITCH_FILE;
 try{
  delete process.env.NATSUM_CC_SWITCH_FILE;
  assert.deepEqual(ccSwitchTarget('claude'),{mode:'relay',baseUrl:'',apiKey:''});
  await state(dir,{claude:'official',codex:'deeksuck-omlx'},{codex:[]});
  process.env.NATSUM_CC_SWITCH_FILE=join(dir,'missing.json');
  assert.deepEqual(ccSwitchTarget('codex'),{mode:'relay',baseUrl:'',apiKey:''});
  process.env.NATSUM_CC_SWITCH_FILE=join(dir,'cc-switch.json');
  assert.deepEqual(ccSwitchTarget('claude'),{mode:'official',baseUrl:'',apiKey:''});
  assert.deepEqual(ccSwitchTarget('codex'),{mode:'relay',baseUrl:'',apiKey:''});
  await state(dir,{claude:'my-relay'},{claude:[{id:'my-relay',name:'My',baseUrl:'http://127.0.0.1:9900/',apiKey:'sk'}],codex:[]});
  assert.deepEqual(ccSwitchTarget('claude'),{mode:'custom',baseUrl:'http://127.0.0.1:9900',apiKey:'sk'});
  await state(dir,{claude:'gone'},{claude:[],codex:[]});
  assert.deepEqual(ccSwitchTarget('claude'),{mode:'relay',baseUrl:'',apiKey:''});
 }finally{
  if(previous===undefined)delete process.env.NATSUM_CC_SWITCH_FILE;else process.env.NATSUM_CC_SWITCH_FILE=previous;
  await rm(dir,{recursive:true,force:true});
 }
});

test('ccSwitchProfile materialises claude settings.json like cc-switch',async()=>{
 const dir=await mkdtemp(join(tmpdir(),'natsum-cc-')),profile=join(dir,'claude');
 try{
  await mkdir(profile,{recursive:true});
  await writeFile(join(profile,'settings.json'),JSON.stringify({theme:'dark',env:{OTHER:'keep',ANTHROPIC_BASE_URL:'http://stale'}}));
  ccSwitchProfile('claude',profile,{mode:'relay'},'',''); // relay without base: keep prior files
  assert.equal(JSON.parse(await readFile(join(profile,'settings.json'),'utf8')).env.ANTHROPIC_BASE_URL,'http://stale');
  ccSwitchProfile('claude',profile,{mode:'relay'},'http://127.0.0.1:5279','token');
  let settings=JSON.parse(await readFile(join(profile,'settings.json'),'utf8'));
  assert.equal(settings.theme,'dark');
  assert.equal(settings.env.OTHER,'keep');
  assert.equal(settings.env.ANTHROPIC_BASE_URL,'http://127.0.0.1:5279');
  assert.equal(settings.env.ANTHROPIC_AUTH_TOKEN,'token');
  assert.equal(settings.env.ANTHROPIC_API_KEY,'token');
  ccSwitchProfile('claude',profile,{mode:'custom',baseUrl:'https://relay.example.com',apiKey:'sk-2'},'', '');
  settings=JSON.parse(await readFile(join(profile,'settings.json'),'utf8'));
  assert.equal(settings.env.ANTHROPIC_BASE_URL,'https://relay.example.com');
  assert.equal(settings.env.ANTHROPIC_AUTH_TOKEN,'sk-2');
  ccSwitchProfile('claude',profile,{mode:'official'});
  settings=JSON.parse(await readFile(join(profile,'settings.json'),'utf8'));
  assert.equal(settings.env.OTHER,'keep');
  assert.equal(settings.env.ANTHROPIC_BASE_URL,undefined);
  assert.equal(settings.env.ANTHROPIC_AUTH_TOKEN,undefined);
  assert.equal(settings.env.ANTHROPIC_API_KEY,undefined);
 }finally{await rm(dir,{recursive:true,force:true});}
});

test('ccSwitchProfile materialises codex config.toml managing only its own keys',async()=>{
 const dir=await mkdtemp(join(tmpdir(),'natsum-cc-')),profile=join(dir,'codex');
 try{
  await mkdir(profile,{recursive:true});
  await writeFile(join(profile,'config.toml'),'model_provider = "stale"\n[model_providers.stale]\nbase_url = "http://stale"\n[other]\nkeep = 1\n');
  ccSwitchProfile('codex',profile,{mode:'relay'},'http://127.0.0.1:5279/v1','token');
  let text=await readFile(join(profile,'config.toml'),'utf8');
  assert.equal(text.split('\n')[0],'model_provider = "natsum"');
  assert.match(text,/base_url = "http:\/\/127\.0\.0\.1:5279\/v1"/);
  assert.match(text,/env_key = "NATSUM_OPENAI_API_KEY"/);
  assert.match(text,/wire_api = "responses"/);
  assert.match(text,/\[model_providers\.stale\]/);
  assert.match(text,/\[other\]/);
  assert.equal(text.split('[model_providers.natsum]').length,2);
  ccSwitchProfile('codex',profile,{mode:'official'});
  text=await readFile(join(profile,'config.toml'),'utf8');
  assert.ok(!/^model_provider\s*=/m.test(text));
  assert.ok(!text.includes('model_providers.natsum'));
  assert.match(text,/\[model_providers\.stale\]/);
  assert.match(text,/\[other\]/);
  assert.match(text,/keep = 1/);
 }finally{await rm(dir,{recursive:true,force:true});}
});