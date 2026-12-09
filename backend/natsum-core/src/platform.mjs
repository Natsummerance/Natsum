// Public platform signatures retain the original local implementations.
// This module is called by the existing owned service worker, not a new server.
import {createTempTextAttachment,materializeWorkflowArtifactFile,isDockerAvailable,listDockerContainers,listWSLDistros,listSSHConfigAliasesFromLocalConfig} from './upstream-platform.mjs';
export const nativePlatformMethods=['createTempTextAttachment','materializeWorkflowArtifactFile','isDockerAvailable','listDockerContainers','listWSLDistros','listSSHConfigAliases'];
export async function dispatchNativePlatform(method,args=[]){
 if(!Array.isArray(args))throw Error('Invalid platform arguments');
 if(['createTempTextAttachment','materializeWorkflowArtifactFile'].includes(method)){
  if(args.length!==1||!args[0]||typeof args[0]!=='object'||Array.isArray(args[0]))throw Error('Invalid platform payload');
  let payload=args[0];
  if(method==='materializeWorkflowArtifactFile'&&Object.hasOwn(payload,'dataBase64')){
   const {dataBase64,...fields}=payload;
   if(typeof dataBase64!=='string'||!/^(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?$/.test(dataBase64))throw Error('Invalid artifact bytes');
   payload={...fields,bytes:Uint8Array.from(Buffer.from(dataBase64,'base64'))};
  }
  return method==='createTempTextAttachment'?createTempTextAttachment(payload):materializeWorkflowArtifactFile(payload);
 }
 if(args.length)throw Error('This platform operation takes no arguments');
 switch(method){
  case 'isDockerAvailable':return isDockerAvailable();
  case 'listDockerContainers':return listDockerContainers();
  case 'listWSLDistros':return listWSLDistros();
  case 'listSSHConfigAliases':return listSSHConfigAliasesFromLocalConfig();
  default:throw Error('Unsupported native platform operation');
 }
}
