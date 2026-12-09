import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdtemp,mkdir,realpath,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {createNatsumHostModelView,createNatsumElectronHostPorts,getNatsumElectronHostPorts} from './host-ports.mjs';
import {callElectronPrivateProject} from './private-project-ports.mjs';
import {TaskIndexRepo,createProjectService,setDataBaseDir} from '../natsum-core/src/upstream-services.mjs';

test('Host model discovery reuses the Composer view and propagates actual catalog failures',async()=>{
 const calls=[];let failed=false;
 const models=createNatsumHostModelView(async action=>{
  calls.push(action);
  if(action==='models')return failed?Response.json({error:{code:'fixture-unavailable',message:'Fixture unavailable'}},{status:503}):Response.json({value:{models:[{id:'fixture-model',name:'Fixture model',provider:'fixture',efforts:['high'],defaultEffort:'high',loaded:true}]}});
  assert.equal(action,'settings');return Response.json({value:{values:{'gloom.nativeModelSelection':{providerId:'fixture',modelId:'fixture-model',options:{reasoningLevel:'high'}}}}});
 });
 const view=await models.getView();assert.equal(view.providers[0].models[0].modelId,'fixture-model');
 assert.equal(view.preferredSelection.options.reasoningLevel,'high');assert.deepEqual(calls,['models','settings']);
 failed=true;await assert.rejects(models.getView(),error=>error.code==='fixture-unavailable');
});

test('original AppControl and user-options reader retain private ports and the same owned ProjectRepository',async t=>{
 const directory=await realpath(await mkdtemp(join(tmpdir(),'natsum-electron-host-')));t.after(()=>rm(directory,{recursive:true,force:true}));
 const workspace=join(directory,'workspace'),profile=join(directory,'profile');await mkdir(workspace);await mkdir(profile);
 setDataBaseDir(profile);const index=new TaskIndexRepo(undefined,'local');t.after(()=>index.close());
 const repository=await index.getProjectRepository();const project=repository.saveProject({name:'Owned fixture project',roots:[workspace]});
 const projects=createProjectService({repository:async()=>repository,workspaceDirectory:join(profile,'workspaces')});
 // These are deliberately metadata-only synthetic command peers. The test does
 // not start a native Agent or claim its execution methods are implemented.
 const registry={project:projects,tasks:{async listTaskList(){return {items:[],total:0,hasMore:false};},async getTaskMeta(){return null;}}};
 const keys=Object.keys(registry),privateQueries=[];
 const ports=createNatsumElectronHostPorts({registry,workspace,profile,agent:{async readSession(){throw Error('No fixture transcript');}},models:{async getView(){throw Error('No fixture model request');}},
  requestPrivate:async(method,args)=>{privateQueries.push(method);if(method==='plugins.readUserOptions')return {values:{fixture:'synthetic-sensitive-value'}};return callElectronPrivateProject(repository,method,args);},
  readAccount:async()=>({userId:'synthetic-owner'})});
 t.after(()=>ports.dispose());assert.equal(getNatsumElectronHostPorts(registry),ports);assert.deepEqual(Object.keys(registry),keys);
 const binding={kind:'client',clientId:'extension:fixture',connectionId:'fixture-generation',sourceServerId:'local',signal:new AbortController().signal,assertCurrent(){},inputSource:{kind:'extension',pluginId:'fixture'}};
 const context=await ports.appControl.service.bindClient(binding);
 const listed=await ports.appControl.service.control.listProjects(context,{});
 assert.equal(listed.projects[0].project.projectId,project.id);
 const options=await ports.userOptionsReader.readPluginUserOptions({pluginId:'fixture'});
 assert.deepEqual(options,{supported:true,values:{fixture:'synthetic-sensitive-value'}});assert.deepEqual(privateQueries,['plugins.readUserOptions']);
 assert.throws(()=>ports.attachMain({}),error=>error.code==='electron_main_owner_missing');
 assert.deepEqual(Object.keys(registry),keys);assert.equal(registry.userOptionsReader,undefined);
});
