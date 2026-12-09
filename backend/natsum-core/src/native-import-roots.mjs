// Locate only Natsum-owned Claude ledgers. The original importer still parses,
// validates, copies and imports them; user HOME is never added by this adapter.
import {readdirSync,lstatSync} from 'node:fs';
import {join,dirname} from 'node:path';
const directories=path=>{
 try{return readdirSync(path,{withFileTypes:true}).filter(item=>item.isDirectory()&&!item.isSymbolicLink()).map(item=>join(path,item.name));}
 catch{return [];}
};
export function natsumClaudeProjectRoots(featureProfile){
 if(!featureProfile)return [];
 const root=join(dirname(featureProfile),'native-sessions'),result=[];
 try{if(lstatSync(root).isSymbolicLink())return [];}catch{return [];}
 for(const workspace of directories(root))for(const owner of directories(workspace)){
  const state=join(owner,'claude','native-state');
  try{if(lstatSync(join(owner,'claude')).isSymbolicLink()||lstatSync(state).isSymbolicLink())continue;}catch{continue;}
  for(const authority of directories(state)){
   const projects=join(authority,'projects');
   try{const stat=lstatSync(projects);if(stat.isDirectory()&&!stat.isSymbolicLink())result.push(projects);}catch{}
  }
 }
 return result;
}
