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
const archIndex=process.argv.indexOf('--arch');
const arch=archIndex<0?'arm64':process.argv[archIndex+1];
if(!['x64','arm64'].includes(arch))throw Error('Expected macOS arm64 or x64');
const target=lock.platforms['darwin-'+arch];
const hash=async path=>{const digest=createHash('sha256');for await(const bytes of createReadStream(path))digest.update(bytes);return digest.digest('hex');};
const command=(file,args,stdio='inherit')=>new Promise((resolve,reject)=>{
 const process=spawn(file,args,{stdio});process.once('error',reject);process.once('exit',code=>code===0?resolve():reject(Error(file+' exited '+code)));
});
const check=process.argv.includes('--check');
const coreArg=process.argv.indexOf('--core-dir');
const coreDir=coreArg<0?out:resolve(process.argv[coreArg+1]);
const webIndex=process.argv.indexOf('--web-dist');
const webArg=webIndex<0?[]:['--web-dist',resolve(process.argv[webIndex+1])];
const resourceArg=process.argv.indexOf('--portable-resources');
// Incremental local builds can reuse a verified, installed Electron shell when
// the ZIP cache was evicted. The original application is never written here.
const shellArg=process.argv.indexOf('--reuse-shell');
const shell=shellArg<0?null:resolve(process.argv[shellArg+1]);
if(shell&&resourceArg>=0)throw Error('Choose one source for portable resources');
const portable=shell?join(shell,'Contents/Resources'):resolve(resourceArg<0?join(out,'desktop/darwin-'+arch):process.argv[resourceArg+1]);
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
const expected=(await readFile(join(coreDir,'core.sha256'),'utf8')).trim().split(/\s+/)[0];
if(await hash(join(coreDir,'core.zip'))!==expected)throw Error('Canonical core checksum mismatch');
for(const path of ['bin/node','lib','LICENSE-Node','python/bin/python3.13','python/lib','kernels.tgz','kernels.sha256'])await access(join(portable,path));
// Test the Python prefix before assembly and again after copying and signing.
// A framework launcher by itself can silently resolve to Homebrew on this Mac.
const checkPython=resources=>command(join(resources,'python/bin/python3.13'),
 ['-I','-B',join(root,'packaging/portable_python.py'),'--check',join(resources,'python')],['ignore','ignore','inherit']);
await checkPython(portable);
for(const file of ['python/bin/python3.13','bin/node']){
 const detected=execFileSync('/usr/bin/lipo',['-archs',join(portable,file)],{encoding:'utf8'}).trim().split(/\s+/);
 if(!detected.includes(arch==='x64'?'x86_64':arch))throw Error('Unexpected runtime architecture for '+file);
}
for(const path of ['backend/natsum-electron/packaged-entry.mjs','frontend/gloom-app/natsum-web-dist/assets/electron/natsum.html','backend/natsum-electron/dist/main/index.js','backend/natsum-electron/dist/host/index.js'])await access(join(root,path));
// A portable web core contains the renderer too. Compare the entire Electron
// dependency closure with the archive, before creating or signing any bundle.
await command(join(portable,'python/bin/python3.13'),
 ['-I','-B',join(root,'packaging/core.py'),'--electron','--verify','--core-dir',coreDir,...webArg]);
const checkSharp=(mode,path)=>command(join(portable,'python/bin/python3.13'),
 ['-I','-B',join(root,'packaging/dsh_sharp.py'),mode,path],['ignore','ignore','inherit']);
