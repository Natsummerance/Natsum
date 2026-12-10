// Called only by the capability-protected Host seam, never runtime.describe.
// The existing ProjectRepository retains identity, transaction and CAS ownership.
export function callElectronPrivateProject(repository,method,args){
 if(!Array.isArray(args)||args.length!==1||!args[0]||typeof args[0]!=='object'||Array.isArray(args[0]))throw Error('Invalid private Electron Host arguments');
 if(method==='project.findCreationReceipts')return repository.findCreationReceipts({creationCommand:args[0]});
 if(method==='project.reserveFork'){
  const target=args[0];
  return repository.reserveCreatedTask({task:target,projectId:target.projectId,forkedFromTaskId:target.forkedFromTaskId});
 }
 throw Object.assign(Error('Unsupported private Electron Host project operation'),{code:'electron_host_private_method_unavailable'});
}
