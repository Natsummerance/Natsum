import { closeSync, constants, openSync, lstatSync, readdirSync, rmSync, readlinkSync } from 'node:fs'
import {createHash} from 'node:crypto'
import {resolve,join,relative,isAbsolute} from 'node:path'
import { createInterface } from 'node:readline'
import { once } from 'node:events'
import { ConversationHistory } from './history.mjs'
import {sameLinkTarget} from './native-paths.mjs'

const dbPath = process.argv[2]
function removeOwnedProfile(request){
  if(typeof request.dataRoot!=='string'||!isAbsolute(request.dataRoot)||typeof request.workspace!=='string'||!isAbsolute(request.workspace)||!/^[A-Za-z0-9_-]{1,256}$/.test(request.sessionId))throw Error('Invalid owned session profile')
  const base=resolve(request.dataRoot,'native-sessions')
  const path=join(base,createHash('sha256').update(request.workspace).digest('hex').slice(0,24),request.sessionId)
  const links=new Map((request.ownedLinks??[]).map(row=>[row.path,row]));
  let current=base
  for(const part of ['',...relative(base,path).split(/[\\/]/)]){
    if(part)current=join(current,part)
    try{if(lstatSync(current).isSymbolicLink())throw Object.assign(Error('Owned profile contains a symlink'),{code:'storage_symlink'})}
    catch(error){if(error.code!=='ENOENT')throw error}
  }
  function bytes(file){
    let info;try{info=lstatSync(file)}catch(error){if(error.code==='ENOENT')return 0;throw error}
    if(info.isSymbolicLink()){
      const expected=links.get(relative(path,file));
      const target=join(resolve(request.dataRoot),'kernel-homes','zcode','plugins');
      const identity=lstatSync(file,{bigint:true});
      if(!expected||!sameLinkTarget(expected.target,target)||!sameLinkTarget(readlinkSync(file),target)||String(identity.dev)!==expected.device||String(identity.ino)!==expected.inode||String(identity.mtimeNs)!==expected.mtimeNs)throw Object.assign(Error('Owned profile link changed or is not authorized'),{code:'storage_symlink'});
      let current=resolve(request.dataRoot);
      for(const name of ['kernel-homes','zcode','plugins']){
        if(lstatSync(current).isSymbolicLink())throw Object.assign(Error('Shared plugin ancestor changed'),{code:'storage_symlink'});
        current=join(current,name);
      }
      if(lstatSync(current).isSymbolicLink()){
        const selected=process.platform==='win32'&&process.env.NATSUM_PLUGIN_ROOT;
        const actual=selected&&join(selected,'zcode');
        if(!actual||resolve(request.dataRoot)!==process.env.NATSUM_DATA_ROOT||!sameLinkTarget(readlinkSync(current),actual)||
           lstatSync(selected).isSymbolicLink()||lstatSync(actual).isSymbolicLink())throw Object.assign(Error('Shared plugin mount changed'),{code:'storage_symlink'});
        current=actual;
      }
      if(!lstatSync(current).isDirectory())throw Object.assign(Error('Shared plugin target changed'),{code:'storage_symlink'});
      return 0;
    }
    if(info.isFile())return info.size
    return info.isDirectory()?readdirSync(file).reduce((sum,name)=>sum+bytes(join(file,name)),0):0
  }
  const size=bytes(path);rmSync(path,{recursive:true,force:true});return size
}
if (!dbPath) { process.stderr.write('A database path is required.\n'); process.exit(2) }
try {
  // New stores are private from their first creation; existing files are never chmodded.
  try { closeSync(openSync(dbPath, constants.O_CREAT | constants.O_EXCL | constants.O_WRONLY, 0o600)) }
  catch (error) { if (error?.code !== 'EEXIST') throw error }
  const history = new ConversationHistory(dbPath)
  try {
    const input = createInterface({ input: process.stdin, crlfDelay: Infinity })
    for await (const line of input) {
      let request, response
      try {
        if (Buffer.byteLength(line) > 32 * 1024 * 1024) throw Object.assign(new Error('request exceeds 32 MiB'), { code: 'TOO_LARGE' })
        request = JSON.parse(line)
        if (!request || typeof request !== 'object' || typeof request.id !== 'string' || !request.id.trim() || request.id.length > 256) throw Object.assign(new Error('id is required'), { code: 'INVALID_INPUT' })
        let value
        if (request.op === 'append') value = history.append({workspace:request.workspace,sessionId:request.sessionId,turn:request.turn,expectedTurnCount:request.expectedTurnCount})
        else if(request.op==='fork')value=history.fork(request)
        else if(request.op==='purge')value=history.purge(request)
        else if(request.op==='purgeOwned')value=history.purge({...request,beforeDelete:()=>removeOwnedProfile(request)})
        else if (request.op === 'search') value = history.search(request)
        else if (request.op === 'list') value = history.list(request)
        else if (request.op === 'appUsage') value = await history.appUsage(request)
        else if (request.op === 'usageSnapshot') value = await history.usageStats(request)
        else if (request.op === 'usage') value = history.usage(request)
        else if (request.op === 'sessionPreset') value = history.sessionPreset(request)
        else if (request.op === 'sessionPresetLock') value = history.sessionPresetLock(request)
        else if (request.op === 'title') value = history.title(request)
        else if (request.op === 'sessionTeam') value = history.sessionTeam(request)
        else if (request.op === 'sessionModeState') value = history.sessionModeState(request)
        else if (request.op === 'bindSessionPermission') value = history.bindSessionPermission(request)
        else if (request.op === 'saveModeState') value = history.saveModeState(request)
        else if (request.op === 'sessionObjectives') value = history.sessionObjectives(request)
        else if (request.op === 'exitPlanReadOnly') value = history.exitPlanReadOnly(request)
        else if (request.op === 'sessionPermission') value = history.sessionPermission(request)
        else if (request.op === 'preferences') value = history.preferences(request)
        else if (request.op === 'load') value = history.load(request)
        else throw Object.assign(new Error('unknown operation'), { code: 'INVALID_OPERATION' })
        response = { id: request.id, ok: true, value }
      } catch (error) {
        response = { id: typeof request?.id === 'string' ? request.id : null, ok: false,
          error: { code: typeof error?.code === 'string' ? error.code : 'INVALID_INPUT', message: error instanceof Error ? error.message : 'request failed' } }
      }
      if (!process.stdout.write(JSON.stringify(response) + '\n')) await once(process.stdout, 'drain')
    }
  } finally { history.close() }
} catch (error) {
  process.stderr.write(`Unable to open Natsum history: ${error instanceof Error ? error.message : 'unknown error'}\n`)
  process.exitCode = 1
}
