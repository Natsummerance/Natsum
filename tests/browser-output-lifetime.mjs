// Run the original MCP host under a private temporary root. No browser or model calls.
import assert from 'node:assert/strict'
import {once} from 'node:events'
import {mkdtemp, readdir, readFile, rm, writeFile} from 'node:fs/promises'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import {setTimeout as wait} from 'node:timers/promises'
import {createBrowserService} from '../backend/natsum-tools/browser-server.mjs'

const folder=await mkdtemp(join(tmpdir(),'natsum-lifetime-'))
const prior=process.env.TMPDIR
process.env.TMPDIR=folder
const dirs=async()=> (await readdir(folder)).filter(x=>x.startsWith('natsum-browser-'))
try{
  const before=process.listenerCount('exit')
  for(const hasFile of [false,true]){
    const service=await createBrowserService()
    service.listen(0,'127.0.0.1')
    await once(service,'listening')
    const outputs=await dirs()
    assert.equal(outputs.length,1)
    const sample=join(folder,outputs[0],'proof.txt')
    if(hasFile)await writeFile(sample,'keep',{flag:'wx'})
    await new Promise(resolve=>service.close(resolve))
    for(let i=0;i<100&&process.listenerCount('exit')!==before;i++)await wait(20)
    assert.equal(process.listenerCount('exit'),before)
    if(hasFile)assert.equal(await readFile(sample,'utf8'),'keep')
    else assert.deepEqual(await dirs(),[])
  }
  console.log('Empty output removed on close. Nonempty output preserved.')
}finally{
  if(prior===undefined)delete process.env.TMPDIR
  else process.env.TMPDIR=prior
  await rm(folder,{recursive:true,force:true})
}
