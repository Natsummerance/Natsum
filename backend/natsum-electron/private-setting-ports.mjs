// Main/Host uses the existing original settings owner, including its CAS queue.
// clearFields is a transport sideband: JSON would otherwise drop undefined and
// silently change the original update({field: undefined}) contract.
export function callElectronPrivateSetting(hostPorts,schema,method,args){
 if(!Array.isArray(args))throw Error('Invalid private settings arguments');
 const settings=hostPorts?.settingService;
 if(typeof settings?.get!=='function'||typeof settings?.update!=='function')throw Error('Original settings owner unavailable');
 if(method==='setting.get'){
  if(args.length)throw Error('Invalid private settings get arguments');
  return settings.get();
 }
 if(method!=='setting.update'||args.length<1||args.length>3)throw Error('Unsupported private settings operation');
 const [patch,expected,clearFields=[]]=args;
 if(!patch||typeof patch!=='object'||Array.isArray(patch))throw Error('Invalid private settings patch');
 const validated=schema.validateClearFields(clearFields);
 if(validated.some(key=>Object.hasOwn(patch,key)))throw Error('Settings set and clear fields overlap');
 return settings.update({...patch,...Object.fromEntries(validated.map(key=>[key,undefined]))},expected??undefined);
}

export function createElectronPrivateSettingProxy(requestPrivate){
 return {get:()=>requestPrivate('setting.get',[]),update(patch,expected){
  if(!patch||typeof patch!=='object'||Array.isArray(patch))throw Error('Invalid original settings patch');
  const clearFields=Object.keys(patch).filter(key=>patch[key]===undefined);
  return requestPrivate('setting.update',[Object.fromEntries(Object.entries(patch).filter(([,value])=>value!==undefined)),expected??null,clearFields]);
 }};
}
