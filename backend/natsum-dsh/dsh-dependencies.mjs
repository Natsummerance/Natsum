// The same locked packages live in runtime/deps during source development and
// beside the carrier in a portable installation. Resolve the actual owner.
import {createRequire} from 'node:module';
import {dirname,resolve} from 'node:path';

const anchors=[new URL('./package.json',import.meta.url),
 new URL('../../runtime/deps/dsh/package.json',import.meta.url)];
export const dshRequire=(()=>{
 for(const anchor of anchors){
  const candidate=createRequire(anchor);
  try{candidate.resolve('@deepseek-ai/dsh-sdk-jsonrpc-server');return candidate;}
  catch(error){if(error.code!=='MODULE_NOT_FOUND')throw error;}
 }
 throw Error('The locked native DSH packages are missing');
})();
export const dshPackageFile=(name,path)=>resolve(dirname(dshRequire.resolve(name+'/package.json')),path);
