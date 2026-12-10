// Original Host bookkeeping stays on the canonical Node worker's actual repos.
// These methods are capability-only and are never put in runtime.describe.
export const electronHostRepositoryMethods={
 automationRepository:['getRun','getModelSelectionForDispatch','fixRunModelSelection','markManualRunDispatched','ensureRunClaimed','markRunOutcome','markRunDispatch','touchManualClaim','releaseManualClaim'],
 offPeakRepository:['get','markTerminal','markRunning','requeueForContinuation'],
};
export function callElectronPrivateRepository(repositories,method,args){
 const [name,operation,...rest]=method.split('.');
 if(rest.length||!electronHostRepositoryMethods[name]?.includes(operation)||!Array.isArray(args))throw Error('Invalid original Host repository operation');
 const repository=repositories[name];
 if(typeof repository?.[operation]!=='function')throw Object.assign(Error('Canonical original Host repository is unavailable'),{code:'electron_host_repository_owner_missing'});
 return repository[operation](...args);
}
export function createElectronPrivateRepository(requestPrivate,name){
 const allowed=electronHostRepositoryMethods[name];
 if(!allowed)throw Error('Unknown original Host repository');
 let closed=false;
 return Object.fromEntries([['close',()=>{closed=true;}],...allowed.map(method=>[method,(...args)=>{
  if(closed)throw Error('Window Host repository connection closed');
  return requestPrivate(name+'.'+method,args);
 }])]);
}
