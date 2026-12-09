"""One actual HTTP request per original workspace model operation; no tools run."""
import json
import unittest
from urllib.parse import urlsplit
import test_provider_models as fixture

class ToolPeer(fixture.ModelPeer):
    def do_POST(self):
        body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.server.calls.append({'path':self.path,'headers':dict(self.headers),'body':body})
        path=urlsplit(self.path).path;arguments={'project':'owned','values':[1,2]};serialized=json.dumps(arguments)
        usage={'input_tokens':7,'output_tokens':3};prefix=[]
        if path.endswith('/chat/completions'):
            frames=[{'choices':[{'delta':{'content':'Single workspace result','tool_calls':[{'index':0,'id':'mock-call','function':{'name':'fixture_tool','arguments':serialized[:12]}}]}}]},
                    {'choices':[{'delta':{'tool_calls':[{'index':0,'function':{'arguments':serialized[12:]}}]},'finish_reason':'tool_calls'}],'usage':{'prompt_tokens':7,'completion_tokens':3}}]
            suffix='data: [DONE]\n\n'
        elif path.endswith('/responses'):
            frames=[{'type':'response.output_text.delta','delta':'Single workspace result'},
                    {'type':'response.output_item.done','output_index':0,'item':{'type':'function_call','call_id':'mock-call','name':'fixture_tool','arguments':serialized}},
                    {'type':'response.completed','response':{'usage':usage}}];suffix=''
        elif path.endswith('/messages'):
            frames=[{'type':'content_block_delta','index':0,'delta':{'type':'text_delta','text':'Single workspace result'}},
                    {'type':'content_block_start','index':1,'content_block':{'type':'tool_use','id':'mock-call','name':'fixture_tool','input':{}}},
                    {'type':'content_block_delta','index':1,'delta':{'type':'input_json_delta','partial_json':serialized}},
                    {'type':'message_delta','delta':{'stop_reason':'tool_use'},'usage':usage},{'type':'message_stop'}];suffix=''
        elif path.endswith(':streamGenerateContent'):
            frames=[{'candidates':[{'content':{'parts':[{'text':'Single workspace result'},{'functionCall':{'id':'mock-call','name':'fixture_tool','args':arguments}}]},'finishReason':'STOP'}],
                     'usageMetadata':{'promptTokenCount':7,'candidatesTokenCount':3}}];suffix=''
        elif path.endswith('/interactions'):
            frames=[{'event_type':'step.start','index':0,'step':{'type':'model_output'}},
                    {'event_type':'step.delta','index':0,'delta':{'type':'text','text':'Single workspace result'}},
                    {'event_type':'step.start','index':1,'step':{'type':'function_call','id':'mock-call','name':'fixture_tool','arguments':{}}},
                    {'event_type':'step.delta','index':1,'delta':{'type':'arguments_delta','arguments':serialized[:12]}},
                    {'event_type':'step.delta','index':1,'delta':{'type':'arguments_delta','arguments':serialized[12:]}},
                    {'event_type':'interaction.completed','interaction':{'status':'requires_action','usage':{'total_input_tokens':7,'total_output_tokens':3}}}];suffix=''
        else:self.send_error(404);return
        raw=(''.join('data: '+json.dumps(frame)+'\n\n' for frame in frames)+suffix).encode()
        self.send_response(200);self.send_header('Content-Type','text/event-stream');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)

class WorkspaceModel(unittest.TestCase):
    setUp=fixture.ProviderModelIntegration.setUp
    tearDown=fixture.ProviderModelIntegration.tearDown
    post=fixture.ProviderModelIntegration.post
    setting=fixture.ProviderModelIntegration.setting
    create=fixture.ProviderModelIntegration.create

    def test_five_native_protocols_preserve_tools_messages_options_and_single_call(self):
        self.peer.RequestHandlerClass=ToolPeer
        for protocol in fixture.PROTOCOLS:
            with self.subTest(protocol=protocol):
                provider,_,_=self.create(protocol)
                selection={'providerId':provider,'modelId':'fixture-model','options':{'reasoningLevel':'high'}}
                messages=[{'role':'system','content':'Neutral workspace policy.'},{'role':'user','content':'Original owned question'},
                          {'role':'assistant','content':'Previous response','toolCalls':[{'id':'previous-call','name':'fixture_tool','input':{'project':'prior','path':'../metadata-only'}}]},
                          {'role':'tool','content':'Original owned tool reply','toolCallId':'previous-call','toolName':'fixture_tool','isError':True},
                          {'role':'user','content':'Continue single model request'}]
                schema={'type':'object','properties':{'project':{'type':'string'},'values':{'type':'array','items':{'type':'integer'}}},'required':['project'],'additionalProperties':False}
                count=len(self.peer.calls)
                result=self.post('gloom',{'service':'agent','method':'generateWorkspaceText','executor':'pi','args':[{
                    'workspacePath':str(self.work),'selection':selection,'messages':messages,'querySource':'fixture','maxOutputTokens':2048,
                    'tools':[{'name':'fixture_tool','description':'Return a declaration only.','inputSchema':schema}]}]})
                self.assertEqual(len(self.peer.calls),count+1)
                self.assertEqual(result['text'],'Single workspace result')
                self.assertEqual(result['toolCalls'],[{'id':'mock-call','name':'fixture_tool','input':{'project':'owned','values':[1,2]}}])
                self.assertEqual(result['usage']['inputTokens'],7);self.assertEqual(result['usage']['outputTokens'],3)
                self.assertIn('finishReason',result)
                actual=self.peer.calls[-1]['body'];serialized=json.dumps(actual)
                self.assertIn('previous-call',serialized);self.assertIn('Original owned tool reply',serialized)
                self.assertIn('../metadata-only',serialized)
                self.assertIn('Original owned question',serialized);self.assertIn('Neutral workspace policy.',serialized)
                self.assertIn('additionalProperties',serialized)
                effort,budget=fixture.PROTOCOLS[protocol][2:]
                self.assertEqual(fixture.nested_value(actual,effort),'high');self.assertEqual(fixture.nested_value(actual,budget),2048)
        self.peer.RequestHandlerClass=fixture.ModelPeer
        count=len(self.peer.calls)
        connected=self.post('gloom',{'service':'agent','method':'testModelConnectivity','executor':'pi','args':[{
            'workspacePath':str(self.work),'selection':selection}]})
        self.assertEqual(connected,{'success':True});self.assertEqual(len(self.peer.calls),count+1)
        self.assertIsNone(self.server.native_actors)
        self.assertEqual(self.server.history.call({'op':'list'})['sessions'],[])

if __name__=='__main__':unittest.main()
