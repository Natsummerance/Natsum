// Keep SDK permission updates intact; the native kernel applies their scope.
import {choosePermission} from '../native-runtime.mjs';
export async function nativePermission(name,args,context){
 const suggestions=context.suggestions??[];
 const decision=await choosePermission({id:context.toolUseID,name,summary:context.decisionReason??name,
  preview:{input:args,blockedPath:context.blockedPath,suggestions},
  options:[{id:'allow_once',label:'允许本次'},...(suggestions.length?[{id:'allow_native_suggestions',label:'允许并采用原生权限建议'}]:[]),{id:'deny',label:'拒绝'},{id:'cancel',label:'取消当前执行'}]});
 if(decision==='allow_once'||decision==='allow_native_suggestions')return {behavior:'allow',updatedInput:args,toolUseID:context.toolUseID,
  decisionClassification:decision==='allow_native_suggestions'?'user_permanent':'user_temporary',...(decision==='allow_native_suggestions'?{updatedPermissions:suggestions}:{})};
 return {behavior:'deny',message:'用户拒绝此操作',toolUseID:context.toolUseID,decisionClassification:'user_reject',...(decision==='cancel'||decision===undefined?{interrupt:true}:{})};
}
