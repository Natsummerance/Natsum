// Same owner and service transports used by Main and authenticated Source Server.
import assert from 'node:assert/strict'
import {createNatsumElectronOwnerTransport} from '../backend/natsum-electron/owner-transport.mjs'
import {createElectronPrivateSettingProxy} from '../backend/natsum-electron/private-setting-ports.mjs'
import {createNatsumServiceBridge} from '../backend/natsum-core/src/upstream-window-controller.mjs'
import {connectServerRemote} from '../backend/natsum-core/src/upstream-source-server.mjs'
import {connectViaWebSocket} from '../frontend/gloom-app/packages/client/src/websocket.ts'
import {createMessagePortServiceConnection} from '../frontend/gloom-app/packages/client/src/messageport.ts'
import {ChannelServer,MessagePortProtocol} from '../frontend/gloom-app/packages/rpc/src/index.ts'
import {exposeWindowHostAttachmentServices} from '../frontend/gloom-app/packages/desktop/src/host/windowHostAttachmentRpcPolicy.ts'
import {createSourceSettingsServiceCollection} from '../frontend/gloom-app/packages/desktop/src/host/sourceSettingsServiceCollection.ts'
import {SourceServerDirectory} from '../frontend/gloom-app/packages/desktop/src/host/sourceServerDirectory.ts'
import {SourceServerConnectionManager} from '../frontend/gloom-app/packages/desktop/src/host/sourceServerConnectionManager.ts'
import {createSourceServerManagementService} from '../frontend/gloom-app/packages/desktop/src/host/sourceServerManagementService.ts'
import * as ids from '../frontend/gloom-app/packages/services/src/index.ts'
import {DATA_SYNC_CATEGORIES} from '../frontend/gloom-app/packages/ui/src/data-sync/app/categories.ts'