if(arch==='arm64'&&(!shell||check))await checkSharp('--inspect',join(portable,'kernels.tgz'));
if(check){
 console.log(JSON.stringify({version:version.version,build:version.build,electron:lock.version,download:false,backendPort:5279}));process.exit(0);
}
const source=join(out,'electron-app-entry-'+arch);await mkdir(source,{recursive:true});
await cp(join(root,'backend/natsum-electron/packaged-entry.mjs'),join(source,'main.mjs'));
await writeFile(join(source,'package.json'),JSON.stringify({name:'natsum',productName:'Natsum',version:version.version,private:true,type:'module',main:'main.mjs'})+'\n');
const resources=[...['bin','lib','LICENSE-Node','python','kernels.tgz','kernels.sha256'].map(name=>join(portable,name)),
 join(coreDir,'core.zip'),join(coreDir,'core.sha256'),join(root,'packaging/desktop.py'),join(root,'backend/natsum-service/host_platform.py')];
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
 for(const name of ['core.zip','core.sha256'])await cp(join(coreDir,name),join(dest,name));
 await cp(join(root,'packaging/desktop.py'),join(dest,'desktop.py'));
 if(await hash(join(dest,'core.zip'))!==expected)throw Error('Staged core does not match the source rebuild');
 await cp(join(root,'backend/natsum-service/host_platform.py'),join(dest,'host_platform.py'));
 if(arch==='arm64')await checkSharp('--stage',dest);
}else{
const applications=await packager({dir:source,out:join(out,'Electron'),name:'Natsum',platform:'darwin',arch,
 electronVersion:lock.version,electronZipDir:join(out,'cache'),overwrite:true,asar:false,prune:false,
 appBundleId:'io.github.natsummerance.natsum',appVersion:version.version,buildVersion:version.build,
 icon:join(out,'Natsum.icns'),extraResource:resources,extendInfo:{LSMinimumSystemVersion:'13.5',NSHighResolutionCapable:true,
 NSMicrophoneUsageDescription:'仅在你主动使用语音输入时访问麦克风。',NSAppTransportSecurity:{NSAllowsLocalNetworking:true},
 CFBundleURLTypes:[{CFBundleURLName:'Natsum',CFBundleURLSchemes:['natsum'],CFBundleTypeRole:'Editor'}]}});
app=applications[0].endsWith('.app')?applications[0]:join(applications[0],'Natsum.app');
}
await access(join(app,'Contents/Info.plist'));
await cp(join(out,'Natsum.iconset/icon_512x512.png'),join(app,'Contents/Resources/icon.png'));
// The source-built native helper inherits the signed app's privacy ownership.
const control=join(app,'Contents/Resources/bin/NatsumComputerControl');
await command('/usr/bin/xcrun',['swiftc','-O','-parse-as-library','-target',
 (arch==='x64'?'x86_64':'arm64')+'-apple-macos13.5','-module-cache-path',join(out,'cache/swift'),
 join(root,'backend/natsum-tools/ComputerControl.swift'),'-o',control]);
await command('/usr/bin/lipo',['-verify_arch',arch==='x64'?'x86_64':'arm64',control]);
await command('/usr/bin/codesign',['--force','--sign','-',control]);
await command('codesign',['--force','--deep','--sign','-',app]);
await checkPython(join(app,'Contents/Resources'));
await command('codesign',['--verify','--deep','--strict',app]);
console.log(JSON.stringify({app,version:version.version,build:version.build,electron:lock.version,download:false}));
if(process.argv.includes('--dmg')){
 const disk=join(out,'electron-dmg-'+arch);await rm(disk,{recursive:true,force:true});await mkdir(disk,{recursive:true});
 // Electron frameworks and the Python interpreter use relative symlinks.
 // fs.cp resolves them against the build tree unless explicitly told otherwise.
 const staged=join(disk,'Natsum.app');
 await command('/usr/bin/ditto',[app,staged]);
 await command('/usr/bin/codesign',['--verify','--deep','--strict',staged]);
 const {symlink}=await import('node:fs/promises');
 try{await symlink('/Applications',join(disk,'Applications'));}catch(error){if(error.code!=='EEXIST')throw error;}
 await mkdir(join(out,'artifacts'),{recursive:true});
 await command('hdiutil',['create','-ov','-quiet','-volname','Natsum','-format','UDZO','-srcfolder',disk,join(out,'artifacts','Natsum-'+version.version+'-macOS-'+arch+'.dmg')]);
 await rm(disk,{recursive:true,force:true});
}
