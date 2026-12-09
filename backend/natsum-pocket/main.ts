import {mkdir,writeFile,chmod,rename} from 'node:fs/promises'
import {homedir} from 'node:os'
import {resolve,join} from 'node:path'
import {PocketGateway} from './src/host/gateway.ts'
import {DeviceRegistry} from './src/host/devices.ts'
import {SecretStore} from './src/host/secret.ts'

const home=resolve(process.env.NATSUM_POCKET_HOME||join(homedir(),'.natsum'))
const port=Number(process.env.NATSUM_POCKET_PORT||7320)
if(!Number.isInteger(port)||port<1||port>65535)throw Error('NATSUM_POCKET_PORT must be a valid port')
function origin(value:string):string {
 const url=new URL(value)
 if(url.protocol!=='http:'||!['127.0.0.1','localhost','[::1]'].includes(url.hostname)||url.username||url.password||url.pathname!=='/'||url.search||url.hash)throw Error('Natsum Pocket upstream must be a loopback HTTP origin')
 return url.origin
}
const configured=process.env.NATSUM_POCKET_UPSTREAM ? origin(process.env.NATSUM_POCKET_UPSTREAM) : undefined
let upstream=configured||'http://127.0.0.1:5197'
async function probe(){
 if(configured)return
 for(const candidate of ['http://127.0.0.1:5197','http://127.0.0.1:5279']){
  try{
   const response=await fetch(candidate+'/natsum-files/v1/workspace/info',{method:'POST',headers:{'Content-Type':'application/json',Origin:candidate},body:'{}',signal:AbortSignal.timeout(1800)})
   const body=await response.json() as {value?:{root?:unknown}}
   if(response.ok && typeof body.value?.root==='string'){upstream=candidate;return}
  }catch{/* The existing desktop server may start after the gateway. */}
 }
}
await probe()
const logger={info:console.info,warn:console.warn,error:console.error}
const secret=new SecretStore(undefined,home,logger)
const gateway=new PocketGateway({upstreamOrigin:()=>upstream,bindHost:process.env.NATSUM_POCKET_BIND||'127.0.0.1',port,portAttempts:1,
 cookieMaxAgeDays:30,pairing:{ttlSeconds:600,maxAttempts:5,windowSeconds:60,lockoutSeconds:300},
 extraOrigins:(process.env.NATSUM_POCKET_ORIGINS||'').split(',').map(value=>value.trim()).filter(Boolean),
 secret:await secret.load(),rotateSecret:()=>secret.rotate(),devices:new DeviceRegistry(home,logger),version:'0.1.0',logger})
await gateway.start()
const directory=join(home,'pocket'),status=join(directory,'status.json')
await mkdir(directory,{recursive:true,mode:0o700})
await chmod(directory,0o700)
async function snapshot(){
 const temporary=status+'.tmp-'+process.pid
 await writeFile(temporary,JSON.stringify({...gateway.info(),pid:process.pid},null,2)+'\n',{mode:0o600})
 await rename(temporary,status)
}
await snapshot()
const snapshots=setInterval(()=>void snapshot().catch(error=>logger.warn('Pocket status: '+String(error))),2000)
const probing=setInterval(()=>void probe(),15000)
let closing=false
async function close(){
 if(closing)return;closing=true;clearInterval(snapshots);clearInterval(probing)
 await gateway.close();await snapshot().catch(()=>{})
}
process.once('SIGINT',()=>void close())
process.once('SIGTERM',()=>void close())
console.info('Natsum Pocket ready; pairing information is in '+status)
