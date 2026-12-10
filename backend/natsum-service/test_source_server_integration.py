"""Original Source Server WS/IChannel against an isolated Natsum HTTP owner."""
import json
from pathlib import Path
import subprocess
import unittest

from test_worktree_integration import WorktreeHostIntegrationTests


class SourceServerIntegrationTests(WorktreeHostIntegrationTests):
    def test_original_controller_factories_and_source_identity_channel(self):
        snapshot=self.call('sourceServerManagement','getSnapshot')
        self.assertEqual(snapshot['profiles'],[]);self.assertEqual(snapshot['servers'],[])
        self.assertEqual(self.call('windowProjectChanges','getCapabilities'),{'version':1})
        directory=self.call('remoteProject','readDirectory');self.assertEqual(directory,{'hosts':[],'entries':[]})
        workspace=self.server.workspace.root
        self.server.history.call({'op':'append','sessionId':'fixture-session','expectedTurnCount':0,'turn':{
            'id':'fixture-turn','text':'Own neutral fixture','answer':'Own neutral response','reasoning':'','model':'fixture',
            'started':1000,'ended':2000,'state':'completedSuccess'}})
        token='fixture-source-ingress-token-0123456789'
        address=self.server.local_features.source_server_call('serve',{'authToken':token,'serverId':'fixture-source','port':0})
        source=Path(__file__).resolve().parents[2]
        script="""
import assert from 'node:assert/strict';
import {connectServerRemote,buildServerRemoteWorkspaceIdentity,TopicWireFrameAssembler,sessionsIndexTopicFrameSchema} from './backend/natsum-core/src/upstream-source-server.mjs';
let input='';for await(const chunk of process.stdin)input+=chunk;const data=JSON.parse(input);
const connection=await connectServerRemote({url:'http://127.0.0.1:'+data.port,token:data.token});
try{
 const identity=buildServerRemoteWorkspaceIdentity({serverId:'fixture-source',workspacePath:data.workspace});
 const alias=await connection.services.sourceServerWorkspaceService.resolveWorkspace({workspacePath:data.workspace});
 assert.ok(alias.canonicalWorkspaceKey);
 const snapshot=await connection.services.gloomSessionService.readSession({workspacePath:data.workspace,workspaceIdentity:identity,sessionId:'fixture-session'});
 assert.equal(snapshot.session.workspace.workspacePath,data.workspace);
 assert.equal(snapshot.session.workspace.workspaceKey,identity);
 assert.equal(snapshot.messages.at(-1).parts.find(part=>part.type==='text').text,'Own neutral response');
 const target={workspacePath:data.workspace,workspaceIdentity:identity};
 const assembler=new TopicWireFrameAssembler(sessionsIndexTopicFrameSchema);let received;
 const frameReady=new Promise(resolve=>{received=resolve;});
 const listener=connection.services.gloomAgentService.onDynamicSessionsIndexFrame(target)(wire=>{
  for(const item of assembler.accept(wire))if(item.kind==='complete')received(item.frame);
 });
 const subscription=await connection.services.gloomAgentService.subscribeSessionsIndexV4({...target,topic:'sessions-index/'+identity});
 let timer;try{
  const frame=await Promise.race([frameReady,new Promise((_,reject)=>{timer=setTimeout(()=>reject(Error('Original typed source frame was not delivered')),5000);})]);
  assert.equal(frame.payload.snapshot.workspaceId,identity);
  assert.equal(frame.topic,'sessions-index/'+identity);
 }finally{clearTimeout(timer);listener.dispose();await connection.services.gloomAgentService.unsubscribeSessionsIndexV4({...target,subscriptionId:subscription.ack.subscriptionId});}
 const wrong=buildServerRemoteWorkspaceIdentity({serverId:'wrong-source',workspacePath:data.workspace});
 await assert.rejects(connection.services.gloomSessionService.readSession({workspacePath:data.workspace,workspaceIdentity:wrong,sessionId:'fixture-session'}));
 process.stdout.write(JSON.stringify({originalProtocol:true,originalSourceWorkspace:true,nativeHistory:true,physicalPathRetained:true,foreignIdentityRejected:true,typedPhysicalFrame:true}));
}finally{connection.dispose();}
"""
        try:
            result=subprocess.run(['node','--input-type=module','-e',script],cwd=source,
                input=json.dumps({'port':address['port'],'token':token,'workspace':workspace}),text=True,capture_output=True,timeout=25)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertTrue(json.loads(result.stdout)['foreignIdentityRejected'])
        finally:self.server.local_features.source_server_call('close')

if __name__=='__main__':unittest.main()
