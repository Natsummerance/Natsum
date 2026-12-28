import {basename,dirname,isAbsolute,join,relative,resolve,sep,win32} from 'node:path';
import {lstat,realpath} from 'node:fs/promises';

// Python and Node may return the same NTFS junction with different prefixes.
// Accept DOS/UNC file names only, never Win32 device paths or alternate streams.
export function windowsFilePath(value){
 if(typeof value!=='string'||!value||value.includes('\0'))throw Error('Invalid Windows file path');
 let path=value.replaceAll('/','\\');
 if(path.startsWith('\\\\?\\')||path.startsWith('\\??\\')){
  path=path.slice(4);
  if(/^UNC\\/i.test(path))path='\\\\'+path.slice(4);
  else if(!/^[a-z]:\\/i.test(path))throw Error('Unsupported Windows namespace');
 }
 if(!/^(?:[a-z]:\\|\\\\[^\\?.][^\\]*\\[^\\]+)/i.test(path)||
    path.slice(2).includes(':')||path.includes('"'))throw Error('Invalid Windows file path');
 for(const part of path.split('\\')){
  if(part==='..'||/[. ]$/.test(part)&&part!=='.'||/^(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)/i.test(part))
   throw Error('Invalid Windows file component');
 }
 return win32.normalize(path);
}
export function sameLinkTarget(actual,expected,platform=process.platform){
 if(platform!=='win32')return actual===expected;
 try{return win32.relative(windowsFilePath(expected),windowsFilePath(actual))==='';}
 catch{return false;}
}

function absolute(value){
 if(typeof value!=='string'||value.includes('\0')||!isAbsolute(value))throw Error('An absolute workspace path is required');
 if(process.platform==='win32')return windowsFilePath(value);
 if(value.split('/').includes('..'))throw Error('Ambiguous workspace path');
 return resolve(value);
}
function inside(root,path){
 const child=relative(root,path);
 return child!=='..'&&!child.startsWith('..'+sep)&&!isAbsolute(child);
}

// Include missing leaves for newly created files and missing registered roots
// for history navigation. Still resolve the nearest existing ancestor so a
// symlink inside the workspace cannot turn a future write into an outside one.
async function canonical(path){
 let current=path;
 const suffix=[];
 for(;;){
  try{return join(await realpath(current),...suffix.reverse());}
  catch(error){
   if(error.code!=='ENOENT')throw error;
   const info=await lstat(current).catch(e=>{if(e.code!=='ENOENT')throw e;});
   if(info?.isSymbolicLink())throw Error('Symbolic link target is unavailable');
   const parent=dirname(current);
   if(parent===current)throw error;
   suffix.push(basename(current));current=parent;
  }
 }
}
export async function resolveOwnedPath(value,roots){
 const path=absolute(value);
 const unique=[...new Set(roots)].flatMap(root=>{try{return [absolute(root)];}catch{return [];}});
 const outside=()=>Error('Path is outside the active workspace and Natsum profile');
 if(process.platform==='win32'&&path.startsWith('\\\\')&&!unique.some(root=>inside(root,path)))throw outside();
 const actual=await canonical(path);
 for(const root of unique){
  // An unrelated stale registration must not block the current workspace.
  const resolved=await canonical(root).catch(()=>undefined);
  if(resolved&&inside(resolved,actual))return actual;
 }
 throw outside();
}
