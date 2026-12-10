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


if __name__=='__main__':unittest.main()
