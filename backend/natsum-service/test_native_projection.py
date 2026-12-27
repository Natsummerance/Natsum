"""Real owned SQLite fixture and original Zod contracts, with zero model calls."""
import copy
import json
from pathlib import Path
import subprocess
import tempfile
import threading
from types import SimpleNamespace
import unittest
from history import History
from runs import Runs
from native_projection import NativeProjection

ROOT=Path(__file__).resolve().parents[2]
class NativeProjectionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='natsum-projection-');self.addCleanup(self.temp.cleanup)
        root=Path(self.temp.name).resolve();workspace=root/'workspace';workspace.mkdir()
        self.history=History(str(root/'state/history.sqlite'),str(workspace),None);self.addCleanup(self.history.close)
        descriptors={'draft':{'executor':'fixture','createdAt':1000,'selection':{'providerId':'fixture','modelId':'fixture-model'}}}
        self.server=SimpleNamespace(workspace=SimpleNamespace(root=str(workspace)),history=self.history,runs=None,
            native_services=SimpleNamespace(lock=threading.RLock(),sessions=descriptors),modes=SimpleNamespace(lock=threading.RLock(),sessions={}),local_features=None,native_actors=None)
        self.projection=NativeProjection(self.server)
    def test_tool_text_order_matches_utf16_and_recovers_damaged_offsets(self):
        turn=self.append()
        turn.update(answer='先看🔎结果',reasoning='思考复核')
        turn['tools'][0].update(answerOffset=4,reasoningOffset=2)
        rows=self.projection._conversation_rows('session',[turn])
        self.assertEqual([(row['kind'],row.get('text')) for row in rows[2:]],
            [('reasoning','思考'),('assistantText','先看🔎'),('toolCall',None),('reasoning','复核'),('assistantText','结果')])
        self.assertNotIn('entityId',rows[3])
        self.assertEqual(rows[-1]['entityId'],'turn-1')
        messages=self.projection._messages('session',{},[turn])
        parts=messages[-1]['parts']
        self.assertEqual([part['type'] for part in parts],['reasoning','text','tool','reasoning','text'])
        self.assertEqual(len(set(p['partId'] for p in parts)),5)
        turn['tools'][0].update(answerOffset=3,reasoningOffset=-1)
        rows=self.projection._conversation_rows('session',[turn])
        self.assertEqual([r['kind'] for r in rows[2:]],['reasoning','toolCall','assistantText'])
        self.assertEqual(rows[-1]['text'],turn['answer'])

    def test_compaction_keeps_native_outcome_and_position(self):
        turn=self.append()
        turn['compaction']={'status':'success','origin':'auto','afterToolCount':1}
        rows=self.projection._conversation_rows('session',[turn])
        self.assertEqual([r['kind'] for r in rows],
            ['turnHeader','userInput','reasoning','toolCall','timelineMarker','assistantText'])
        self.assertEqual([r['rowId'] for r in rows],list(range(1,len(rows)+1)))
        turn.update(text='/compact',compaction={'status':'noop','origin':'manual'},tools=[],reasoning='',answer='')
        manual=self.projection._conversation_rows('session',[turn])
        self.assertEqual(manual[1]['marker']['status'],'noop')
        self.assertEqual(manual[1]['marker']['origin'],'manual')

    def append(self):
        turn={'id':'turn-1','text':'Neutral fixture','answer':'Fixture result','reasoning':'Fixture reasoning','model':'fixture-model','provider':'fixture','executor':'pi','started':1000,'ended':2000,'state':'completedSuccess','usage':{'prompt_tokens':12,'completion_tokens':4,'total_tokens':16},
            'tools':[{'id':'tool-1','name':'read','summary':'fixture.txt','result':'fixture bytes','started':1200,'ended':1300,'state':'succeeded'}]}
        self.history.call({'op':'append','sessionId':'session','turn':turn,'expectedTurnCount':0})
        return turn
    def validate(self,kind,value):
        command="import {validateProjection} from './backend/natsum-core/src/native-projection.mjs';let text='';for await(const chunk of process.stdin)text+=chunk;const value=validateProjection(JSON.parse(text));process.stdout.write(JSON.stringify({valid:true,count:Array.isArray(value)?value.length:1}));"
        result=subprocess.run(['node','--input-type=module','-e',command],cwd=ROOT,input=json.dumps({'kind':kind,'value':value}),text=True,capture_output=True)
        self.assertEqual(result.returncode,0,result.stderr)
    def test_native_plan_tracks_latest_update_and_scopes_terminal_cards(self):
        turn=self.append()
        turn.update(id='turn-plan',tools=[
            dict(id='todo',name='TodoWrite',state='succeeded',input={'todos':[{'content':'Read','status':'in_progress'}]},started=1100,ended=1300),
            dict(id='exit',name='ExitPlanMode',state='succeeded',input={'plan':'Read the file'},started=1400,ended=1500)])
        self.history.call({'op':'append','sessionId':'session','turn':turn,'expectedTurnCount':1})
        self.assertEqual(self.projection.activity('session')['plan']['items'][0]['status'],'inProgress')
        rows=self.projection.conversation_plans('session')
        self.assertEqual([r['toolCallId'] for r in rows['plans']],['exit'])
        self.assertIn('atSeq',rows)
        self.assertEqual(self.projection.conversation_plans('draft')['plans'],[])
        def packet(t,method,params):
            return {'occurredAt':t,'data':{'frame':{'method':method,'params':params}}}
        updates=[packet(2100,'turn/plan/updated',{'plan':[{'step':'Sketch','status':'completed'}]}),
                 packet(2200,'session/update',{'update':{'sessionUpdate':'plan','entries':[{'content':'Check','status':'pending'}]}})]
        self.assertEqual(self.projection._plan_state('session',[],updates)['items'][0]['content'],'Check')
        updates.append(packet(2300,'session.event',{'event':{'type':'todo/write','data':{'todos':[]}}}))
        self.assertIsNone(self.projection._plan_state('session',[],updates))

    def test_draft_does_not_create_or_write_history(self):
        before=self.history.call({'op':'list'})
        snapshot=self.projection.session_snapshot('draft')
        self.assertEqual(snapshot['session']['createdAt'],1000);self.assertEqual(snapshot['messages'],[])
        self.assertEqual(self.history.call({'op':'list'}),before);self.validate('snapshot',snapshot)
    def test_full_snapshot_messages_title_source_and_original_schema(self):
        self.append();self.history.call({'op':'title','sessionId':'session','title':'Custom fixture title','source':'custom'})
        snapshot=self.projection.session_snapshot('session')
        self.assertEqual(snapshot['session']['titleSource'],'custom');self.assertEqual(snapshot['projection']['totalTokenCount'],16)
        self.assertEqual(snapshot['messages'][1]['parts'][1]['text'],'Fixture result')
        self.validate('snapshot',snapshot);self.validate('message',snapshot['messages']);self.validate('summary',self.projection.session_summaries())
    def test_live_permission_and_background_metadata_only_are_retained(self):
        turn=self.append();turn['state']='running';turn.pop('ended');turn['backgroundActive']=True
        self.server.runs=SimpleNamespace(lock=threading.RLock(),rows={'turn-1':{'sessionId':'session','turn':turn,'done':False,'background_active':True,'sequence':8,
            'frames':[{'kind':'approval','id':'permission-1','name':'read','requestId':'turn-1','callId':'tool-1','summary':'fixture'}]}})
        snapshot=self.projection.session_snapshot('session');summary=self.projection.session_summaries()[0]
        # 启动预热的空草稿（fixture descriptor）不进会话索引：唯一的 summary 就是 session。
        self.assertEqual([row['sessionId'] for row in self.projection.session_summaries()],['session'])
        self.assertEqual(snapshot['session']['status'],'waiting');self.assertEqual(snapshot['runtime']['pendingRequestIds'],['permission-1'])
        self.assertTrue(summary['hasBackgroundWork']);self.assertEqual(summary['pendingInteractionSummary']['permissionCount'],1)
        self.validate('snapshot',snapshot);self.validate('summary',summary)
    def test_canonical_event_time_id_and_cross_executor_cursor(self):
        turn=self.append();runs=Runs(self.server,self.history.filename);self.addCleanup(runs.close)
        for executor in ('pi','codex'):
            job=runs._call('open',workspace=self.server.workspace.root,guiSessionId='session',executor=executor,requestId='fixture-'+executor,turn={**turn,'id':'fixture-'+executor},model={'provider':'fixture','id':'fixture-model'})
            runs._call('frame',jobId=job['jobId'],eventId='event-'+executor,frame={'kind':'text','text':'fixture delta'})
        events=self.projection.session_events('session')
        ids=[row['eventId'] for row in events]
        self.assertIn('event-pi',ids);self.assertIn('event-codex',ids)
        self.assertEqual([row['seq'] for row in events],sorted({row['seq'] for row in events}))
        self.assertTrue(all(row['timestamp']>1000 for row in events));self.validate('event',events)
        self.assertEqual(self.projection.session_events('session',after_seq=events[-1]['seq']),[])
    def test_host_scope_reuses_same_history_db_for_other_workspace_and_body_search(self):
        turn=self.append();other=Path(self.temp.name)/'other-workspace';other.mkdir()
        second=History(self.history.filename,str(other),None);self.addCleanup(second.close)
        second.call({'op':'append','sessionId':'other-session','turn':{**turn,'id':'other-turn','text':'Different title','answer':'Unique crossworkspace body'},'expectedTurnCount':0})
        all_rows=self.projection.list_task_list({'kind':'all','workspaceScopes':'host','sortBy':'updated'})
        # 空草稿不进任务列表：session + other-session。
        self.assertEqual(all_rows['total'],2)
        found=self.projection.list_task_list({'kind':'all','workspaceScopes':'host','sortBy':'updated','search':'crossworkspace'})
        self.assertEqual([row['taskId'] for row in found['items']],['other-session'])
        self.assertIn('crossworkspace',found['items'][0]['searchSnippet'])
        own=self.projection.list_task_list({'kind':'all','workspaceScopes':[{'workspacePath':self.server.workspace.root}],'sortBy':'updated'})
        self.assertEqual(own['total'],1)
    def test_original_task_snapshot_mapper_and_exact_usage_result(self):
        self.append()
        def feature_call(params):
            if params['service']=='project':return {'projects':[],'tasks':[]}
            self.assertEqual((params['service'],params['method']),('nativeProjection','projectTaskSnapshot'))
            command="import {projectTaskSnapshot} from './backend/natsum-core/src/native-projection.mjs';let text='';for await(const chunk of process.stdin)text+=chunk;process.stdout.write(JSON.stringify(projectTaskSnapshot(JSON.parse(text))));"
            result=subprocess.run(['node','--input-type=module','-e',command],cwd=ROOT,input=json.dumps(params['args'][0]),text=True,capture_output=True)
            self.assertEqual(result.returncode,0,result.stderr)
            return json.loads(result.stdout)
        self.server.local_features=SimpleNamespace(call=feature_call)
        snapshot=self.projection.task_snapshot('session')
        self.assertEqual(snapshot['meta']['taskId'],'session');self.assertEqual([row['role'] for row in snapshot['messages']],['user','assistant'])
        self.assertEqual(snapshot['messages'][1]['tools'][0]['toolName'],'read')
        self.validate('taskSnapshot',snapshot)
        usage=self.projection.task_token_usage('session');self.validate('tokenUsage',usage)
        self.assertEqual((usage['inputTokens'],usage['outputTokens'],usage['totalTokens']),(12,4,16))
        self.assertTrue(self.projection.task_usage_diagnostics('session')['unreportedModelRequestCount'])
        marker=self.projection.session_snapshot('session')['messages'][1]['parts'][0]['metadata']
        self.assertIn('reasoning',marker['natsumUnreportedCounters']);self.assertEqual(marker['natsumNativeUsage']['total_tokens'],16)
    def test_conversation_rows_report_kernel_settled_durations(self):
        # turn.usage 的 journal 结算事实 → turnHeader 工时：已工作=模型调用时间（排除工具）。
        base={'id':'turn-1','text':'Fixture input','answer':'Fixture answer','reasoning':'','model':'fixture-model',
              'provider':'fixture','executor':'dsh','started':1000,'ended':2000,'state':'completedSuccess','tools':[],
              'usage':{'prompt_tokens':12,'completion_tokens':4,'total_tokens':16,'model_steps':2,'total_time':3.5,'tool_duration':1.25}}
        header=next(row for row in self.projection._conversation_rows('session',[base]) if row['kind']=='turnHeader')
        self.assertEqual(header['activeMs'],3500)
        self.assertEqual(header['modelDurationMs'],3500)
        self.assertEqual(header['toolDurationMs'],1250)
        # 运行中的轮保留实时时钟：结算前不冻结 activeMs；工时事实本身仍可见。
        running={**base,'state':'running'};running.pop('ended')
        header=next(row for row in self.projection._conversation_rows('session',[running]) if row['kind']=='turnHeader')
        self.assertNotIn('activeMs',header)
        self.assertEqual(header['modelDurationMs'],3500)
        # 无结算事实（旧运行记录/未上报内核）：不编造工时，UI 回退轮尾减轮首。
        plain={**base,'usage':{'prompt_tokens':12,'completion_tokens':4,'total_tokens':16}}
        header=next(row for row in self.projection._conversation_rows('session',[plain]) if row['kind']=='turnHeader')
        self.assertNotIn('activeMs',header);self.assertNotIn('modelDurationMs',header);self.assertNotIn('toolDurationMs',header)
    def test_custom_title_and_active_task_filter(self):
        self.append();self.history.call({'op':'title','sessionId':'session','title':'Custom fixture title','source':'custom'})
        self.validate('sessionsIndex',self.projection.sessions_index_snapshot('fixture-epoch'))
        listing=self.projection.list_task_list({'kind':'all','workspaceScopes':'host','sortBy':'updated'})
        # 空草稿不进任务列表：只剩带自定义标题的 session。
        self.assertEqual(listing['total'],1);self.assertFalse(listing['hasMore'])
        self.assertEqual(listing['items'][0]['taskId'],'session');self.assertEqual(listing['items'][0]['title'],'Custom fixture title')
        self.assertTrue(listing['items'][0]['titleOverridden'])
        self.assertEqual(self.projection.list_task_list({'kind':'all','workspaceScopes':'host','sortBy':'updated','taskIds':[]})['items'],[])
    def test_task_meta_float_history_times_are_original_integer_milliseconds(self):
        turn=self.append();turn.update(id='float-turn',started=1000.125,ended=2000.875)
        self.history.call({'op':'append','sessionId':'float-session','expectedTurnCount':0,'turn':turn})
        meta=next(row for row in self.projection.task_metas() if row['taskId']=='float-session')
        self.assertIs(type(meta['createdAt']),int);self.assertIs(type(meta['updatedAt']),int)
        self.validate('taskMeta',meta)
    def test_partial_aggregate_diagnostics_remain_unknown_even_when_numeric(self):
        turn={'id':'partial','text':'Own fixture','answer':'Own response','reasoning':'','model':'fixture','started':3000,'ended':4000,'state':'completedSuccess',
              'usage':{'prompt_tokens':12,'completion_tokens':4,'total_tokens':16},
              'usageDiagnostics':{'source':'fixture-native-aggregate','scope':'turn','incompleteCounters':['prompt_tokens']}}
        self.history.call({'op':'append','sessionId':'partial-session','expectedTurnCount':0,'turn':turn})
        marker=self.projection.session_snapshot('partial-session')['messages'][1]['parts'][0]['metadata']
        self.assertIn('input',marker['natsumUnreportedCounters']);self.assertEqual(marker['natsumUsageDiagnostics']['scope'],'turn')
        diagnostic=self.projection.task_usage_diagnostics('partial-session')['turns'][0]
        self.assertIn('input',diagnostic['natsumUnreportedCounters']);self.assertEqual(diagnostic['natsumNativeUsage']['prompt_tokens'],12)

    def test_workspace_config_reuses_original_settings_and_physical_frame_builders(self):
        def feature_call(params):
            self.assertEqual(params['method'],'projectWorkspaceConfig')
            command="import {projectWorkspaceConfig,buildWorkspaceConfigFrames} from './backend/natsum-core/src/native-projection.mjs';let text='';for await(const chunk of process.stdin)text+=chunk;const snapshot=projectWorkspaceConfig(JSON.parse(text));const frames=buildWorkspaceConfigFrames({snapshot,subscriptionId:'fixture-config',seq:3,sentAt:1000});if(!frames.length||frames.some(frame=>frame.topic!=='workspace-config/'+snapshot.workspaceId))throw Error('Invalid physical topic');process.stdout.write(JSON.stringify(snapshot));"
            result=subprocess.run(['node','--input-type=module','-e',command],cwd=ROOT,input=json.dumps(params['args'][0]),text=True,capture_output=True)
            self.assertEqual(result.returncode,0,result.stderr);return json.loads(result.stdout)
        self.server.local_features=SimpleNamespace(call=feature_call)
        ref={'providerId':'fixture','modelId':'model'}
        config={'models':[{'ref':ref,'label':'Fixture model','reasoning':{'levels':[{'value':'high','label':'High'}],'defaultLevel':'high'}}],
                'selection':{**ref,'options':{'reasoningLevel':'high'}},'mode':'plan','slashCommands':[{'name':'fixture','description':'Actual fixture command'}]}
        before=self.history.call({'op':'list'})
        snapshot=self.projection.workspace_config_snapshot('fixture-config-epoch',configuration=config)
        self.validate('workspaceConfig',snapshot)
        self.assertEqual(snapshot['config']['configOptions'][0]['currentValue'],'fixture/model$high')
        self.assertEqual(snapshot['config']['slashCommands'],config['slashCommands']);self.assertEqual(self.history.call({'op':'list'}),before)
        self.server.native_services.sessions['draft']['models']=config['models']
        implicit=self.projection.workspace_config_snapshot('fixture-config-epoch')
        self.assertEqual(implicit['config']['configOptions'][0]['currentValue'],'')

    def test_committed_states_map_to_original_turn_terminal_events(self):
        runs=Runs(self.server,self.history.filename);self.addCleanup(runs.close)
        for state in ('completed','cancelled','failed'):
            sid='state-'+state;rid='request-'+state
            turn={'id':rid,'text':'Owned fixture input','answer':'Owned fixture answer','reasoning':'','started':1000,'ended':2000,'state':{'completed':'completedSuccess','cancelled':'completedInterrupted','failed':'failed'}[state],
                  'model':'fixture-model','provider':'fixture','executor':'pi','usage':{'prompt_tokens':12,'completion_tokens':4,'total_tokens':16},'tools':[]}
            if state=='failed':turn['error']='Fixture native failure'
            job=runs._call('open',workspace=self.server.workspace.root,guiSessionId=sid,executor='pi',requestId=rid,turn=turn,model={'provider':'fixture','id':'fixture-model'})
            runs._call('settle',jobId=job['jobId'],state=state,turn=turn,terminalFrame={'kind':'error','message':turn['error']} if state=='failed' else {'kind':'done'})
            events=self.projection.session_events(sid);self.validate('event',events)
            started=next(event for event in events if event['type']=='turn.started')
            ended=next(event for event in events if event['type']==('turn.failed' if state=='failed' else 'turn.completed'))
            self.assertEqual(started['payload']['inputId'],rid);self.assertEqual(started['payload']['input'],turn['text'])
            self.assertGreater(ended['seq'],started['seq']);self.assertGreaterEqual(ended['timestamp'],started['timestamp'])
            if state!='failed':
                self.assertEqual(ended['payload']['response'],turn['answer']);self.assertEqual(ended['payload']['duration'],1000)
                self.assertEqual(ended['payload']['resultType'],'cancelled' if state=='cancelled' else 'success')
                self.assertEqual(ended['payload']['usage']['projectionSource'],'natsum-adapter')

    def test_per_session_native_id_wins_over_a_shared_dsh_actors_active_sibling(self):
        self.server.native_services.sessions['draft'].update(executor='dsh',nativeSessionId='native-child')
        shared=SimpleNamespace(lock=threading.RLock(),native_session_id='native-parent')
        self.server.native_actors=SimpleNamespace(lock=threading.RLock(),actors={(self.server.workspace.root,'draft','dsh','fixture'):shared})
        snapshot=self.projection.session_snapshot('draft')
        self.assertEqual(snapshot['session']['directorySessionId'],'native-child');self.validate('snapshot',snapshot)

    def test_native_imported_view_preserves_assistant_first_empty_user_and_rich_provenance(self):
        self.append();source=self.projection.session_snapshot('session');source['protocol']['name']='ZCode Protocol'
        source['session']['sessionId']='native-import';source['projection']['sessionId']='native-import'
        first=copy.deepcopy(source['messages'][1]);second=copy.deepcopy(source['messages'][0]);empty=copy.deepcopy(second)
        empty['info']['messageId']='native-empty-user';empty['parts'][0].update(messageId='native-empty-user',partId='native-empty-part',text='')
        first['parts'].append({'type':'step-start','partId':'native-step','sessionId':'native-import','messageId':first['info']['messageId']})
        source['messages']=[first,second,empty]
        for message in source['messages']:
            message['info']['sessionId']='native-import'
            for part in message['parts']:
                part['sessionId']='native-import'
                if part['type']=='text':part['metadata']={'migrationSource':'claudeCode'}
        original=copy.deepcopy(source)
        record={'version':1,'source':'claudeCode','nativeSessionId':'native-import','observedAt':2000,'snapshot':source,
                'coveredRequestIds':['fixture-completed-request'],'observedHistoryRevision':7,
                'provenance':{'installedArtifacts':[{'relativePath':'fixture.txt','sha256':'f'*64}]}}
        self.server.native_services.sessions['draft'].update(nativeImported=True,importedHistorySource='claudeCode',nativeSessionId='native-import')
        self.server.native_services.native_snapshot=lambda _sid,with_metadata=False:copy.deepcopy(record if with_metadata else source)
        before=self.history.call({'op':'list'})
        result=self.projection.session_snapshot('draft');self.validate('snapshot',result)
        self.assertEqual([message['info']['role'] for message in result['messages']],['assistant','user','user'])
        self.assertEqual(result['messages'][-1]['parts'][0]['text'],'');self.assertEqual(result['messages'][0]['info']['messageId'],first['info']['messageId'])
        self.assertEqual(result['session']['directorySessionId'],'native-import');self.assertNotIn('model',result['messages'][0]['info'])
        self.assertTrue(result['messages'][0]['parts'][0]['metadata']['natsumModelUnreported'])
        self.assertEqual(self.projection.native_import_metadata('draft')['provenance'],record['provenance'])
        self.assertEqual(source,original);self.assertEqual(self.history.call({'op':'list'}),before)
        self.assertTrue(self.projection.task_usage_diagnostics('draft')['importedHistoryUsageUnreported'])
        rows=[{'rowId':10,'turnId':'native-import-turn','createdAt':1000,'createdAtSeq':1,'entityId':'native-assistant-message','kind':'assistantText','state':'complete','text':'Original row'},
              {'rowId':11,'turnId':'native-empty-turn','createdAt':2000,'createdAtSeq':2,'entityId':'native-empty-user','kind':'userInput','origin':'realUser','text':''}]
        self.server.native_services.native_conversation_rows=lambda _sid:{'rows':rows,'atSeq':2,'atRevision':4,'atLogEpoch':'native-epoch','hasMore':False}
        view=self.projection.native_conversation_view('draft');self.validate('conversationRows',view['rows'])
        self.assertEqual(view['rows'],rows);self.assertEqual(view['coveredRequestIds'],['fixture-completed-request']);self.assertEqual(view['observedHistoryRevision'],7)
        self.assertEqual(view['provenance'],record['provenance']);view['rows'][0]['text']='Changed copy';self.assertEqual(rows[0]['text'],'Original row')

if __name__=='__main__':unittest.main()
