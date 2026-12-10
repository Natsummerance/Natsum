"""Pinned native import writes its own ledger; synthetic text only, no model."""
import unittest
import stat
import json
from pathlib import Path
from native_services import NativeServices
import test_native_services as fixture

class NativeImport(unittest.TestCase):
    setUp=fixture.NativeServicesTests.setUp
    call=fixture.NativeServicesTests.call

    def test_official_import_preserves_assistant_first_empty_user_and_times(self):
        imported={'source':'claudeCode','title':'Neutral imported fixture','createdAt':1000,'updatedAt':4000,
                  'messages':[{'role':'assistant','content':'Assistant first fixture','timestamp':1000},
                              {'role':'user','content':'','timestamp':2000},
                              {'role':'user','content':'Original fixture question','timestamp':3000},
                              {'role':'assistant','content':'Original fixture answer','timestamp':4000}]}
        self.call('agent','createSession',{'workspacePath':str(self.work),'sessionId':'import-fixture',
            'model':{'providerId':'oMLX','modelId':'fixture-model'},'importedHistory':imported},executor='zcode')
        snapshot=self.server.native_services.native_snapshot('import-fixture')
        rows=self.server.native_services.native_conversation_rows('import-fixture')
        self.assertIn('rows',rows)
        self.assertEqual([row['text'] for row in rows['rows'] if row['kind'] in ('userInput','assistantText')],[row['content'] for row in imported['messages']])
        self.assertIsInstance(snapshot,dict)
        self.assertIn('messages',snapshot,snapshot.keys())
        self.assertEqual(len(snapshot['messages']),4,snapshot)
        self.assertEqual([row['info']['role'] for row in snapshot['messages']],['assistant','user','user','assistant'])
        self.assertEqual([row['parts'][0]['text'] for row in snapshot['messages']],[row['content'] for row in imported['messages']])
        self.assertEqual([row['info']['time']['created'] for row in snapshot['messages']],[1000,2000,3000,4000])
        native_ids=[row['info']['messageId'] for row in snapshot['messages']]
        request={'workspacePath':str(self.work),'sessionId':'import-fixture',
            'model':{'providerId':'oMLX','modelId':'fixture-model'},'importedHistory':imported}
        self.call('agent','createSession',request,executor='zcode')
        self.assertEqual([row['info']['messageId'] for row in self.server.native_services.native_snapshot('import-fixture')['messages']],native_ids)
        failure=self.call('agent','createSession',{**request,'importedHistory':{**imported,'title':'Another import'}},executor='zcode',status=409)
        self.assertEqual(failure['error']['code'],'native_import_conflict')
        cache=self.server.native_services.snapshot_path('import-fixture')
        self.assertEqual(stat.S_IMODE(cache.stat().st_mode),0o600)
        for actor in set(self.server.native_actors.actors.values()):actor.close()
        cold=NativeServices(self.server);self.addCleanup(cold.close)
        self.assertEqual([row['info']['messageId'] for row in cold.native_snapshot('import-fixture')['messages']],native_ids)
        self.assertEqual(cold.native_snapshot('import-fixture',with_metadata=True)['source'],'claudeCode')
        self.assertEqual(cold.native_conversation_rows('import-fixture'),rows)
        metadata=json.loads((cold.descriptor_root/'import-fixture/owner.json').read_text())
        self.assertEqual(metadata['createdAt'],1000)
        self.assertEqual(metadata['nativeUpdatedAt'],cold.native_snapshot('import-fixture')['session']['updatedAt'])
        self.assertEqual(metadata['nativeMessageCount'],4)
        self.assertEqual(self.model.calls,[])

    def test_official_shared_context_keeps_provenance_and_artifact_reference(self):
        (self.work/'neutral-artifact.txt').write_text('Neutral owned artifact fixture')
        imported={'source':'sharedContext','title':'Neutral shared context','createdAt':1000,'markdown':'# Neutral shared context\nOwned imported text.',
                  'provenance':{'shareId':'fixture-share','contextId':'fixture-context','projectionSha256':'a'*64,
                  'artifactSetSha256':'b'*64,'formatterVersion':1,'markdownSha256':'c'*64,
                  'installedArtifacts':[{'artifactId':'fixture-artifact','workspaceRelativePath':'neutral-artifact.txt'}]}}
        self.call('agent','createSession',{'workspacePath':str(self.work),'sessionId':'shared-fixture',
            'model':{'providerId':'oMLX','modelId':'fixture-model'},'importedHistory':imported},executor='zcode')
        snapshot=self.server.native_services.native_snapshot('shared-fixture')
        self.assertIn('Neutral shared context',str(snapshot['messages']))
        self.assertIn('fixture-share',str(snapshot['messages']))
        view=self.server.native_services.native_snapshot('shared-fixture',with_metadata=True)
        self.assertEqual(view['provenance'],imported['provenance'])
        self.assertEqual((self.work/'neutral-artifact.txt').read_text(),'Neutral owned artifact fixture')
        self.assertEqual(snapshot['messages'][0]['info']['semantics']['uiVisibility'],'hidden')
        self.assertEqual(self.model.calls,[])
        self.assertEqual(self.server.history.call({'op':'list'})['sessions'],[])

    def test_continuation_native_rows_keep_official_request_identity(self):
        imported={'source':'claudeCode','title':'Continuation fixture','messages':[
            {'role':'user','content':'Imported neutral context','timestamp':1000},
            {'role':'assistant','content':'Imported neutral answer','timestamp':2000}]}
        self.call('agent','createSession',{'workspacePath':str(self.work),'sessionId':'continue-import',
            'model':{'providerId':'oMLX','modelId':'fixture-model'},'importedHistory':imported},executor='zcode')
        self.call('tasks','sendPrompt',{'taskId':'continue-import','content':'Continue neutral import','queryId':'owned-import-next'},executor='zcode')
        frames=list(self.server.runs.events('owned-import-next'))
        self.assertEqual(self.server.runs.snapshot()['runs'][0]['state'],'completedSuccess',frames)
        rows=self.server.native_services.native_conversation_rows('continue-import')
        self.assertEqual([row['text'] for row in rows['rows'] if row['kind']=='userInput'],['Imported neutral context',next(row['text'] for row in rows['rows'] if row['kind']=='userInput' and 'Continue neutral import' in row['text'])])
        view=self.server.native_services.native_snapshot('continue-import',with_metadata=True)
        self.assertIn('owned-import-next',view['coveredRequestIds'])
        self.assertTrue(any(row['kind']=='assistantText' and 'fixed native response' in row['text'] for row in rows['rows']))
        self.assertGreaterEqual(len(self.model.calls),1)
        self.assertIn('Imported neutral context',str(self.model.calls[0]))
        self.assertIn('Imported neutral answer',str(self.model.calls[0]))

    def test_original_task_importer_scans_owned_native_profile_and_creates_actual_ledger(self):
        self.server.preferences.call({'expectedRevision':0,'patch':{'gloom.nativeModelSelection':{'providerId':'oMLX','modelId':'fixture-model'}}},self.server.history)
        source=Path(self.server.data_root)/'native-sessions'/'owned-workspace'/'owned-claude'/'claude'/'native-state'/'owned-authority'/'projects'/'owned-project'/'native-source.jsonl'
        source.parent.mkdir(parents=True)
        records=[{'type':'user','cwd':str(self.work),'sessionId':'native-source','uuid':'source-user',
                  'timestamp':'2026-01-01T00:00:00Z','message':{'role':'user','content':'Original owned import question'}},
                 {'type':'assistant','cwd':str(self.work),'sessionId':'native-source','uuid':'source-answer',
                  'timestamp':'2026-01-01T00:00:01Z','message':{'role':'assistant','model':'unknown-historical-model',
                  'content':[{'type':'text','text':'Original owned import answer'}]}}]
        source.write_text(''.join(json.dumps(row)+'\n' for row in records))
        candidates=self.call('tasks','scanImportableClaudeSessions',{'workspacePath':str(self.work)},executor='zcode')
        self.assertEqual([row['sessionId'] for row in candidates],['native-source'])
        result=self.call('tasks','importClaudeSessions',{'workspacePath':str(self.work),'sessionIds':['native-source']},executor='zcode')
        self.assertFalse(result['failed'],result)
        self.assertEqual(len(result['imported']),1,result)
        sid=result['imported'][0]['taskId']
        snapshot=self.call('agent','readSession',{'workspacePath':str(self.work),'sessionId':sid},executor='zcode')
        self.assertEqual([row['parts'][0]['text'] for row in snapshot['messages']],['Original owned import question','Original owned import answer'])
        self.assertTrue(self.server.native_services.native_conversation_rows(sid)['rows'])
        self.assertEqual(self.model.calls,[])
        self.assertTrue(source.exists())

    def test_native_rows_pagination_keeps_all_original_messages(self):
        messages=[{'role':'user' if index%2==0 else 'assistant','content':'Neutral pagination fixture '+str(index),
                   'timestamp':1000+index} for index in range(220)]
        self.call('agent','createSession',{'workspacePath':str(self.work),'sessionId':'paged-import',
            'model':{'providerId':'oMLX','modelId':'fixture-model'},
            'importedHistory':{'source':'claudeCode','title':'Pagination fixture','messages':messages}},executor='zcode')
        rows=self.server.native_services.native_conversation_rows('paged-import')
        self.assertGreater(len(rows['rows']),200)
        self.assertEqual([row['text'] for row in rows['rows'] if row['kind'] in ('userInput','assistantText')],[row['content'] for row in messages])
        self.assertEqual(len({row['rowId'] for row in rows['rows']}),len(rows['rows']))
        self.assertFalse(rows['hasMore'])
        self.assertEqual(self.model.calls,[])

if __name__=='__main__':unittest.main()
