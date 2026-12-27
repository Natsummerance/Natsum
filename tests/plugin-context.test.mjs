import assert from 'node:assert/strict';
import {test} from 'node:test';
import {mkdtemp, mkdir, writeFile, realpath, rm, symlink, unlink} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {resolvePluginContext,mergeSkillContext} from '../backend/natsum-core/src/plugin-context.mjs';
import {buildSkillMentionMarkdown} from '../backend/natsum-core/src/upstream-services.mjs';

async function fixture(t) {
 const root=await realpath(await mkdtemp(join(tmpdir(),'natsum skills-')));
 t.after(()=>rm(root,{recursive:true,force:true}));
 const profile=join(root,'profile');
 const workspace=join(root,'workspace');
 const plugin={name:'package',marketplace:'local',pluginId:'package@local',enabled:true,
  skillQualifiedNames:['package:layout'],mcpServerNames:[],subagentNames:[],conflictingPluginIds:[]};
 const dir=join(root,'kernel-homes/zcode/plugins/cache/local/package/1.0.0/skills/layout');
 await mkdir(dir,{recursive:true});
 const skill={path:join(dir,'SKILL.md'),enabled:true,scope:'plugin',pluginName:plugin.name,name:'layout'};
 const text='---\nname: layout\ndescription: exercise\n---\nUnique installed body.';
 await writeFile(skill.path,text);
 const link=buildSkillMentionMarkdown(skill.name,skill.path);
 const mention='[@包](plugin://package@local)';
 const agent={
  async getPluginReferenceCatalog({workspacePath}){assert.equal(workspacePath,workspace);return {plugins:[plugin]};},
  async getSkillReferenceCatalog({workspacePath}){assert.equal(workspacePath,workspace);return {skills:[skill]};}
 };
 return {root,workspace,plugin,skill,link,mention,call:prompt=>resolvePluginContext({profile,workspace,prompt,agent})};
}

test('only the chosen plugin is activated, unchanged Markdown and no collisions with a user skill',async t=>{
 const {workspace,link,mention,call}=await fixture(t);
 const prompt=link+' '+link+' '+mention+' $personal';
 const plugins=await call(prompt);
 const result=await mergeSkillContext({workspace,prompt,plugins,skills:{
  async buildPromptContext({prompt:source}){
   assert(!source.includes('$layout'));
   assert(source.includes('$personal'));
   return {prompt:source+'\n\nUser skill.',activatedSkillNames:['personal']};
  }
 }});
 assert.equal(result.prompt,prompt+'\n\nUser skill.');
 assert.equal(result.nativePlugin,false);
 assert.deepEqual(result.activatedSkillNames,['personal','layout']);
 assert.equal(result.pluginContext.match(/Unique installed body/g)?.length,1);
 assert(!result.pluginContext.includes('description: exercise'));
});

test('stale versions mixed with valid links and conflicting or disabled packages fail before execution',async t=>{
 const {link,call,skill,mention,plugin}=await fixture(t);
 await assert.rejects(call(link+' '+link.replace('1.0.0','0.0.1')),/版本/);
 await assert.rejects(call(link.replace('$layout','$other')),/版本/);
 plugin.conflictingPluginIds=['package@other'];
 await assert.rejects(call(mention),/冲突/);
 plugin.conflictingPluginIds=[];
 skill.enabled=false;
 await assert.rejects(call(link),/停用/);
 plugin.enabled=false;
 await assert.rejects(call(mention),/未启用/);
});

test('catalog identity and real file are checked before reading any plugin skill',async t=>{
 const {root,link,call,skill,plugin}=await fixture(t);
 plugin.marketplace='other';
 await assert.rejects(call(link),/停用/);
 plugin.marketplace='local';
 await writeFile(skill.path,'---\nname: different\n---\ntext');
 await assert.rejects(call(link),/更改/);
 await writeFile(skill.path,Buffer.alloc(1024*1024+1));
 await assert.rejects(call(link),/1 MiB/);
 await unlink(skill.path);
 const outside=join(root,'outside');
 await writeFile(outside,'unrelated');
 await symlink(outside,skill.path);
 await assert.rejects(call(link),/目录不一致/);
 assert.deepEqual(await call(buildSkillMentionMarkdown('layout',outside)),{});
});

test('a plugin carrying agents or MCP needs the native host, an explicit skill remains portable',async t=>{
 const {plugin,link,mention,call}=await fixture(t);
 assert.deepEqual((await call(mention)).activatedSkillNames,['layout']);
 plugin.subagentNames=['paint'];
 assert.deepEqual(await call(mention),{nativePlugin:true});
 assert.equal((await call(link)).nativePlugin,false);
 plugin.subagentNames=[];
 plugin.mcpServerNames=['host'];
 assert.equal((await call(mention+' '+link)).nativePlugin,true);
});
