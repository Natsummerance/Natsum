import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdtemp,rm,writeFile,realpath,access} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import {createNatsumWorktreeServices,createWorktreeRemovalGate,createWorktreeSessionGateBridge,createNatsumProjectDataPort} from '../src/worktrees.mjs';
import {createGitWorktreeRepo,createGitCommandProvider,setDataBaseDir,getWorkspaceCheckpointDirectory} from '../src/upstream-worktree.mjs';
import {TaskIndexRepo,createProjectService,setDataBaseDir as setServiceDataBaseDir} from '../src/upstream-services.mjs';
const run=promisify(execFile);
const pause=ms=>new Promise(resolve=>setTimeout(resolve,ms));
async function until(predicate){for(let i=0;i<80;i++){if(await predicate())return;await pause(25);}assert.ok(await predicate(),'background original owner did not settle');}

test('original Worktree/Inventory factories use real git and the same removal gate/terminal owner',async t=>{
 const temp=await realpath(await mkdtemp(join(tmpdir(),'natsum-worktrees-')));t.after(()=>rm(temp,{recursive:true,force:true}));
 const workspace=join(temp,'repo'),profile=join(temp,'profile');await run('mkdir',['-p',workspace,profile]);
 await run('git',['init','-q',workspace]);await run('git',['-C',workspace,'config','user.name','Natsum fixture']);await run('git',['-C',workspace,'config','user.email','fixture@invalid.local']);
 await writeFile(join(workspace,'fixture.txt'),'synthetic content\n');await run('git',['-C',workspace,'add','fixture.txt']);await run('git',['-C',workspace,'commit','-qm','fixture']);
 setDataBaseDir(profile);setServiceDataBaseDir(profile);process.env.GLOOM_DATA_BASE_DIR=profile;
 const index=new TaskIndexRepo(undefined,'local');t.after(()=>index.close());const repository=await index.getProjectRepository();
 const project=repository.saveProject({roots:[workspace]});const gate=createWorktreeRemovalGate();let terminalBusy=false,releases=0;
 const calls=[];const services=createNatsumWorktreeServices({profile,workspace,repository:async()=>repository,removalGate:gate,
  terminalService:{listTerminalIdsUnderPath:async()=>terminalBusy?['fixture-pty']:[]},
  call:async(name,body)=>{calls.push({name,body});if(name==='nativeStorage'){releases++;return Response.json({value:{released:[],busy:[]}});}return Response.json({value:true});}});
 assert.equal(Object.keys(services.managedWorktree).length,11);assert.equal(Object.keys(services.managedWorktreeInventory).length,5);
 assert.ok(await services.managedWorktree.listStartRefs({projectId:project.id}));
 assert.equal(await services.managedWorktree.supportsWorktreeCwd({workspacePath:workspace}),true);
 const git=createGitWorktreeRepo({commandProvider:createGitCommandProvider(),dataBaseDir:()=>profile});const created=await git.create({sourcePath:workspace});assert.equal(created.ok,true);
 const path=created.worktree.path;assert.equal(await services.managedWorktree.isWorktreeAvailable({worktreeRoot:path}),true);
 const rows=await services.managedWorktreeInventory.listWorktrees();assert.equal(rows.length,1);assert.equal(rows[0].path,path);
 const measured=await services.managedWorktreeInventory.measureWorktree({path});assert.ok(measured.bytes>=18);
 terminalBusy=true;const refused=await services.managedWorktreeInventory.removeWorktree({path});assert.equal(refused.ok,false);assert.equal(refused.error.detail,'terminal');assert.equal(releases,0);
 terminalBusy=false;assert.equal((await services.managedWorktreeInventory.removeWorktree({path})).ok,true);
 await until(async()=>{try{await access(path);return false;}catch{return true;}});assert.equal(gate.isRemoving(path),false);assert.equal(releases,1);
 await services.managedWorktreeInventory.pruneWorktrees({sourceRoot:workspace});assert.deepEqual(await services.managedWorktree.listCreations(),[]);
});

test('cross-process gate bridge preserves register/check/settle and released-session rejection',async()=>{
 const gate=createWorktreeRemovalGate();const bridge=createWorktreeSessionGateBridge({removalGate:gate,repository:async()=>({readTaskCwd:()=>'/fixture/worktree'})});
 const token=await bridge.begin({sessionId:'fixture',workspacePath:'/fixture'});assert.equal(gate.acquire('/fixture/worktree'),true);
 let settled=false;const waiting=gate.settle().then(()=>{settled=true;});await Promise.resolve();assert.equal(settled,false);
 await assert.rejects(bridge.begin({sessionId:'another',workspacePath:'/fixture'}),/worktree.removing/);
 bridge.end(token);await waiting;assert.equal(settled,true);gate.relax('/fixture/worktree',['released']);
 await assert.rejects(bridge.begin({sessionId:'released',workspacePath:'/fixture',cwd:'/unrelated'}),/worktree.removing/);
 gate.release('/fixture/worktree');bridge.dispose();
});

test('original ProjectData commands reject live projects and keep shared roots while purging only confirmed soft-deleted rows',async t=>{
 const temp=await realpath(await mkdtemp(join(tmpdir(),'natsum-project-data-')));t.after(()=>rm(temp,{recursive:true,force:true}));
 setDataBaseDir(temp);setServiceDataBaseDir(temp);process.env.GLOOM_DATA_BASE_DIR=temp;
 const index=new TaskIndexRepo(undefined,'local');t.after(()=>index.close());const repository=await index.getProjectRepository();
 const project=repository.saveProject({roots:[temp]});const calls=[];
 const port=createNatsumProjectDataPort({profile:temp,workspace:temp,call:async(name,body)=>{
  calls.push({name,body});assert.equal(name,'nativeStorage');return Response.json({value:body.method==='measureSessionData'?{sessions:[],memory:body.params.directories.map(row=>({...row,bytes:0}))}:{deleted:[],kept:[],failed:[],memory:[]}});
 }});
 const service=createProjectService({repository:async()=>repository,workspaceDirectory:join(temp,'owned-workspaces'),data:{repository:()=>index.getProjectDataRepository(),port}});
 await assert.rejects(service.deleteProjectData(project.id),/project.data-requires-removed/);assert.equal(calls.length,0);
 assert.equal((await service.measureProjectData([project.id])).projects[0].sessions,0);
 repository.deleteProject(project.id);const result=await service.deleteProjectData(project.id);assert.deepEqual(result,{freedBytes:0,deletedSessions:0,runningSessions:0,referencedSessions:0,failed:0});
 assert.equal(repository.readTree({includeDeleted:true}).projects.length,0);
 assert.equal(calls.filter(row=>row.body.method==='purgeSessionData').length,1);
});
