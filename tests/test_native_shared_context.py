"""Authenticated local import, real Gloom ledger, isolated CLI processes and model."""
import time
import unittest
from uuid import uuid4
import test_native_services as fixture
from native_shared_context import materialize
from omlx import ModelError


class ContextReference(unittest.TestCase):
    setUp=fixture.NativeServicesTests.setUp
    call=fixture.NativeServicesTests.call

    def create(self,sid):
        shared={'source':'sharedContext','title':'Shared handover','createdAt':1000,'markdown':'# Context\nIsolated handover proof 7236.',
                'provenance':{'shareId':'fixture-id','contextId':'context-fixture','projectionSha256':'4'*64,
                'artifactSetSha256':'1'*64,'formatterVersion':1,'markdownSha256':'5'*64,'status':'pending',
                'shareUrl':'https://ai.iphone5.cn/cn/share/fixture','installedArtifacts':[]}}
        self.call('session','createSession',{'workspacePath':str(self.work),'sessionId':sid,
                  'persistence':'immediate','importedHistory':shared},executor='pi')
        self.refs=[{'kind':'shared_context_import','context_id':'context-fixture'}]
        services=self.server.native_services
        self.assertEqual(materialize(services,sid,self.refs),shared['markdown'])
        self.assertEqual(services.projection.native_import_metadata(sid)['provenance']['contextId'],'context-fixture')
        self.assertEqual(self.model.calls,[])
        for owner,refs in [('different-session',self.refs),(sid,[{**self.refs[0],'context_id':'wrong'}])]:
            with self.assertRaises(ModelError):materialize(services,owner,refs)

    def command(self,sid,kind,**payload):
        identifier=uuid4().hex
        request=dict(sessionId=sid,workspacePath=str(self.work),localRow=True,envelope=dict(
            sessionId=sid,clientId='fixture',commandId=identifier,issuedAt=int(time.time()*1000),
            type=kind,payload=payload,workspace=dict(workspacePath=str(self.work),workspaceKey=str(self.work))))
        if kind in ('retryTurn','editUserQuery'):
            request['envelope'].update(baseLogEpoch='natsum-host',baseRevision=self.server.runs.history_revision)
        ack=self.call('agent','sendConversationCommandV4',request,executor='pi')
        self.assertEqual(ack['status'],'accepted')
        return identifier

    def test_pi_consumes_real_model_free_import(self):
        sid='shared-to-pi'
        self.create(sid)
        identifier=self.command(sid,'sendText',text='Continue',context_refs=self.refs,
            modelSelection={'providerId':'oMLX','modelId':'fixture-model'})
        with self.server.runs.lock:
            self.assertTrue(self.server.runs.lock.wait_for(lambda:self.server.runs.rows[identifier]['done'],timeout=15))
            turn=self.server.runs.rows[identifier]['turn']
            self.assertEqual(turn['state'],'completedSuccess',turn.get('error'))
            self.assertEqual(turn['text'],'Continue')
        self.assertEqual(str(self.model.calls[0]).count('Isolated handover proof 7236.'),1)
        self.assertEqual(self.server.native_services.projection.native_import_metadata(sid)['source'],'sharedContext')
        for kind,payload in [('retryTurn',{}),('editUserQuery',dict(newText='Check again',workspaceMode='preserve'))]:
            identifier=self.command(sid,kind,target=dict(entityId=identifier,rowId=1),**payload)
            with self.server.runs.lock:
                self.assertTrue(self.server.runs.lock.wait_for(lambda:self.server.runs.rows[identifier]['done'],timeout=15))
                turn=self.server.runs.rows[identifier]['turn']
                self.assertEqual(turn['state'],'completedSuccess',turn.get('error'))
                self.assertEqual(turn['sharedContextRefs'],self.refs)
                self.assertNotIn('Isolated handover proof',turn['text'])
            self.assertEqual(str(self.model.calls[-1]).count('Isolated handover proof 7236.'),1)

    def test_discard_uses_original_session_without_a_model(self):
        sid='shared-decline'
        self.create(sid)
        self.command(sid,'discardSharedContext',contextId='context-fixture')
        with self.assertRaises(ModelError):materialize(self.server.native_services,sid,self.refs)
        self.assertEqual(self.model.calls,[])

