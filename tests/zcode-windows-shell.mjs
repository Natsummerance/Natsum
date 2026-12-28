import assert from 'node:assert/strict';
import {execFileSync,spawn} from 'node:child_process';
import {once} from 'node:events';
import {mkdirSync,mkdtempSync,realpathSync,rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {createInterface} from 'node:readline';
import {fileURLToPath} from 'node:url';
import {randomUUID} from 'node:crypto';
import {test} from 'node:test';
import {zcodeWindowsPreferences,zcodeWindowsShell} from '../backend/natsum-zcode/windows-shell.mjs';
import {piWindowsShell} from '../backend/natsum-pi/windows-shell.mjs';

const shell=()=>({command:'C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe',
  args:['-NoLogo','-NoProfile','-NonInteractive','-Command']});
const script='Set-Content -LiteralPath "文件 1.txt" -Value \'中文 🚀\'\r\nGet-Location';
const envPairs=['Path=C:\\Windows','NATSUM_OPENAI_API_KEY=fixture','Shell=untrusted','BASH_ENV=fixture'];
const temp="C:\\私有目录\\Actor's temp";
const leaf='zcode-'+randomUUID()+'-cwd';
const cmd='C:\\Windows\\System32\\cmd.exe';
const carrier=(dir,source=script)=>({
  file:cmd,windowsVerbatimArguments:true,stdio:['ignore',7,7],envPairs,
  args:[cmd,'/d','/s','/c','"'+source+'\r\nset "__zcode_status=%ERRORLEVEL%"\r\nif "%__zcode_status%"=="0" cd > "'+dir+'\\'+leaf+'"\r\nexit /b %__zcode_status%"'],
});

test('restricted ZCode uses the built-in Windows carrier and preserves all other preferences',()=>{
  const original={integratedTerminalShell:{mode:'auto'},memoryEnabled:false,toolSearchMode:'auto',additionalDirectories:['D:\\Docs']};
  const result=zcodeWindowsPreferences(original,'C:\\Windows');
  assert.deepEqual(result,{...original,integratedTerminalShell:{mode:'shell',dialect:'cmd',id:'natsum:windows',label:'Windows PowerShell',path:cmd}});
  assert.equal(original.integratedTerminalShell.mode,'auto');
  assert.throws(()=>zcodeWindowsPreferences(original,'relative'),/system directory/);
});

test('ZCode retains approved Unicode commands, redirected output and a private cwd capture',()=>{
  const original=carrier(temp);
  const mapped=zcodeWindowsShell(original,shell,temp);
  assert.deepEqual(mapped.args.slice(0,-1),[shell().command,...shell().args]);
  assert.deepEqual(mapped.envPairs.filter(item=>!item.startsWith('NATSUM_PART')),[envPairs[0],'SHELL='+shell().command]);
  assert.equal(mapped.windowsVerbatimArguments,false);
  assert.equal(mapped.stdio,original.stdio);
  assert.equal(mapped.shell,false);
  assert(mapped.args.at(-1).includes('NATSUM_PARTS'));
  const supplied=mapped.envPairs.find(line=>line.startsWith('NATSUM_PART_0=')).slice('NATSUM_PART_0='.length);
  assert(supplied.startsWith(script+'\n'));
  assert(supplied.includes(temp.replaceAll("'","''")+'\\'+leaf));
  assert.throws(()=>zcodeWindowsShell(carrier('C:\\outside'),shell,temp),/checkpoint/);
  const shim={...original,args:[cmd,'/d','/s','/c','"task.cmd"']};
  assert.equal(zcodeWindowsShell(shim,shell,temp),shim);
});

test('Pi accepts only its own Bash command carrier, without forwarding the adapter secrets',()=>{
  const input={file:'D:\\git\\usr\\bin\\bash.exe',args:['bash','-c','eval "$PI_BASH_COMMAND"'],
    envPairs:[...envPairs,'PI_BASH_COMMAND='+script]};
  const mapped=piWindowsShell(input,shell);
  assert.deepEqual(mapped.args,[shell().command,...shell().args,script]);
  assert.deepEqual(mapped.envPairs,[envPairs[0],'SHELL='+shell().command]);
  assert.throws(()=>piWindowsShell({...input,envPairs},shell),/did not provide/);
  const tool={...input,args:['bash','-c','echo unrelated']};
  assert.equal(piWindowsShell(tool,shell),tool);
});

const large="if ($env:NATSUM_PARTS -or $env:NATSUM_PART_0) { exit 9 }\r\n"+
  "$note = '"+'界🚀='.repeat(12500)+"'\r\n[Console]::Write([Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($note)))";
const piInput={file:'D:\\git\\usr\\bin\\bash.exe',args:['bash','-c','eval "$PI_BASH_COMMAND"'],
  envPairs:[...envPairs,'NATSUM_PART_0=old','PI_BASH_COMMAND='+large]};

test('long commands use the original PowerShell carrier and preserve every approved code point',()=>{
  const full=zcodeWindowsShell(carrier(temp),shell,temp).envPairs.find(line=>line.startsWith('NATSUM_PART_0=')).slice('NATSUM_PART_0='.length);
  const expected=[large,large+full.slice(script.length)];
  const zcode=carrier(temp,large);
  zcode.envPairs=[...envPairs,'NATSUM_PART_0=old'];
  for(const [i,output] of [piWindowsShell(piInput,shell),zcodeWindowsShell(zcode,shell,temp)].entries()){
    assert(output.args.join(' ').length<1024);
    assert(output.args.at(-1).includes('NATSUM_PARTS'));
    const entries=output.envPairs.filter(line=>line.startsWith('NATSUM_PART'));
    const fields=Object.fromEntries(entries.map(line=>[line.slice(0,line.indexOf('=')),line.slice(line.indexOf('=')+1)]));
    assert.equal(entries.length,Number(fields.NATSUM_PARTS)+1);
    const parts=Array.from({length:Number(fields.NATSUM_PARTS)},(_,index)=>fields['NATSUM_PART_'+index]);
    assert(parts.every(part=>part.isWellFormed()&&part.length<32767));
    assert.equal(parts.join(''),expected[i]);
  }
});

test('Windows PowerShell evaluates the complete transport and clears the script environment',
  {skip:process.platform!=='win32'},()=>{
    const pairs=['SystemRoot='+process.env.SystemRoot,'PATH='+process.env.PATH];
    const zcode={...carrier(temp,large),envPairs:pairs,shell:cmd,args:[cmd,'/d','/s','/c','"'+large+'"']};
    for(const output of [zcodeWindowsShell(zcode),piWindowsShell({...piInput,envPairs:[...pairs,'PI_BASH_COMMAND='+large]})]){
      const env=Object.fromEntries(output.envPairs.map(line=>[line.slice(0,line.indexOf('=')),line.slice(line.indexOf('=')+1)]));
      const result=execFileSync(output.file,output.args.slice(1),{env,encoding:'utf8',timeout:20000,windowsHide:true});
      assert.equal(Buffer.from(result,'base64').toString('utf8'),'界🚀='.repeat(12500));
    }
  });

// Run the native PowerShell baseline and both ZCode output transports
// under one restricted token. Publish only the result and wall time.
async function verifyWindowsCommands(){
  const fs=require('node:fs'),path=require('node:path'),{spawn}=require('node:child_process');
  const psHome=path.join(process.env.SystemRoot,'System32','WindowsPowerShell','v1.0');
  const run=async kind=>{
    const checkpoint=path.join(process.env.TEMP,'zcode-'+require('node:crypto').randomUUID()+'-cwd');
    const script=['echo local > '+kind+'.txt','set "__zcode_status=%ERRORLEVEL%"',
      'if "%__zcode_status%"=="0" cd > "'+checkpoint+'"','exit /b %__zcode_status%'].join('\r\n');
    const fd=fs.openSync(kind+'.out','w+');
    const start=Date.now();
    const child=kind==='plain'?
      spawn(path.join(psHome,'powershell.exe'),
        ['-NoLogo','-NoProfile','-NonInteractive','-Command','echo local > plain.txt'],
        {windowsHide:true,stdio:['ignore','pipe','pipe']}):
      spawn(script,[],{shell:process.env.COMSPEC,windowsHide:true,
        stdio:kind==='file'?['ignore',fd,fd]:['ignore','pipe','pipe']});
    fs.closeSync(fd);
    child.stdout?.resume();child.stderr?.resume();
    const timeout=setTimeout(()=>child.kill(),40000);
    const state=await new Promise(done=>{
      child.once('error',()=>done('failed'));
      child.once('close',code=>done(child.killed?'slow':code===0?'success':'failure'));
    });
    clearTimeout(timeout);
    const wrote=fs.existsSync(kind+'.txt')&&fs.readFileSync(kind+'.txt','utf16le').trim()==='local';
    const captured=fs.existsSync(checkpoint)&&fs.readFileSync(checkpoint,'utf8')===process.cwd();
    process.stdout.write(kind+'.'+state+(wrote?'.wrote':'')+(captured?'.checkpoint':'')+'.'+(Date.now()-start)+'ms\n');
  };
  // Disposable fixture only. All variants use the same restricted token,
  // an empty home, and pre-existing system binaries. Never log paths,
  // environment values, exception text, or any arbitrary child output.
  const timing=async kind=>{
    const env=Object.fromEntries(Object.entries(process.env).map(([key,value])=>[key.toUpperCase(),value]));
    if(kind==='profile'||kind==='local'){
      const dir=path.join(env.HOME,kind);
      env.HOME=env.USERPROFILE=dir;
      env.APPDATA=path.join(dir,'AppData','Roaming');
      env.LOCALAPPDATA=path.join(dir,'AppData','Local');
      for(const folder of [env.APPDATA,env.LOCALAPPDATA,path.join(dir,'Documents','WindowsPowerShell','Modules')])
        fs.mkdirSync(folder,{recursive:true});
    }
    if(kind==='cache'||kind==='local')env.PSMODULEANALYSISCACHEPATH=path.join(env.TEMP,kind+'.cache');
    if(kind==='system'||kind==='local')env.PSMODULEPATH=path.join(psHome,'Modules');
    if(kind==='local')env.PATH=[path.dirname(psHome),psHome,path.join(env.SystemRoot,'System32'),env.SystemRoot].join(';');
    const command=[
      "[Console]::WriteLine('A')",
      "[IO.File]::WriteAllText('"+kind+".raw','local')",
      "[Console]::WriteLine('B')",
      "$null=Write-Output 'local'",
      "[Console]::WriteLine('C')",
      "echo local > "+kind+".txt",
      "[Console]::WriteLine('D')",
      "Set-Content -LiteralPath '"+kind+".utf8' -Encoding UTF8 -Value 'local'",
      "[Console]::WriteLine('E')",
      "$null=Get-Location",
      "[Console]::WriteLine('F')"
    ].join(';');
    const start=Date.now(),marks=[];
    const child=spawn(path.join(psHome,'powershell.exe'),
      ['-NoLogo','-NoProfile','-NonInteractive','-Command',command],
      {env,windowsHide:true,stdio:['ignore','pipe','pipe']});
    child.stdout.setEncoding('utf8').on('data',chunk=>{
      for(const id of chunk)if('ABCDEF'.includes(id)&&marks.length<6)marks.push(id+String(Date.now()-start));
    });
    child.stderr.resume();
    const timeout=setTimeout(()=>child.kill(),40000);
    const code=await new Promise(done=>{
      child.once('error',()=>done(-1));child.once('close',done);
    });
    clearTimeout(timeout);
    const ok=code===0&&['.raw','.txt','.utf8'].every(ext=>fs.existsSync(kind+ext));
    process.stdout.write('stage.'+kind+'.'+(ok?'ok':'failed')+'.'+marks.join('.')+'.'+(Date.now()-start)+'ms\n');
  };
  const availability=['PSModulePath','ProgramFiles','APPDATA','LOCALAPPDATA','PSModuleAnalysisCachePath','HOME','USERPROFILE']
    .map(key=>!process.env[key]?'0':process.env[key].split(';').filter(Boolean).every(p=>/^[a-z]:\\/i.test(p)&&fs.existsSync(p))?'2':'1').join('');
  process.stdout.write('present.'+availability+'\n');
  await Promise.all([...['plain','pipe','file'].map(run),...['original','cache','profile','system','local'].map(timing)]);
}

test('restricted PowerShell and both ZCode output transports execute the approved command and preserve cwd',
  {skip:process.platform!=='win32'||process.env.NATSUM_TEST_KERNELS!=='zcode'||process.env.NATSUM_REQUIRE_SANDBOX!=='1'},async()=>{
    const root=realpathSync.native(mkdtempSync(join(tmpdir(),'natsum-zcode-fixture-')));
    const home=join(root,'profile'),work=join(root,'workspace'),temp=join(root,'temp');
    for(const dir of [home,work,temp])mkdirSync(dir);
    const helper=fileURLToPath(new URL('../backend/natsum-dsh/sandbox-runner.mjs',import.meta.url));
    const pipes=new URL('../backend/natsum-dsh/sandbox-pipes.mjs',import.meta.url).href;
    const env={...process.env,HOME:home,USERPROFILE:home,APPDATA:join(home,'AppData','Roaming'),
      LOCALAPPDATA:join(home,'AppData','Local'),TEMP:temp,TMP:temp,TMPDIR:temp};
    const owner=spawn(process.execPath,[helper,'owner'],{cwd:work,env,stdio:['pipe','pipe','ignore']});
    const replies=createInterface({input:owner.stdout})[Symbol.asyncIterator]();
    const lease=JSON.stringify({id:temp,roots:[home,work,temp]});
    try{
      owner.stdin.write(lease+'\n');
      assert.equal((await replies.next()).value,'ok');
      let markers;
      try{
        markers=execFileSync(process.execPath,[helper,'run',lease,process.execPath,
          '--import',pipes,'--input-type=commonjs','-e','('+verifyWindowsCommands.toString()+')().catch(()=>{process.exitCode=1})'],
          {cwd:work,env:{...env,NATSUM_SANDBOX_SHELL_OWNER:'zcode'},encoding:'utf8',timeout:50000,stdio:['ignore','pipe','ignore']});
      }catch{throw Error('ZCode ACL command failed');}
      const steps=markers.trim().split(/\r?\n/).filter(x=>/^(plain|pipe|file)\.(success|failed|failure|slow)(\.wrote)?(\.checkpoint)?\.\d+ms$/.test(x)).sort();
      for(const line of markers.trim().split(/\r?\n/)){
        if(/^(?:present\.[012]{7}|stage\.(?:original|cache|profile|system|local)\.(?:ok|failed)\.(?:[A-F]\d{1,6}\.){0,6}\d{1,6}ms)$/.test(line))
          console.log('ZCode timing',line);
      }
      console.log('ZCode ACL',steps.join(','));
      assert.deepEqual(steps.map(step=>step.replace(/\.\d+ms$/,'')),['file.success.wrote.checkpoint','pipe.success.wrote.checkpoint','plain.success.wrote']);
    }finally{
      if(owner.exitCode===null&&owner.signalCode===null){
        const closed=once(owner,'close');
        owner.stdin.end(JSON.stringify({close:temp})+'\n');
        await closed;
      }
      rmSync(root,{recursive:true,force:true,maxRetries:3});
    }
  });
