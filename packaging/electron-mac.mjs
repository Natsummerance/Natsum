// Package the original editable Main/Host with the already verified Electron
// browser runtime. @electron/packager owns helper names, plists and framework
// layout; the existing desktop.py owns Natsum's portable backend lifecycle.
import {createRequire} from 'node:module';
import {createHash} from 'node:crypto';
import {createReadStream} from 'node:fs';
import {access,cp,mkdir,mkdtemp,readFile,writeFile,rm} from 'node:fs/promises';
import {join,resolve} from 'node:path';
import {fileURLToPath} from 'node:url';
import {spawn,execFileSync} from 'node:child_process';

const root=fileURLToPath(new URL('../',import.meta.url)),out=join(root,'.release');
const require=createRequire(new URL('../frontend/gloom-app/package.json',import.meta.url));
const packagerModule=require('@electron/packager'),packager=packagerModule.default??packagerModule;
const version=JSON.parse(await readFile(join(root,'backend/natsum-version.json'),'utf8'));
const lock=JSON.parse(await readFile(join(root,'docs/electron-runtime-lock.json'),'utf8'));
const target=lock.platforms['darwin-arm64'];
const hash=async path=>{const digest=createHash('sha256');for await(const bytes of createReadStream(path))digest.update(bytes);return digest.digest('hex');};
const command=(file,args,stdio='inherit')=>new Promise((resolve,reject)=>{
 const process=spawn(file,args,{stdio});process.once('error',reject);process.once('exit',code=>code===0?resolve():reject(Error(file+' exited '+code)));
});
const check=process.argv.includes('--check');
const resourceArg=process.argv.indexOf('--portable-resources');
// Incremental local builds can reuse a verified, installed Electron shell when
// the ZIP cache was evicted. The original application is never written here.
const shellArg=process.argv.indexOf('--reuse-shell');
const shell=shellArg<0?null:resolve(process.argv[shellArg+1]);
if(shell&&resourceArg>=0)throw Error('Choose one source for portable resources');
const portable=shell?join(shell,'Contents/Resources'):resolve(resourceArg<0?join(out,'Mac/Natsum.app/Contents/Resources'):process.argv[resourceArg+1]);
if(shell){
 if(process.argv.includes('--dmg'))throw Error('Use the pinned upstream archive for distribution');
 const plist=(name,key)=>execFileSync('/usr/bin/plutil',['-extract',key,'raw','-o','-',join(shell,'Contents',name)],{encoding:'utf8'}).trim();
 if(plist('Info.plist','CFBundleIdentifier')!=='io.github.natsummerance.natsum'||
    plist('Info.plist','CFBundleExecutable')!=='Natsum'||
    plist('Frameworks/Electron Framework.framework/Resources/Info.plist','CFBundleVersion')!==lock.version)
   throw Error('Local Natsum shell does not match the locked Electron runtime');
 await command('/usr/bin/codesign',['--verify','--deep','--strict',shell]);
}else if(await hash(join(out,'cache',target.file))!==target.sha256)throw Error('Locked Electron browser archive checksum mismatch');
const kernels=(await readFile(join(portable,'kernels.sha256'),'utf8')).trim().split(/\s+/)[0];
if(await hash(join(portable,'kernels.tgz'))!==kernels)throw Error('Portable kernel archive checksum mismatch');
const expected=(await readFile(join(out,'core.sha256'),'utf8')).trim().split(/\s+/)[0];
if(await hash(join(out,'core.zip'))!==expected)throw Error('Canonical core checksum mismatch');
for(const path of ['bin/node','lib','LICENSE-Node','python/bin/python3.13','python/lib','kernels.tgz','kernels.sha256'])await access(join(portable,path));
// Test the Python prefix before assembly and again after copying and signing.
// A framework launcher by itself can silently resolve to Homebrew on this Mac.
const checkPython=resources=>command(join(resources,'python/bin/python3.13'),
 ['-I','-B',join(root,'packaging/portable_python.py'),'--check',join(resources,'python')],['ignore','ignore','inherit']);
await checkPython(portable);
for(const path of ['backend/natsum-electron/packaged-entry.mjs','frontend/gloom-app/natsum-web-dist/assets/electron/natsum.html','backend/natsum-electron/dist/main/index.js','backend/natsum-electron/dist/host/index.js'])await access(join(root,path));
await command(join(portable,'python/bin/python3.13'),['-I','-B','-c',
 "import json,pathlib,sys,zipfile; r=pathlib.Path(sys.argv[1]); p=json.loads((r/'docs/electron-product-entry.json').read_text()); names=p['requiredFiles']+['backend/natsum-version.json','backend/natsum-service/service.py','backend/natsum-service/native_services.py','backend/natsum-electron/dist/main/index.js','backend/natsum-electron/dist/host/index.js','frontend/gloom-app/natsum-web-dist/assets/electron/natsum.html']; z=zipfile.ZipFile(r/'.release/core.zip'); changed=[name for name in names if name not in z.namelist() or z.read(name)!=(r/name).read_bytes()]; assert not changed,'Rebuild the complete canonical core before packaging: '+','.join(changed)",root]);
