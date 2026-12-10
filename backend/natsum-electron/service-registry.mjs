// Original descriptor collection + original ProxyChannel transport. This is
// transport composition, not an assertion that every backend owner is present.
import {readFileSync} from 'node:fs';
import {ServiceCollection,serviceDescriptors} from './dist/upstream-host.mjs';
import {createNatsumServiceBridge} from '../natsum-core/src/upstream-window-controller.mjs';
const catalog=JSON.parse(readFileSync(new URL('./dist/service-catalog.json',import.meta.url),'utf8'));
const collections=new WeakMap();
export const getNatsumElectronRegistryPorts=collection=>collections.get(collection);

export function createNatsumElectronServiceRegistry({request,workspace,executor,overrides={},onError,afterCall,description={}}){
 if(typeof request!=='function'||typeof workspace!=='string')throw Error('Verified Natsum owner transport and workspace required');
 const bridge=createNatsumServiceBridge({request,workspacePath:()=>workspace,executor,onError,afterCall});
 const services={},collection=new ServiceCollection(),readiness={};
 for(const entry of catalog){
  if(entry.service===null)continue;
  const descriptor=serviceDescriptors[entry.descriptor];
  if(!descriptor?.channelName)throw Error('Original descriptor was not exported: '+entry.descriptor);
  const service=overrides[entry.service]??bridge.service(entry.service);
  services[entry.service]=service;collection.register(descriptor,service);
  readiness[entry.service]={advertisedMembers:description[entry.service]??[],originalMembers:entry.members,
   businessReadinessIndependent:true};
 }
 const changes=overrides.windowProjectChanges??bridge.service('windowProjectChanges');
 collection.register(serviceDescriptors.IWindowProjectChangesService,changes);
 const ports={services,bridge,readiness,
  directory:{projectService:services.project,remoteProjectService:services.remoteProject,changesService:changes},
  dispose(){bridge.dispose();collections.delete(collection);},
 };
 collections.set(collection,ports);return collection;
}
