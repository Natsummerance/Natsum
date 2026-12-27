"""Import-only sessions are readable without synthesizing persisted turns."""
import http.client
import json
import unittest
from native_services import NativeServices
import test_native_services as fixture


class NativeHistoryRead(unittest.TestCase):
    setUp=fixture.NativeServicesTests.setUp
    call=fixture.NativeServicesTests.call

    def history(self,params):
        client=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=15)
        client.request('POST','/natsum-files/v1/natsum/history',json.dumps(params),
            {'Content-Type':'application/json','Origin':self.server.origin,'X-Natsum-Intent':'1'})
        response=client.getresponse();body=json.loads(response.read());client.close()
        self.assertEqual(response.status,200,body)
        return body['value']

    def test_import_directory_and_full_native_rows_survive_cold_read_without_models(self):
        imported={'source':'claudeCode','title':'Neutral native directory','createdAt':1000,'updatedAt':4000,
            'messages':[{'role':'assistant','content':'First original answer','timestamp':1000},
                        {'role':'user','content':'','timestamp':2000},
                        {'role':'user','content':'Original question','timestamp':3000},
                        {'role':'assistant','content':'Original answer','timestamp':4000}]}
        self.call('agent','createSession',{'workspacePath':str(self.work),'sessionId':'read-import',
            'model':{'providerId':'oMLX','modelId':'fixture-model'},'importedHistory':imported},executor='zcode')
        self.assertEqual(self.server.history.call({'op':'list'})['sessions'],[])
        for actor in self.server.native_actors.actors.values():
            actor.close()
            self.assertIsNotNone(actor.resources.process.poll())
        self.server.native_services.close()
        self.server.native_services=NativeServices(self.server)
        def forbid_models():raise AssertionError('Reading history must not query or initialize a model')
        self.bridge.models=forbid_models
        directory=self.history({'op':'list','limit':1,'offset':0})['sessions']
        self.assertEqual(len(directory),1)
        self.assertEqual(directory[0]['id'],'read-import')
        self.assertEqual(directory[0]['title'],'Neutral native directory')
        self.assertEqual(directory[0]['turnCount'],0)
        self.assertEqual(directory[0]['nativeImport']['nativeMessageCount'],4)
        self.assertEqual(self.history({'op':'list','limit':1,'offset':1})['sessions'],[])
        result=self.history({'op':'load','sessionId':'read-import'})
        self.assertEqual(result['turns'],[])
        self.assertEqual([row['text'] for row in result['nativeRows'] if row['kind'] in ('userInput','assistantText')],
            [row['content'] for row in imported['messages']])
        self.assertEqual(result['nativeImport']['source'],'claudeCode')
        self.assertEqual(self.server.history.call({'op':'list'})['sessions'],[])
        self.assertEqual(self.model.calls,[])


    def test_native_side_sessions_restore_on_their_parent_without_leaking_to_search(self):
        from concurrent.futures import ThreadPoolExecutor
        from uuid import uuid4

        def append(sid,answer):
            turn=dict(id=uuid4().hex,text='Neutral prompt',answer=answer,reasoning='',model='fixture-model',
                      provider='oMLX',executor='pi',state='completedSuccess',started=100,ended=200)
            self.server.history.call(dict(op='append',sessionId=sid,turn=turn,expectedTurnCount=0))

        def side(sid,command):
            return self.call('agent','sendConversationCommandV4',dict(sessionId=sid,localRow=True,
                envelope=dict(type='createSelectionSideSession',sessionId=sid,clientId='desktop',
                              commandId=command,issuedAt=1985227200000,payload={})))

        append('parent','Parent proof')
        append('unrelated','Unrelated proof')
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies=[r.result() for r in (pool.submit(side,'parent','create-side'),pool.submit(side,'parent','create-side'))]
        self.assertEqual(sorted(r['status'] for r in replies),['accepted','duplicate'])
        self.assertEqual(replies[0]['result'],replies[1]['result'])
        child=replies[0]['result']['sessionId']
        self.assertEqual(self.history(dict(op='load',sessionId=child))['turns'],[])
        append(child,'side-answer-only')
        draft=side('parent','separate-draft')['result']['sessionId']
        for actor in list(self.server.native_actors.actors.values()):actor.close()
        self.server.native_services.close()
        self.server.native_services=NativeServices(self.server)
        self.assertEqual(side('parent','create-side')['result']['sessionId'],child)
        main=self.history(dict(op='load',sessionId='parent'))
        self.assertEqual(main['selectionSideSessionIds'],[draft,child])
        self.assertEqual([item['hasMessages'] for item in main['selectionSideSessions']],[False,True])
        self.assertNotIn('side-answer-only',json.dumps(main))
        self.assertNotIn('selectionSideSessionIds',self.history(dict(op='load',sessionId='unrelated')))
        self.assertEqual(self.history(dict(op='load',sessionId=child))['parentSessionId'],'parent')
        for op in ('list','search'):
            visible={self.history(dict(op=op,limit=1,offset=i))['sessions'][0]['id'] for i in range(2)}
            self.assertEqual(visible,{'parent','unrelated'})
        self.assertEqual(self.history(dict(op='search',query='side-answer-only'))['total'],0)
        stored=next(row for row in self.server.history.call(dict(op='list'))['sessions'] if row['id']==child)
        self.history(dict(op='purge',sessionId=child,expectedTurnCount=stored['turnCount'],expectedUpdatedAt=stored['updatedAt']))
        self.assertEqual(self.history(dict(op='load',sessionId='parent'))['selectionSideSessionIds'],[draft])
        self.assertEqual(self.model.calls,[])


if __name__=='__main__':unittest.main()
