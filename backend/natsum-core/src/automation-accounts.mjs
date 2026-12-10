// Account ownership metadata only; native login credentials stay in process memory.
import {readFile,writeFile,rename} from 'node:fs/promises';
import {join} from 'node:path';

export const accountKey=account=>account?account.origin+'#'+account.userId:null;
export function accountContext(value){
 if(value==null)return null;
 if(typeof value!=='object'||!Number.isSafeInteger(value.userId)||value.userId<1||typeof value.origin!=='string'
  ||!/^https?:\/\/[^\s]+$/.test(value.origin)||!/^natsum_deeksuck_session=[A-Za-z0-9_-]{43}$/.test(value.cookie??''))throw Error('Invalid local account context');
 return Object.freeze({cookie:value.cookie,userId:value.userId,origin:value.origin});
}
export async function createAutomationAccounts(profile){
 const file=join(profile,'automation-accounts.json');
 let owners={};try{owners=JSON.parse(await readFile(file,'utf8'));}catch(error){if(error.code!=='ENOENT')throw error;}
 if(!owners||typeof owners!=='object'||Array.isArray(owners)||Object.values(owners).some(x=>typeof x!=='string'))throw Error('Invalid automation account ownership');
 const save=async()=>{await writeFile(file+'.tmp',JSON.stringify(owners),{mode:0o600});await rename(file+'.tmp',file);};
 const allowed=(id,account)=>!owners[id]||owners[id]===accountKey(account);
 return {
  allowed,
  check(id,account){if(!allowed(id,account))throw Error('此自动化属于另一个 DeekSuck 账号，请在原账号下管理');},
  async bind(row,account){
   if(!row||row.modelSelection?.providerId!=='DeekSuck')return;
   if(!account)throw Error('请先登录 DeekSuck 后保存本站模型自动化');
   owners[row.automationId]=accountKey(account);await save();
  },
  async remove(id){delete owners[id];await save();},
  authorize(request,account){
   if(request.modelSelection?.providerId==='DeekSuck'&&!owners[request.automationId])throw Error('请登录 DeekSuck 并重新保存此自动化的账号归属');
   if(!allowed(request.automationId,account))throw Error('请登录创建此自动化的 DeekSuck 账号');
  }
 };
}