const checkSharp=(mode,path)=>command(join(portable,'python/bin/python3.13'),
 ['-I','-B',join(root,'packaging/dsh_sharp.py'),mode,path],['ignore','ignore','inherit']);
if(!shell||check)await checkSharp('--inspect',join(portable,'kernels.tgz'));
if(check){
 console.log(JSON.stringify({version:version.version,build:version.build,electron:lock.version,download:false,backendPort:5279}));process.exit(0);
}
const source=join(out,'electron-app-entry');await mkdir(source,{recursive:true});
await cp(join(root,'backend/natsum-electron/packaged-entry.mjs'),join(source,'main.mjs'));
await writeFile(join(source,'package.json'),JSON.stringify({name:'natsum',productName:'Natsum',version:version.version,private:true,type:'module',main:'main.mjs'})+'\n');
const resources=[...['bin','lib','LICENSE-Node','python','kernels.tgz','kernels.sha256'].map(name=>join(portable,name)),
 join(out,'core.zip'),join(out,'core.sha256'),join(root,'packaging/desktop.py')];
let app;
if(shell){
 const directory=await mkdtemp(join(out,'local-mac-'));
 app=join(directory,'Natsum.app');
 await command('/usr/bin/ditto',[shell,app]);
 const contents=join(app,'Contents'),dest=join(contents,'Resources');
 for(const [key,value] of [['CFBundleShortVersionString',version.version],['CFBundleVersion',version.build]]){
  await command('/usr/bin/plutil',['-replace',key,'-string',value,join(contents,'Info.plist')]);
 }
 for(const name of ['main.mjs','package.json'])await cp(join(source,name),join(dest,'app',name));
 for(const name of ['core.zip','core.sha256'])await cp(join(out,name),join(dest,name));
 await cp(join(root,'packaging/desktop.py'),join(dest,'desktop.py'));
 if(await hash(join(dest,'core.zip'))!==expected)throw Error('Staged core does not match the source rebuild');
 await checkSharp('--stage',dest);
}else{
const applications=await packager({dir:source,out:join(out,'Electron'),name:'Natsum',platform:'darwin',arch:'arm64',
 electronVersion:lock.version,electronZipDir:join(out,'cache'),overwrite:true,asar:false,prune:false,
 appBundleId:'io.github.natsummerance.natsum',appVersion:version.version,buildVersion:version.build,
 icon:join(out,'Natsum.icns'),extraResource:resources,extendInfo:{LSMinimumSystemVersion:'13.0',NSHighResolutionCapable:true,
 NSMicrophoneUsageDescription:'仅在你主动使用语音输入时访问麦克风。',NSAppTransportSecurity:{NSAllowsLocalNetworking:true},
 CFBundleURLTypes:[{CFBundleURLName:'Natsum',CFBundleURLSchemes:['natsum'],CFBundleTypeRole:'Editor'}]}});
app=applications[0].endsWith('.app')?applications[0]:join(applications[0],'Natsum.app');
}
await access(join(app,'Contents/Info.plist'));
await command('codesign',['--force','--deep','--sign','-',app]);
await checkPython(join(app,'Contents/Resources'));
await command('codesign',['--verify','--deep','--strict',app]);
console.log(JSON.stringify({app,version:version.version,build:version.build,electron:lock.version,download:false}));
if(process.argv.includes('--dmg')){
 const disk=join(out,'electron-dmg');await rm(disk,{recursive:true,force:true});await mkdir(disk,{recursive:true});
 // Electron frameworks and the Python interpreter use relative symlinks.
 // fs.cp resolves them against the build tree unless explicitly told otherwise.
 const staged=join(disk,'Natsum.app');
 await command('/usr/bin/ditto',[app,staged]);
 await command('/usr/bin/codesign',['--verify','--deep','--strict',staged]);
 const {symlink}=await import('node:fs/promises');
 try{await symlink('/Applications',join(disk,'Applications'));}catch(error){if(error.code!=='EEXIST')throw error;}
 await mkdir(join(out,'artifacts'),{recursive:true});
 await command('hdiutil',['create','-ov','-quiet','-volname','Natsum','-format','UDZO','-srcfolder',disk,join(out,'artifacts','Natsum-'+version.version+'-macOS-arm64.dmg')]);
 await rm(disk,{recursive:true,force:true});
}