let input = ''
for await (const chunk of process.stdin) input += chunk
const {sender, port, token, targetWorkspace, targetProfile} = JSON.parse(input)
const owner = createNatsumElectronOwnerTransport(sender)
const bridge = createNatsumServiceBridge({request:owner.request, workspacePath:()=>sender.workspace, executor:()=> 'auto'})
const publicRequest = (action, params, signal, headers={})=>fetch(sender.origin + '/natsum-files/v1/natsum/' + action, {
  method:'POST',headers:{Origin:sender.origin,'Content-Type':'application/json','X-Natsum-Intent':'1', ...headers},
  body:JSON.stringify(params),signal
})
const local = createNatsumServiceBridge({request:publicRequest, workspacePath:()=>sender.workspace, executor:()=> 'auto'})
const host = await connectServerRemote({url:'http://127.0.0.1:' + port, token})
const created = []
const transfers = []
const disposables = []
globalThis.__GLOOM_RENDERER_DISABLE_LOGGING__ = true
function attach(services, clientMode, attachmentScope){
  const {port1,port2}=new MessageChannel()
  const protocol = new MessagePortProtocol(port1)
  const server = new ChannelServer(protocol,'host')
  exposeWindowHostAttachmentServices({server,services,clientMode,attachmentScope})
  const remote = createMessagePortServiceConnection(port2,{deviceSyncStateService:true,sourceServerManagementService:true})
  disposables.push(()=>{remote.dispose();server.dispose();protocol.disconnect()})
  return remote.services
}
let blocked = 0
let socket
const deadline = setTimeout(()=>{throw Error('Desktop sync timed out')},30000)
try {
  const collection = createSourceSettingsServiceCollection(host.services)
  const aliases = collection.get(ids.ISourceServerWorkspaceService)
  assert((await aliases.resolveWorkspace({workspacePath:targetWorkspace})).canonicalWorkspaceKey)
  // Persist a dormant profile via the same private settings owner used during
  // a Host restart. No Docker process or credential is used for this descriptor.
  const owners = {settingService:createElectronPrivateSettingProxy(owner.requestPrivate),credentialService:bridge.service('credential')}
  const profile = await new SourceServerDirectory(owners).ensureProfile(
    {kind:'docker',container:'sync-fixture'},{deferCredentials:true})
  const directory = new SourceServerDirectory(owners)
  const manager = new SourceServerConnectionManager({directory})
  const management = createSourceServerManagementService({directory,manager})
  disposables.push(()=>{management.dispose();manager.dispose()})
  const localCollection = new ids.ServiceCollection()
    .register(ids.ISourceServerManagementService,management)
    .register(ids.IUserConfigSyncService,bridge.service('userConfigSync'))
    .register(ids.IMcpSyncService,bridge.service('mcpSync'))
    .register(ids.ISkillSyncService,bridge.service('skillSync'))
    .register(ids.IPluginSyncService,bridge.service('pluginSync'))
    .register(ids.ISettingsSyncService,bridge.service('settingsSync'))
    .register(ids.IDeviceSyncStateService,bridge.service('deviceSyncState'))
  const desktop = attach(localCollection,'desktop-continuous',{kind:'local'})
  const mobile = attach(localCollection,'web-remote-replayable',{kind:'local'})
  const reloaded = await desktop.sourceServerManagementService.getSnapshot()
  assert.equal(reloaded.profiles[0].profileId,profile.profileId)
  await desktop.sourceServerManagementService.renameProfile(profile.profileId,'Renamed desk')
  assert.equal((await local.service('sourceServerManagement').getSnapshot()).profiles[0].displayName,'Renamed desk')
  const senderServices = {
    userConfigSyncService:desktop.userConfigSyncService,
    mcpSyncService:desktop.mcpSyncService,
    skillSyncService:desktop.skillSyncService,
    pluginSyncService:desktop.pluginSyncService,
    pluginManagementService:local.service('pluginManagement'),
    systemService:local.service('system')
  }
  const targetServices = attach(collection,'desktop-continuous',{kind:'source-settings',sourceServerId:'sync-target'})
  assert.equal((await senderServices.systemService.info()).homedir,sender.profile)
  assert.equal((await targetServices.systemService.info()).homedir,targetProfile)
  const workspace = {sourceWorkspacePath:sender.workspace,targetWorkspacePath:targetWorkspace}
  for (const category of DATA_SYNC_CATEGORIES) {
    const kind=category.id
    const name=({skills:'skillSync',mcp:'mcpSync',plugins:'pluginSync'})[kind]??'userConfigSync'
    const source = category.getService(senderServices)
    const target = category.getService(targetServices)
    const listed = await source.listSyncItems()
    assert.equal(listed.items.length, 1, 'sender ' + kind)
    const key = listed.items[0].key
    const keys = {keys:[key]}
    const payload = await source.exportSyncItems({...keys,workspace})
    const targetList = await target.listSyncItems()
    assert.equal(targetList.items.length, 0, 'receiver ' + kind)
    const write = await target.checkSyncWriteAccess()
    assert(write && typeof write === 'object')
    const send = item=>target.importSyncItems({payload, items:[{key, ...item}]})
    const create = await send({mode:'createOnly'})
    assert.equal(create.results[0].status, 'created', kind + ': ' + create.results[0].error)
    assert.equal((await target.listSyncItems()).items[0].key, key)
    const initial = (await source.getSyncContentHashes({...keys,targetHomeDir:targetList.homeDir,workspace})).hashes[key]
    assert(initial)
    assert.equal((await target.getSyncContentHashes(keys)).hashes[key], initial)
    assert.equal((await send({mode:'createOnly'})).results[0].status, 'conflict')
    assert.equal((await send({mode:'overwrite',expectedTargetHash:'old'})).results[0].status, 'conflict')
    assert.equal((await send({mode:'overwrite',expectedTargetHash:initial})).results[0].status, 'updated')
    transfers.push({target, source, kind, key, keys})
    const pocket = await publicRequest('gloom',{service:name,method:'exportSyncItems',args:[keys]},undefined,
      {'X-Natsum-Client-Mode':'web-remote-replayable'})
    assert.equal(pocket.status,403)
    assert.equal((await pocket.json()).error.code,'desktop_only')
    created.push(kind)
  }
  const browser = await connectViaWebSocket('ws://127.0.0.1:' + port + '/ws?token=' + encodeURIComponent(token),
    {onOpenSocket:ws=>{socket=ws}})
  for (const name of ['skillSyncService','mcpSyncService','pluginSyncService','userConfigSyncService','settingsSyncService']) {
    await assert.rejects(browser[name][name==='settingsSyncService'?'importSelected':'importSyncItems']({}), /desktop-only/)
    blocked++
  }
  for(const {target,source,kind,key,keys} of transfers){
    const reverse = await target.exportSyncItems(keys)
    const receive = ()=>source.importSyncItems({payload:reverse, items:[{key,mode:'createOnly'}]})
    assert.equal((await receive()).results[0].status,'conflict',kind)
    if(kind==='commands'){
      reverse.items[0].relativePath='../unowned.md'
      await assert.rejects(receive(), /Invalid sync command path/)
    }
    if(kind==='skills'){
      reverse.items[0].path=targetProfile
      await assert.rejects(receive(), /outside the active workspace/)
    }
  }
  const commands = await collection.get(ids.ICommandsService).list({workspacePath:targetWorkspace})
  assert(commands.userCommands.some(item=>item.filePath.endsWith('/commands/sample.md')&&item.enabled))
  const skills = await collection.get(ids.ISkillsService).list({workspacePath:targetWorkspace})
  assert(skills.skills.some(item=>item.name==='demo-tool'&&item.enabled))
  await assert.rejects(senderServices.pluginManagementService.listPlugins({
    workspacePath:sender.profile,configScope:'workspace'
  }), error=>error.code==='workspace_mismatch')

  const mirror = 'sample-echo@desk-market'
  const market = senderServices.pluginManagementService
  await assert.rejects(market.addPluginMarketplace({
    workspacePath:sender.profile,source:sender.workspace+'/desk-market'
  }), error=>error.code==='workspace_mismatch')
  await market.addPluginMarketplace({workspacePath:sender.workspace,source:sender.workspace+'/desk-market'})
  const registered = await market.installPlugin({
    workspacePath:sender.workspace,pluginName:'sample-echo',marketplace:'desk-market',scope:'user'
  })
  assert(registered.installedPlugins.some(item=>item.id===mirror))
  const plugins = DATA_SYNC_CATEGORIES.find(category=>category.id==='plugins')
  const source = plugins.getService(senderServices)
  const target = plugins.getService(targetServices)
  assert((await source.listSyncItems()).items.some(item=>item.key===mirror))
  const payload = await source.exportSyncItems({keys:[mirror]})
  const plan = payload.marketplace.sources['desk-market']
  assert.equal(plan.kind,'mirror',plan.error)
  const imported = await target.importSyncItems({payload,items:[{key:mirror,mode:'createOnly'}]})
  assert.equal(imported.results[0].status,'created',imported.results[0].error)
  assert((await target.listSyncItems()).items.some(item=>item.key===mirror))
  const visible = await targetServices.pluginManagementService.listPlugins({
    workspacePath:targetWorkspace,configScope:'user'
  })
  assert(visible.plugins.some(item=>item.id===mirror&&item.enabled))
  const history = await desktop.deviceSyncStateService.getDeviceSyncStates()
  assert.equal(history['before-sync'].lastResult,'partial')
  await desktop.deviceSyncStateService.recordDeviceSyncResult({sourceServerId:'after-sync',result:'success'})
  const settings = desktop.settingsSyncService
  const selection = {selections:[{agent:'claudeCode',category:'commands',sourceScope:'global',targetScope:'global',
    importMode:'copy',commandPaths:[sender.profile+'/.claude/commands/native-import.md']}]}
  const ready = await settings.getClaudeAgentsFileMigrationStatus({})
  assert(ready.sourceExists&&!ready.targetExists)
  assert.equal((await settings.copyClaudeAgentsFileToGloomAgentsFile({})).status,'copied')
  assert.equal((await settings.copyClaudeAgentsFileToGloomAgentsFile({})).skippedReason,'targetExists')
  assert.equal((await settings.importSelected(selection)).taskResults[0].status,'success')
  await assert.rejects(mobile.mcpSyncService.importSyncItems({}),/Desktop/)
  assert((await mobile.settingsSyncService.getClaudeAgentsFileMigrationStatus({})).targetExists)
  await assert.rejects(mobile.settingsSyncService.importSelected(selection),/Desktop/)
  await assert.rejects(mobile.settingsSyncService.copyClaudeAgentsFileToGloomAgentsFile({overwrite:true}),/Desktop/)
  process.stdout.write(JSON.stringify({created, blocked, mirror}))
} finally {
  clearTimeout(deadline)
  socket?.close()
  for(const dispose of disposables)dispose()
  host.dispose()
  bridge.dispose()
  local.dispose()
}
