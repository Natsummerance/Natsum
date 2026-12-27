"""Original Task queue/mapper/index-syncer use the one real native owner."""
import sys
from pathlib import Path
import time
import unittest
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'backend/natsum-service'),str(ROOT/'tests')]
import test_native_services as fixture

class NativeTaskFacade(unittest.TestCase):
    setUp=fixture.NativeServicesTests.setUp
    call=fixture.NativeServicesTests.call
    def wait_events(self,key,types):
        deadline=time.monotonic()+8;events=[];cursor=0
        while time.monotonic()<deadline:
            page=self.call('events','poll',{'id':key,'service':'tasks','after':cursor});cursor=page['cursor']
            self.assertFalse(page.get('error'),page);events.extend(row['value'] for row in page['events'])
            if types<={row.get('type') for row in events}:return events
            time.sleep(.03)
        self.fail('Original Task events missing: '+str(events))
    def test_v4_first_input_starts_one_turn_and_replay_keeps_same_session(self):
        scope=str(self.work)
        envelope={'workspace':{'workspacePath':scope,'workspaceKey':scope},'clientId':'test-client','commandId':'first-owner',
            'sessionId':None,'issuedAt':int(time.time()*1000),'type':'createSession',
            'payload':{'workspaceId':scope,'sessionId':'first-session','firstInput':{'text':'Return the fixed native response.',
                'modelSelection':{'providerId':'oMLX','modelId':'fixture-model'}}}}
        for status in ('accepted','duplicate'):
            ack=self.call('agent','sendConversationCommandV4',{'workspacePath':scope,'envelope':envelope})
            self.assertEqual(ack['status'],status)
            self.assertEqual(ack['result']['sessionId'],'first-session')
        for event in self.server.runs.events('first-owner'):pass
        turns=self.server.history.call({'op':'load','sessionId':'first-session'})['turns']
        self.assertEqual([(row['id'],row['state']) for row in turns],[('first-owner','completedSuccess')])
        self.assertIn('fixed native response',turns[0]['answer'])

    def test_original_queue_uses_v4_schema_and_one_native_history_writer(self):
        scope={'workspacePath':str(self.work),'sessionId':'task-owner','model':{'providerId':'oMLX','modelId':'fixture-model'}}
        self.call('session','createSession',scope)
        self.call('events','subscribe',{'id':'original-task-stream','service':'tasks','event':'onDynamicStreamEvent','arg':'task-owner'})
        ack=self.call('tasks','enqueueTaskCommand',{'workspacePath':str(self.work),'taskId':'task-owner','commandId':'queue-command',
            'traceId':'queue-input','queryId':'queue-input','clientId':'fixture','content':'Original queue fixture'})
        self.assertTrue(ack['accepted'])
        events=self.wait_events('original-task-stream',{'agent_message_chunk','task_complete'})
        self.assertTrue(any(row.get('content')=='fixed native response' for row in events if row['type']=='agent_message_chunk'),events)
        self.assertEqual(len(self.model.calls),1)
        rows=self.server.runs.snapshot()['runs'];self.assertEqual(rows[0]['requestId'],'queue-input')
        self.assertEqual(rows[0]['state'],'completedSuccess')
        saved=self.server.history.call({'op':'load','sessionId':'task-owner'})['turns'];self.assertEqual(len(saved),1)
        self.assertEqual(saved[0]['text'],'Original queue fixture')
        self.call('events','unsubscribe',{'id':'original-task-stream','service':'tasks'})
    def test_workspace_config_actual_native_models_and_original_physical_frame(self):
        scope={'workspacePath':str(self.work),'sessionId':'config-owner','model':{'providerId':'oMLX','modelId':'fixture-model'}}
        self.call('session','createSession',scope)
        self.call('events','subscribe',{'id':'actual-config','service':'agent','event':'onDynamicWorkspaceConfigFrame','arg':{'workspacePath':str(self.work)}})
        sub=self.call('agent','subscribeWorkspaceConfigV4',{'workspacePath':str(self.work),'runtimePolicy':'existing-only'})
        deadline=time.monotonic()+5;frames=[]
        while time.monotonic()<deadline:
            page=self.call('events','poll',{'id':'actual-config','service':'agent','after':0});frames=page['events']
            if frames:break
            time.sleep(.03)
        self.assertTrue(frames,page)
        frame=frames[0]['value'];self.assertEqual(frame['subscriptionId'],sub['ack']['subscriptionId'])
        text=str(frame);self.assertIn('fixture-model',text);self.assertIn('workspace-config/',text)
        self.assertEqual(self.model.calls,[])
        self.call('agent','unsubscribeWorkspaceConfigV4',{'workspacePath':str(self.work),'subscriptionId':sub['ack']['subscriptionId']})

    def test_original_config_option_uses_cas_and_updates_real_native_policy(self):
        scope={'workspacePath':str(self.work),'sessionId':'config-cas','mode':'build','model':{'providerId':'oMLX','modelId':'fixture-model'}}
        # Pi lacks a native plan. Exercise the real plan-capable Codex adapter.
        snapshot=self.call('session','createSession',scope,executor='codex')
        self.assertEqual(snapshot['session']['mode'],'build')
        actor=next(iter(self.server.native_actors.actors.values()))
        self.assertEqual(actor.resources.context['permission'],'read-only')
        for mode in ('guarded','plan','guarded'):
            options=self.call('tasks','setConfigOption',{'taskId':'config-cas','configId':'mode','value':mode},executor='codex')
            self.assertTrue(options)
            snapshot=self.call('session','readSession',{'workspacePath':str(self.work),'sessionId':'config-cas'},executor='codex')
            self.assertEqual(snapshot['session']['mode'],mode)
            actors=list(self.server.native_actors.actors.values())
            self.assertEqual(actors[-1].resources.context['permission'],'read-only' if mode=='plan' else 'workspace-write')
        self.assertEqual(self.model.calls,[])
        receipts=self.server.native_services.sessions['config-cas']['commandReceipts']
        self.assertEqual(len(receipts),3)
        self.assertEqual({row['status'] for row in receipts.values()},{'accepted'})

    def _seed_archived_native(self,sid):
        self.call('session','createSession',{'workspacePath':str(self.work),'sessionId':sid,'model':{'providerId':'oMLX','modelId':'fixture-model'}})
        self.server.history.call({'op':'append','sessionId':sid,'expectedTurnCount':0,'turn':{'id':sid+'-fixture',
            'text':'Own archived fixture','answer':'Own retained result','reasoning':'','model':'fixture-model','provider':'oMLX','executor':'pi',
            'started':1000,'ended':2000,'state':'completedSuccess'}})
        self.call('tasks','archiveTask',{'workspacePath':str(self.work),'taskId':sid})

    def test_archived_permanent_deletion_reuses_atomic_native_storage_owner(self):
        self._seed_archived_native('delete-native')
        profile=self.server.native_services.descriptor_root/'delete-native'
        self.assertTrue(profile.is_dir())
        preview=self.call('tasks','previewArchivedTaskDeletion',{'workspacePath':str(self.work),'taskId':'delete-native'})
        self.assertNotIn('blockedReason',preview);self.assertGreater(preview['deletedFiles'],0)
        result=self.call('tasks','permanentlyDeleteArchivedTask',{'workspacePath':str(self.work),'taskId':'delete-native','operationId':'delete-owned-native','revision':preview['revision']})
        self.assertEqual(result['status'],'deleted',result);self.assertFalse(profile.exists())
        self.assertNotIn('delete-native',{row['id'] for row in self.server.history.call({'op':'list'})['sessions']})
        self.assertEqual(self.model.calls,[])

    def test_permanent_deletion_blocks_parent_references_and_changed_preview(self):
        self._seed_archived_native('delete-parent')
        service=self.server.native_services
        with service.lock:
            service.sessions['cold-child']={'executor':'pi','workspacePath':str(self.work),'parentSessionId':'delete-parent','createdAt':1}
            service._write_descriptor('cold-child')
        preview=self.call('tasks','previewArchivedTaskDeletion',{'workspacePath':str(self.work),'taskId':'delete-parent'})
        self.assertEqual(preview['blockedReason'],'in-use');self.assertEqual(preview['forks'][0]['sessionId'],'cold-child')
        with service.lock:
            service.sessions.pop('cold-child');(service.descriptor_root/'cold-child/owner.json').unlink();(service.descriptor_root/'cold-child').rmdir()
        preview=self.call('tasks','previewArchivedTaskDeletion',{'workspacePath':str(self.work),'taskId':'delete-parent'})
        self.call('tasks','renameTask',{'workspacePath':str(self.work),'taskId':'delete-parent','title':'Changed after preview'})
        result=self.call('tasks','permanentlyDeleteArchivedTask',{'workspacePath':str(self.work),'taskId':'delete-parent','operationId':'delete-parent-operation','revision':preview['revision']})
        self.assertEqual(result['status'],'blocked');self.assertEqual(result['reason'],'changed')
        self.assertTrue((service.descriptor_root/'delete-parent').is_dir());self.assertEqual(self.model.calls,[])

if __name__=='__main__':unittest.main()
