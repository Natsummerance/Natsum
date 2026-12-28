import {stat,readFile} from 'node:fs/promises';
import {existsSync} from 'node:fs';
import {join} from 'node:path';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';

// Both Electron and the Python owner start independent children. Keep their
// private tool roots identical while leaving the user's system PATH unchanged.
export function bundledGitEnvironment(root,windows=process.platform==='win32'){
 const executable=join(root,windows?'cmd/git.exe':'bin/git');
 if(!existsSync(executable))return {};
 const prefix=windows?join(root,'ucrt64'):root;
 return {NATSUM_GIT:executable,GLOOM_GIT_BINARY:executable,
  GIT_EXEC_PATH:join(prefix,'libexec/git-core'),GIT_TEMPLATE_DIR:join(prefix,'share/git-core/templates')};
}

// Never forward GIT_DIR, GIT_WORK_TREE, indexed config, tokens or unrelated
// NATSUM_* state. Windows exposes environment keys with variable casing.
const toolKey=/^(PATH|PATHEXT|COMSPEC|SYSTEMROOT|SYSTEMDRIVE|WINDIR|PROCESSOR_ARCHITECTURE|NUMBER_OF_PROCESSORS|PROGRAMFILES(?:\(X86\))?|PROGRAMW6432|PROGRAMDATA|LANG|LC_[A-Z]+|TMPDIR|TEMP|TMP|SHELL|NATSUM_(GIT|NODE|PYTHON)|GLOOM_GIT_BINARY|GIT_(EXEC_PATH|TEMPLATE_DIR|SSL_CAINFO)|SSL_CERT_(FILE|DIR)|NODE_EXTRA_CA_CERTS)$/i;
export function hostToolEnvironment(env){
 return Object.fromEntries(Object.entries(env).filter(([name])=>toolKey.test(name)));
}

// Keep the upstream modal layout, attribution and data-only image CSP.
export async function natsumAboutArtwork(html,icon){
 const png=await readFile(icon).catch(()=>null);
 if(!png||png.length>2*1024*1024||png.subarray(0,8).toString('hex')!=='89504e470d0a1a0a')return html;
 return html.replace(/<svg\b(?=[^>]*\bclass="app-logo")[^>]*>[\s\S]*?<\/svg>/,
  '<img src="data:image/png;base64,'+png.toString('base64')+'" width="52" height="52" alt="">');
}

export async function natsumRevealPath(shell,target,platform=process.platform,launch=promisify(execFile)){
 try{
  if((await stat(target)).isDirectory()){
   if(platform!=='darwin')return await shell.openPath(target);
   // .app bundles are directories too. Explicitly address Finder instead of launching the bundle.
   await launch('/usr/bin/open',['-a','Finder','--',target],{timeout:10000});
   return '';
  }
  shell.showItemInFolder(target);
  return '';
 }catch(error){return error?.message||String(error);}
}
