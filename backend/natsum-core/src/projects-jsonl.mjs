// Read project grants through the original repository without entering the
// scheduler/feature RPC worker which may itself be waiting on a scoped request.
import {createInterface} from 'node:readline';
import {TaskIndexRepo,setDataBaseDir} from './upstream-services.mjs';
setDataBaseDir(process.argv[2]);
const index=new TaskIndexRepo(undefined,'local');
for await(const line of createInterface({input:process.stdin})){
 let request;
 try{
  request=JSON.parse(line);
  if(request.op!=='projects')throw Error('Unsupported project registry operation');
  const repository=await index.getProjectRepository();
  const {projects}=repository.readTree({includeDeleted:false,includeTasks:false});
  process.stdout.write(JSON.stringify({id:request.id,ok:true,value:projects})+'\n');
 }catch(error){
  process.stdout.write(JSON.stringify({id:request?.id,ok:false,error:{code:'project_registry_failed',message:error.message}})+'\n');
 }
}
