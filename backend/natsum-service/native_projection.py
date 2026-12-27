"""Read-only adapters from the existing Natsum owners to Gloom contracts.

No session is created/resumed, no prompt is sent, and no history is written.
Legacy event cursors are canonical SQLite events.rowid across native executors;
event IDs/times come from that committed envelope, not the reading clock.
"""
import base64
import copy
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
import hashlib
import json
import math
import re
from pathlib import Path
import sqlite3
import time
from urllib.parse import quote
from uuid import uuid4

from omlx import ModelError
from native_history import AUXILIARY_KINDS
from native_interactions import still_pending

PHASES = {'running':'running','completedSuccess':'completedSuccess','completedInterrupted':'completedInterrupted','failed':'error'}
MODES = {'plan','build','edit','yolo','guarded','auto'}
PERMISSION_MODE = {'read-only':'build', 'workspace-write':'guarded', 'danger-full-access':'yolo'}
# Gloom v4 conversation row contracts: canonical turn/tool facts map onto the
# original display rows so every kernel renders the same native tool cards,
# compaction markers and turn/running displays.
ROW_TURN_STATES = {'running':'running','completedSuccess':'completedSuccess','completedInterrupted':'completedInterrupted','failed':'failed'}
ROW_COMPACT_STATES = {'running':'running','completedSuccess':'success','completedInterrupted':'cancelled','failed':'failed'}
ROW_TOOL_STATES = {'running':'running','succeeded':'success','failed':'error','denied':'cancelled','cancelled':'cancelled'}
ROW_TEXT_STATES = {'running':'streaming','failed':'failed','completedInterrupted':'interrupted'}
ROW_SUBAGENT_STATES = {'running':'running','succeeded':'success','failed':'failed','denied':'cancelled','cancelled':'cancelled'}
PLAN_EXIT_NAMES = frozenset({'ExitPlanMode','exit_plan_mode','exit_plan','plan_exit'})
SUBAGENT_NAMES = frozenset({'Agent','Task','subagent','subagent_fork','agent','task','spawn_agent','spawnAgent','delegate_tasks','launch_agent','spawn_subagent'})
CONVERSATION_ROW_WINDOW = 400


def _plan_row(row):
    """The Gloom directory and timeline both read plan text from structured input."""
    if row.get('kind')!='toolCall' or row.get('toolName') not in PLAN_EXIT_NAMES:return row
    value=row.get('input')
    if isinstance(value,str) and value.lstrip().startswith('{'):
        try:
            decoded=json.loads(value)
            if isinstance(decoded,dict):value=decoded
        except (ValueError,RecursionError):
            pass
    return {**row,'toolName':'ExitPlanMode',**({'input':value} if value is not None else {})}


def integer(value, default=0):
    return max(0,int(value)) if isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value) else default


def timestamp(value):
    if isinstance(value,str):
        try:return integer(datetime.fromisoformat(value.replace('Z','+00:00')).timestamp()*1000)
        except ValueError:return 0
    return integer(value)


def duration_ms(value):
    """Kernel-settled seconds (usage.total_time / tool_duration) → integer ms, else None."""
    return integer(value*1000) if isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value) and value>=0 else None


def text_segments(turn, *, legacy_parts=False):
    """Group native text around tools without guessing cuts in older histories."""
    tools=turn.get('tools') or []
    slots=[{} for _ in range(len(tools)+1)]
    for field in ('reasoning','answer'):
        text=turn.get(field) or ''
        if not text:continue
        fallback=0 if legacy_parts or field=='reasoning' else len(tools)
        if not tools or not isinstance(tools[0],dict) or field+'Offset' not in tools[0]:
            slots[fallback][field]=text
            continue
        data=text.encode('utf-16-le','surrogatepass')
        position=0
        try:
            for index,tool in enumerate(tools):
                offset=tool.get(field+'Offset') if isinstance(tool,dict) else None
                if type(offset) is not int or not position<=offset*2<=len(data):raise ValueError
                end=offset*2
                if end>position:slots[index][field]=data[position:end].decode('utf-16-le')
                position=end
            if position<len(data):slots[-1][field]=data[position:].decode('utf-16-le')
        except ValueError:
            # Imported or truncated records can lack offsets, or split a pair.
            for slot in slots:slot.pop(field,None)
            slots[fallback][field]=text
    return slots


class NativeProjection:
    def __init__(self,server):
        self.server=server
        self.workspace=str(server.workspace.root)

    @contextmanager
    def _reader(self):
        history=getattr(self.server,'history',None)
        filename=getattr(history,'filename',None)
        if not filename or not Path(filename).is_file():
            yield None
            return
        connection=sqlite3.connect('file:'+quote(str(Path(filename).resolve()))+'?mode=ro',uri=True,timeout=5)
        connection.row_factory=sqlite3.Row
        connection.execute('PRAGMA query_only=ON')
        try:
            connection.execute('BEGIN')
            yield connection
        finally:connection.close()

    @staticmethod
    def _table(connection,name):
        return connection is not None and connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(name,)).fetchone() is not None

    def _descriptors(self):
        service=getattr(self.server,'native_services',None)
        if service is None:return {}
        with getattr(service,'lock',nullcontext()):
            return {sid:{key:copy.deepcopy(value) for key,value in row.items() if key in {'executor','selection','model','createdAt','closed','parentSessionId','sessionKind','title','titleSource','mode','limits','models','thoughtLevels','traceId','phase','revision','pendingPermissions','cwd','workspacePath','nativeSessionId','nativeDeleted','nativeImported','nativeWorktree','nativeGoalExecutor','importedHistorySource','nativeUpdatedAt','nativeMessageCount'}} for sid,row in getattr(service,'sessions',{}).items() if isinstance(row,dict)}

    def _run_rows(self,sid=None,*,metadata_only=False,with_frames=True):
        runs=getattr(self.server,'runs',None)
        if runs is None:return []
        with runs.lock:
            result=[]
            for row in runs.rows.values():
                if sid is not None and row['sessionId']!=sid:continue
                if metadata_only:
                    turn={key:copy.deepcopy(value) for key,value in row['turn'].items() if key in {'id','model','provider','executor','effort','permission','planActive','modeRevision','started','ended','state','backgroundActive','backgroundTasks','usage','usageDiagnostics'}}
                    if row['turn'].get('answer'):turn['answer']=row['turn']['answer'][:120]
                    if row['turn'].get('text'):turn['text']=row['turn']['text'][:80]
                    frames=[{key:value for key,value in frame.items() if key in {'kind','id','name'}} for frame in row.get('frames',[]) if frame.get('kind') in ('approval','question','approval_end','question_end')]
                else:turn=copy.deepcopy(row['turn']);frames=copy.deepcopy(row.get('frames',[])) if with_frames else []
                result.append({'sessionId':row['sessionId'],'turn':turn,'done':row.get('done',True),
                    'background':bool(row.get('background_active')),'sequence':integer(row.get('sequence')),'frames':frames})
            return result

    def _persisted_plan(self, db, sid, config, metadata):
        # 冷启动不应创建会话。复用当前只读连接读取宿主落盘的开关，
        # 避免“上次初始化时处在计划模式”的描述符在审批结束后重新激活。
        if (not metadata and not config.get('nativeSessionId')) or config.get('nativeImported'):
            return
        restored=None
        if self._table(db,'session_permissions'):
            permission=db.execute("SELECT permission FROM session_permissions WHERE workspace=? AND session_id=?",
                                   (self.workspace,sid)).fetchone()
            if permission:
                restored=PERMISSION_MODE.get(permission[0])
        if self._table(db,'session_objectives'):
            entry=db.execute("SELECT json_extract(state,'$.plan.active'),json_extract(state,'$.planExecutor') FROM session_objectives WHERE workspace=? AND session_id=?",
                             (self.workspace,sid)).fetchone()
            if entry and entry[0] and (entry[1] or config.get('executor')!='pi'):
                config['mode']='plan'
                config['planExecutor']=entry[1]
            elif restored or config.get('mode')=='plan':
                config['mode']=restored or 'build'

    def _thin_facts(self,sid,*,allow_unknown=False):
        config=self._descriptors().get(sid,{})
        if config.get('nativeDeleted'):raise ModelError(404,'session_not_found','会话已永久删除')
        metadata=None;last=None
        with self._reader() as db:
            if self._table(db,'purged_gui_sessions') and db.execute('SELECT 1 FROM purged_gui_sessions WHERE workspace=? AND session_id=?',(self.workspace,sid)).fetchone():
                raise ModelError(404,'session_not_found','会话已删除')
            if self._table(db,'history_sessions'):
                row=db.execute('SELECT session_id,title,created_at,updated_at,turn_count FROM history_sessions WHERE workspace=? AND session_id=?',(self.workspace,sid)).fetchone()
                if row:metadata=dict(row)
                row=db.execute("SELECT json_extract(turn_json,'$.id') AS id,json_extract(turn_json,'$.model') AS model,json_extract(turn_json,'$.provider') AS provider,json_extract(turn_json,'$.executor') AS executor,json_extract(turn_json,'$.effort') AS effort,json_extract(turn_json,'$.state') AS state,json_extract(turn_json,'$.started') AS started,json_extract(turn_json,'$.ended') AS ended,substr(json_extract(turn_json,'$.answer'),1,120) AS answer FROM history_turns WHERE workspace=? AND session_id=? ORDER BY ordinal DESC LIMIT 1",(self.workspace,sid)).fetchone()
                if row:last={key:value for key,value in dict(row).items() if value is not None}
                if metadata and self._table(db,'session_titles'):
                    title=db.execute('SELECT title,source FROM session_titles WHERE workspace=? AND session_id=?',(self.workspace,sid)).fetchone()
                    if title:metadata.update(title=title['title'],titleSource=title['source'])
            self._persisted_plan(db,sid,config,metadata)
        rows=self._run_rows(sid,metadata_only=True)
        for row in rows:
            if last is None or row['turn'].get('started',0)>=last.get('started',0):last=row['turn']
        turns=[last] if last else []
        if metadata is None:
            created=config.get('createdAt') or (last.get('started') if last else None)
            if created is None:
                if allow_unknown and not turns:return config,None,[],rows
                raise ModelError(404,'session_not_found','会话不存在')
            metadata={'session_id':sid,'title':config.get('title') or (last.get('text','')[:80] if last else ''),'created_at':created,'updated_at':created,'turn_count':0}
        if config.get('nativeUpdatedAt') is not None:metadata['updated_at']=max(metadata['updated_at'],timestamp(config['nativeUpdatedAt']))
        if last:metadata['updated_at']=max(metadata['updated_at'],last.get('ended') or last.get('started',0))
        return config,metadata,turns,rows

    def _facts(self,sid,configuration=None,*,with_frames=True):
        if not isinstance(sid,str) or not sid or len(sid)>256:raise ModelError(400,'invalid_session','会话标识无效')
        config={**self._descriptors().get(sid,{}),**(configuration or {})}
        if config.get('nativeDeleted'):raise ModelError(404,'session_not_found','会话已永久删除')
        metadata=None;turns=[];deleted=False
        with self._reader() as db:
            if self._table(db,'purged_gui_sessions'):
                deleted=db.execute('SELECT 1 FROM purged_gui_sessions WHERE workspace=? AND session_id=?',(self.workspace,sid)).fetchone() is not None
            if not deleted and self._table(db,'history_sessions'):
                row=db.execute('SELECT session_id,title,created_at,updated_at,turn_count FROM history_sessions WHERE workspace=? AND session_id=?',(self.workspace,sid)).fetchone()
                if row:metadata=dict(row)
                turns=[json.loads(row['turn_json']) for row in db.execute('SELECT turn_json FROM history_turns WHERE workspace=? AND session_id=? ORDER BY ordinal',(self.workspace,sid))]
                if metadata and self._table(db,'session_titles'):
                    title=db.execute('SELECT title,source FROM session_titles WHERE workspace=? AND session_id=?',(self.workspace,sid)).fetchone()
                    if title:metadata.update(title=title['title'],titleSource=title['source'])
            if not deleted:self._persisted_plan(db,sid,config,metadata)
        if deleted:raise ModelError(404,'session_not_found','会话已删除')
        rows=self._run_rows(sid,with_frames=with_frames)
        by_id={turn['id']:turn for turn in turns}
        for row in rows:by_id[row['turn']['id']]=row['turn']
        turns=sorted(by_id.values(),key=lambda turn:(turn.get('started',0),turn['id']))
        if not metadata and not turns and not config:raise ModelError(404,'session_not_found','会话不存在')
        if metadata is None:
            created=config.get('createdAt') or (turns[0].get('started') if turns else None)
            if created is None:raise ModelError(503,'session_metadata_unavailable','会话缺少已确认的创建时间')
            metadata={'session_id':sid,'title':config.get('title') or (turns[0].get('text','')[:80] if turns else ''),'created_at':created,
                      'updated_at':created,'turn_count':len(turns)}
        if config.get('nativeUpdatedAt') is not None:metadata['updated_at']=max(metadata['updated_at'],timestamp(config['nativeUpdatedAt']))
        if turns:metadata['updated_at']=max(metadata['updated_at'],*(turn.get('ended') or turn.get('started',0) for turn in turns))
        metadata['turn_count']=len(turns)
        return config,metadata,turns,rows

    def _native_id(self,sid,executor=None):
        # DSH parent/child aliases can share one actor. Its active native ID is
        # not the persistent per-GUI-session identity after a sibling resumes.
        descriptor=self._descriptors().get(sid,{})
        value=descriptor.get('nativeSessionId')
        if (not executor or descriptor.get('executor') in (None,executor)) and isinstance(value,str) and value:return value
        manager=getattr(self.server,'native_actors',None)
        if manager is None:return None
        with manager.lock:
            candidates=[actor for key,actor in manager.actors.items() if key[0]==self.workspace and key[1]==sid and (not executor or key[2]==executor)]
        for actor in reversed(candidates):
            if getattr(actor,'dead',None) and actor.dead.is_set():continue
            with actor.lock:
                value=getattr(actor,'native_session_id',None)
                if isinstance(value,str) and value:return value
        return None

    def _mode(self,sid,config,rows=()):
        modes=getattr(self.server,'modes',None)
        state={}
        if modes is not None:
            with modes.lock:state=copy.deepcopy(modes.sessions.get(sid,{}))
        permission=state.get('permissions',{}).get('currentValue')
        mode=config.get('mode')
        # 只读是文件权限，不能借此推断当前在规划。审批受理后应优先使用 Modes
        # 的同一份状态，其他内核也不能继续沿用旧会话描述符中的 plan。
        active=state['plan']['active'] if 'plan' in state else mode=='plan'
        # 自动路由时描述符可能仍指向上一轮的 Pi。当前请求的内核和实际授权
        # 优先；尚未分派时用户新选的计划不能被上一个内核遮住。
        running=next((row['turn'] for row in reversed(rows) if not row['done']
                      and row['turn'].get('permission') in PERMISSION_MODE), None)
        if running:
            return ('plan' if running.get('planActive') else PERMISSION_MODE[running['permission']]),state
        if active:
            selected=state.get('planExecutor') if 'plan' in state else config.get('planExecutor')
            if (selected or config.get('executor')) in ('pi','natsum'):return 'build',state
            return 'plan',state
        if permission in PERMISSION_MODE:
            return PERMISSION_MODE[permission],state
        return (mode if mode in MODES and mode!='plan' else 'build'),state

    @staticmethod
    def _selection(config,turns):
        selected=config.get('selection') or config.get('model')
        if isinstance(selected,dict) and isinstance(selected.get('providerId'),str) and isinstance(selected.get('modelId'),str):return copy.deepcopy(selected)
        if turns:
            last=turns[-1]
            if last.get('provider') and last.get('model'):
                value={'providerId':last['provider'],'modelId':last['model']}
                if last.get('effort'):value['options']={'reasoningLevel':last['effort']}
                return value
        return None

    def _pending(self,rows):
        pending={}
        for row in rows:
            if row['done'] and not row['background']:continue
            for frame in row['frames']:
                kind=frame.get('kind')
                rid=row['turn']['id']
                if kind in ('approval','question'):pending[(rid,kind,frame['id'])]={**frame,'requestId':rid}
                elif kind in ('approval_end','question_end'):pending.pop((rid,kind.removesuffix('_end'),frame['id']),None)
        return [frame for frame in pending.values() if still_pending(self.server,frame)]

    def _summary(self,sid,config,meta,turns,rows):
        pending=self._pending(rows)
        latest=turns[-1] if turns else {}
        phase=config.get('phase') if config.get('phase') in {'draft','prewarming','running','completedSuccess','completedInterrupted','error'} else PHASES.get(latest.get('state'),'draft')
        if any(not row['done'] for row in rows):phase='running'
        result={'sessionId':sid,'workspaceId':self.workspace,'title':meta['title'],'phase':phase,
                'sessionEnded':bool(config.get('closed',False)),'hasBackgroundWork':any(row['background'] for row in rows) or any(turn.get('backgroundActive') for turn in turns),
                'lastActivityAt':timestamp(meta['updated_at']),'createdAt':timestamp(meta['created_at'])}
        source=meta.get('titleSource') or config.get('titleSource')
        if source in ('default','generated','custom'):result['titleSource']=source
        if config.get('parentSessionId'):result['parentSessionId']=config['parentSessionId']
        outcomes={'completedSuccess':'completed','completedInterrupted':'interrupted','failed':'error'}
        if latest.get('state') in outcomes:result['lastOutcome']=outcomes[latest['state']]
        if latest.get('answer'):result['lastAssistantPreview']=latest['answer'][:120]
        if pending:
            first=pending[0];kind='permission' if first['kind']=='approval' else 'userInput'
            result['pendingInteraction']={'interactionId':first['id'],'kind':kind}
            if first.get('name'):result['pendingInteraction']['toolName']=first['name']
            result['pendingInteractionSummary']={'permissionCount':sum(frame['kind']=='approval' for frame in pending),'userInputCount':sum(frame['kind']=='question' for frame in pending)}
        return result

    def session_ids(self):
        descriptors=self._descriptors()
        deleted={sid for sid,value in descriptors.items() if value.get('nativeDeleted')}
        ids=(set(descriptors)|{row['sessionId'] for row in self._run_rows(metadata_only=True)})-deleted
        with self._reader() as db:
            if self._table(db,'history_sessions'):
                ids.update(row['session_id'] for row in db.execute('SELECT session_id FROM history_sessions WHERE workspace=?',(self.workspace,)))
            if self._table(db,'purged_gui_sessions'):
                ids.difference_update(row['session_id'] for row in db.execute('SELECT session_id FROM purged_gui_sessions WHERE workspace=?',(self.workspace,)))
        return sorted(ids-deleted)

    def sessions_index_snapshot(self,epoch,seq=None):
        if not isinstance(epoch,str) or not epoch:raise ModelError(400,'invalid_epoch','列表日志代际无效')
        return {'protocolVersion':1,'workspaceId':self.workspace,'logEpoch':epoch,'sessions':self.session_summaries()}

    def workspace_config_snapshot(self,epoch,*,configuration=None):
        if not isinstance(epoch,str) or not epoch:raise ModelError(400,'invalid_epoch','配置日志代际无效')
        # Catalog hints are metadata already read by the native owner. A
        # session's current choice is not silently promoted to workspace default.
        config=copy.deepcopy(configuration or {})
        if configuration is None:
            models={}
            for descriptor in self._descriptors().values():
                for model in descriptor.get('models',[]):
                    ref=model.get('ref',{})
                    if ref.get('providerId') and ref.get('modelId'):models[(ref['providerId'],ref['modelId'])]=copy.deepcopy(model)
            config['models']=list(models.values())
        selected=self._selection(config,[])
        thought=(selected or {}).get('options',{}).get('reasoningLevel')
        levels=copy.deepcopy(config.get('thoughtLevels',[]))
        if not levels and selected:
            chosen=next((model for model in config.get('models',[]) if model.get('ref')=={key:selected[key] for key in ('providerId','modelId')}),{})
            levels=copy.deepcopy(chosen.get('reasoning',{}).get('levels',[]))
        settings={'model':{'available':copy.deepcopy(config.get('models',[])),**({'current':selected} if selected else {})},
                  'thoughtLevel':{'enabled':bool(levels or thought),'available':levels,**({'current':thought} if thought else {})},
                  'mode':{'current':config.get('mode','guarded')}}
        features=getattr(self.server,'local_features',None)
        if features is None:raise ModelError(503,'workspace_config_projection_unavailable','原工作区配置投影服务尚未连接')
        return features.call({'service':'nativeProjection','method':'projectWorkspaceConfig','args':[{'workspaceId':self.workspace,'epoch':epoch,'settings':settings,'slashCommands':copy.deepcopy(config.get('slashCommands',[]))}]})

    @staticmethod
    def _conversation_interactions(pending):
        created=int(time.time()*1000)
        result=[]
        for frame in pending:
            if frame['kind']=='approval':
                result.append({'interactionId':frame['id'],'kind':'permission','anchorRowId':None,'createdAt':created,
                    'payload':{'kind':'permission','toolCallId':str(frame.get('callId') or frame['id']),'toolName':frame.get('name') or 'tool',
                        'summary':frame.get('summary') or '','detail':frame.get('preview') or '','freeText':False,
                        'options':[{'optionId':'allow','label':'允许','kind':'allowOnce'},{'optionId':'deny','label':'拒绝','kind':'deny'}]}})
            else:
                questions=[question for question in (frame.get('questions') or []) if isinstance(question,dict)]
                result.append({'interactionId':frame['id'],'kind':'userInput','anchorRowId':None,'createdAt':created,
                    'payload':{'kind':'userInput','prompt':questions[0].get('question','') if questions else '',
                        'freeText':any(question.get('allowFreeText',not question.get('options')) for question in questions) if questions else True,
                        'questions':[{'question':question.get('question',''),
                            'options':[{'optionId':option['id'],'label':option['label']} for option in question.get('options') or [] if isinstance(option,dict) and option.get('id')],
                            'multiSelect':bool(question.get('multiple'))} for question in questions] or None,
                        'currentQuestionIndex':0}})
        return result

    def _conversation_rows(self,sid,turns):
        """Canonical turns/tools/compaction -> original display rows, all kernels alike."""
        result=[];row_id=0
        def next_id():
            nonlocal row_id
            row_id+=1
            return row_id
        for turn in turns:
            identifier=turn['id'];started=timestamp(turn.get('started'))
            ended=timestamp(turn.get('ended')) if turn.get('ended') is not None else None
            state=turn.get('state');turn_state=ROW_TURN_STATES.get(state,'completedSuccess')
            current=next_id()
            header={'rowId':current,'turnId':identifier,'kind':'turnHeader','origin':'userInput','executionKind':'agent',
                    'state':turn_state,'startedAt':started,'createdAt':started,'createdAtSeq':current}
            step=turn.get('workflowStep')
            launch=step.get('launch') if isinstance(step,dict) else None
            if launch:header.update(origin='workflowLaunch',workflowLaunch=launch)
            background=turn.get('origin')=='backgroundResult'
            if background:
                header['origin']='backgroundResult'
                if turn.get('originMeta'):header['originMeta']=copy.deepcopy(turn['originMeta'])
            if ended is not None:header['endedAt']=ended
            usage=turn.get('usage')
            # 已工作口径与 DSH 统计一致：模型调用时间累计（排除工具执行）。内核未报
            # 事实时 UI 回退轮尾减轮首；运行中仍走实时时钟，终态才冻结为模型工时。
            if isinstance(usage,dict):
                model_ms=duration_ms(usage.get('total_time'))
                tool_ms=duration_ms(usage.get('tool_duration'))
                if model_ms is not None:
                    header['modelDurationMs']=model_ms
                    if turn_state!='running':header['activeMs']=model_ms
                if tool_ms is not None:header['toolDurationMs']=tool_ms
            from native_details import file_summary
            changes=file_summary(turn)
            if changes['files']:
                header['fileChanges']={k:changes[k] for k in ('files','additions','deletions')}
                header['entityId']=identifier
            result.append(header)
            text=turn.get('text') or ''
            from queue_commands import compact_input
            manual=not background and turn.get('origin')!='subagent' and bool(compact_input(turn,text))
            compact=turn.get('compaction') or {}
            tools=turn.get('tools') or []
            compact_at=min(integer(compact.get('afterToolCount')),len(tools))
            def add_compaction():
                current=next_id()
                result.append({'rowId':current,'turnId':identifier,'kind':'timelineMarker','createdAt':started,'createdAtSeq':current,
                    'marker':{'type':'compact','origin':'manual' if manual else compact.get('origin','auto'),
                              'status':compact.get('status') or ROW_COMPACT_STATES.get(state,'success'),
                              **{key:compact[key] for key in ('tokensBefore','tokensAfter') if key in compact}}})
            if text and not manual and not background:
                current=next_id()
                from runs import queue_attachment_refs
                files=queue_attachment_refs(turn.get('textAttachments') or [])
                result.append({'rowId':current,'turnId':identifier,'kind':'userInput','origin':'workflowLaunch' if launch else 'realUser','text':text,
                    'sourceCommandId':turn.get('sourceCommandId') or identifier,
                    **({'inputKind':'sendGoalCommand'} if turn.get('inputKind')=='sendGoalCommand' else {}),
                    **{name:copy.deepcopy(turn[name]) for name in ('inputOrigin','conversationQuotes') if name in turn},
                    **({'source':copy.deepcopy(turn['source'])} if turn.get('source') else {}),
                    **({'workflowLaunch':launch} if launch else {}),
                    **({'attachments':files} if files else {}),'createdAt':started,'createdAtSeq':current})
            # 先投影本轮输入，再按真实工具进度插入压缩事件，保持行号单调。
            if (manual or compact) and not compact_at:add_compaction()
            segments=text_segments(turn)
            def add_text(position):
                final=position==len(tools)
                for field,content in segments[position].items():
                    current=next_id()
                    kind='assistantText' if field=='answer' else 'reasoning'
                    streaming='streaming' if state=='running' and not segments[position].get('answer') else 'complete'
                    status=ROW_TEXT_STATES.get(state,'complete') if field=='answer' else streaming
                    entry={'rowId':current,'turnId':identifier,'kind':kind,'text':content,
                        'state':status if final else 'complete','createdAt':started,'createdAtSeq':current}
                    if field=='answer':
                        if final:entry['entityId']=identifier
                        if turn.get('model'):entry['model']=turn['model']
                    result.append(entry)
            for index,tool in enumerate(tools,1):
                add_text(index-1)
                if (not isinstance(tool,dict) or not tool.get('id')
                        or tool.get('name') in PLAN_EXIT_NAMES and
                            (tool.get('parentToolUseId') or tool.get('parentAgentId') or tool.get('childSessionId'))):
                    # Child plans are still visible inside their own native child timeline.
                    if index==compact_at:add_compaction()
                    continue
                status=ROW_TOOL_STATES.get(tool.get('state'),'pendingApproval')
                begin=timestamp(tool.get('started',started))
                tool_end=tool.get('ended')
                finish=timestamp(tool_end) if tool_end is not None else (ended if status in ('success','error','cancelled') else None)
                current=next_id()
                entry={'rowId':current,'turnId':identifier,'kind':'toolCall','toolCallId':str(tool['id']),
                    'toolName':tool.get('name') or 'tool','status':status,
                    'inputText':str(tool.get('summary') or '') or json.dumps(tool.get('input') or {},ensure_ascii=False)[:2000],
                    'startedAt':begin,'createdAt':begin,'createdAtSeq':current}
                if tool.get('input') is not None:entry['input']=copy.deepcopy(tool['input'])
                if status=='success':entry['output']={'text':str(tool.get('result') if tool.get('result') is not None else '')[:20000]}
                if status=='error':entry['error']={'code':'tool_failed','message':str(tool.get('result') or tool.get('state') or 'tool failed')[:4000]}
                if finish is not None:entry['endedAt']=finish
                result.append(_plan_row(entry))
                if str(tool.get('name') or '') in SUBAGENT_NAMES:
                    current=next_id()
                    sub_entry={'rowId':current,'turnId':identifier,'kind':'subagent',
                        'parentToolCallId':str(tool['id']),'subagentType':self._subagent_type(tool),
                        'status':ROW_SUBAGENT_STATES.get(tool.get('state'),'running'),
                        'summaryText':self._subagent_summary(tool),
                        'startedAt':begin,'createdAt':begin,'createdAtSeq':current}
                    child=self._subagent_child_id(tool)
                    if child:sub_entry['childSessionId']=child
                    if finish is not None:sub_entry['endedAt']=finish
                    result.append(sub_entry)
                if index==compact_at:add_compaction()
            add_text(len(tools))
        return result

    @staticmethod
    def _subagent_type(tool):
        payload=tool.get('input') if isinstance(tool.get('input'),dict) else {}
        return str(tool.get('role') or payload.get('subagent_type') or payload.get('role') or 'assistant')[:100] or 'assistant'

    @staticmethod
    def _subagent_summary(tool):
        payload=tool.get('input') if isinstance(tool.get('input'),dict) else {}
        return str(payload.get('description') or payload.get('task') or tool.get('summary') or '')[:400]

    @staticmethod
    def _subagent_child_id(tool):
        if tool.get('executor') in ('claude','codex','opencode','loop'):
            # These adapters publish a verified native identity separately.
            # Neither an argument nor a quoted agent-* in a report is a child.
            value=tool.get('childSessionId')
            return value if isinstance(value,str) and 0<len(value)<=256 and value!=tool.get('id') else None
        payload=tool.get('input') if isinstance(tool.get('input'),dict) else {}
        for source in (tool,payload):
            for key in ('childSessionId','child_session_id','sessionId','agentId','childAgentId'):
                value=source.get(key)
                if isinstance(value,str) and value:
                    return value[:200]
        result=tool.get('result')
        if isinstance(result,str):
            match=re.search(r'(ses_[0-9a-fA-F-]{8,}|agent-[0-9a-zA-Z_-]{1,64})',result)
            if match:return match.group(1)[:200]
        return None

    def _subagent_entries(self,turns):
        running=[];ended=[];children={}
        for turn in turns:
            # Workflow role identities belong to the native workflow inspector.
            # A real spawned child remains a separately controllable agent.
            for tool in turn.get('tools') or []:
                if not isinstance(tool,dict) or str(tool.get('name') or '') not in SUBAGENT_NAMES:continue
                # tool/call precedes the kernel's child identity. Keep the
                # live tool card, but never offer its call id as a session.
                child=self._subagent_child_id(tool)
                if not child:continue
                # 同一子会话恢复后仍沿用原生 ID。旧轮次不得重复出现在已结束页。
                children[child]=(turn,tool)
        for child,(turn,tool) in children.items():
            base={'childSessionId':child,'toolCallId':str(tool.get('id') or ''),
                  'subagentType':self._subagent_type(tool),'title':self._subagent_summary(tool) or '子任务',
                  'startedAt':timestamp(tool.get('started'))}
            state=tool.get('state')
            ended_at=timestamp(tool.get('ended') or turn.get('ended') or turn.get('started'))
            if state=='succeeded':
                ended.append({**base,'status':'success','endedAt':ended_at})
            elif state in ('failed','denied','cancelled'):
                ended.append({**base,'status':'failed' if state=='failed' else 'cancelled','endedAt':ended_at})
            else:
                # 只有适配器从原生运行态取得的标识能用于停止。输入参数、
                # 工具文本和已结束轮次中的历史卡片均不能授予控制权。
                control=tool.get('stopControl')
                if ((turn.get('state')=='running' or turn.get('backgroundActive') is True)
                    and isinstance(control,dict) and control.get('taskId')==tool.get('childSessionId')
                    and all(isinstance(control.get(k),str) and control[k] for k in ('taskId','executionId'))):
                    base['stopControl']={k:control[k] for k in ('taskId','executionId')}
                running.append({**base,'status':'running'})
        running.sort(key=lambda row:(row['startedAt'],row['childSessionId']),reverse=True)
        ended.sort(key=lambda row:(row['endedAt'],row['childSessionId']),reverse=True)
        return running,ended,list(children)

    def list_session_subagents(self,sid,ended_limit=20,ended_cursor=None):
        _config,_meta,turns,_rows=self._facts(sid)
        running,ended,child_ids=self._subagent_entries(turns)
        limit=min(100,max(1,integer(ended_limit,20)))
        start=0
        if isinstance(ended_cursor,str) and 0<len(ended_cursor)<=2048:
            # 与 Gloom / ZCode paginateEndedSubagents 使用相同的键和 base64url。
            try:
                cursor=json.loads(base64.urlsafe_b64decode(ended_cursor+'='*(-len(ended_cursor)%4)))
                if (isinstance(cursor,dict) and isinstance(cursor.get('childSessionId'),str)
                        and cursor['childSessionId'] and type(cursor.get('endedAt')) in (int,float)):
                    anchor=(cursor['endedAt'],cursor['childSessionId'])
                    start=next((i for i,row in enumerate(ended)
                                if (row['endedAt'],row['childSessionId'])<anchor),len(ended))
            except (TypeError,ValueError):pass
        page=ended[start:start+limit];continuation={}
        if page and start+len(page)<len(ended):
            key={name:page[-1][name] for name in ('childSessionId','endedAt')}
            raw=json.dumps(key,ensure_ascii=False,separators=(',',':')).encode()
            continuation={'nextCursor':base64.urlsafe_b64encode(raw).rstrip(b'=').decode()}
        return {'revision':1,'childSessionIds':child_ids,'running':running,
                'ended':{'total':len(ended),'items':page,**continuation}}

    def _subagents_projection_state(self,turns):
        running,ended,child_ids=self._subagent_entries(turns)
        return {'revision':1,'childSessionIds':child_ids,'running':running,
                'endedTotal':len(ended),'ended':ended[:20]}

    WORKFLOW_RUN_STOP_STATUSES = {'completed': 'completed', 'cancelled': 'stopped', 'error': 'errored', 'failed': 'errored'}

    def _workflow_runs_state(self, sid, turns=None):
        """DSH tool-workflow session events -> native workflowRuns projection.

        The events table is the sole source: runner.mjs forwards every SDK session
        notification raw, so tool-workflow/run-start|agent-start|agent-end|run-end
        arrive as session.event frames without any bridge change.
        """
        runs = {}
        order = []
        tool_frames = []
        for row in self._event_rows(sid):
            try:
                _frame = json.loads(row['event_json']).get('data', {}).get('frame') or {}
            except (ValueError, TypeError):
                _frame = {}
            if _frame.get('kind') == 'tool' and _frame.get('name') == 'workflow':
                _result = _frame.get('result')
                tool_frames.append((str(_frame.get('id') or ''), _result if isinstance(_result, str) else ''))
        for row in self._event_rows(sid):
            try:
                frame = json.loads(row['event_json']).get('data', {}).get('frame') or {}
            except (ValueError, TypeError):
                continue
            if frame.get('kind') != 'native' or frame.get('method') != 'session.event':
                continue
            event = (frame.get('params') or {}).get('event') or {}
            etype = str(event.get('type') or '')
            if not etype.startswith('tool-workflow/'):
                continue
            data = event.get('data') if isinstance(event.get('data'), dict) else {}
            run_id = str(data.get('runId') or '')[:128]
            if not run_id:
                continue
            if etype == 'tool-workflow/run-start':
                if run_id not in runs:
                    name = str(data.get('name') or '')[:128]
                    run = {'runId': run_id, 'name': name, 'status': 'running', 'lastEventSequence': 0,
                           'usage': {'spentTokens': 0, 'nodesUsed': 0}, 'actors': [], 'nodes': []}
                    # 工具卡 → 详情页联接键：run-start 不携带 toolCallId，用 workflow
                    # 工具结果里的 run 名字回连发起它的工具行。
                    if name:
                        # 结果串是 JSON 编码文本，run 名字在其中的引号被转义；
                        # 用名字本身回连（工作流名足够特异，不会误配）。
                        tool_call_id = next((tid for tid, text in tool_frames if name in text), None)
                        if tool_call_id:
                            run['toolCallId'] = tool_call_id[:128]
                    runs[run_id] = run
                    order.append(run_id)
                continue
            run = runs.get(run_id)
            if run is None:
                continue
            event_seq = integer(event.get('seq'), 0)
            if event_seq > integer(run.get('lastEventSequence'), 0):
                run['lastEventSequence'] = event_seq
            seq = integer(data.get('seq'), 0)
            site = 'dwf-dsh:%d' % seq
            if etype == 'tool-workflow/agent-start':
                label = str(data.get('label') or 'agent-%d' % seq)[:128]
                child = str(data.get('childId') or '')[:256]
                run['nodes'] = [n for n in run['nodes'] if not (n.get('siteId') == site and n.get('ordinal') == seq)]
                run['nodes'].append({'siteId': site, 'ordinal': seq, 'kind': 'ask', 'phase': 'executing',
                                     'actorSiteId': site, 'actorOrdinal': seq, 'instructionsHead': label[:240]})
                actor = {'siteId': site, 'ordinal': seq, 'name': label, 'status': 'running'}
                if child:
                    actor['sessionId'] = child
                run['actors'] = [a for a in run['actors'] if not (a.get('siteId') == site and a.get('ordinal') == seq)]
                run['actors'].append(actor)
                run['usage']['nodesUsed'] = len(run['nodes'])
            elif etype == 'tool-workflow/agent-end':
                outcome = str(data.get('outcome') or '')
                node_outcome = {'completed': 'ok', 'cancelled': 'cancelled', 'failed': 'failed'}.get(outcome)
                run['nodes'] = [n for n in run['nodes'] if not (n.get('siteId') == site and n.get('ordinal') == seq)]
                node = {'siteId': site, 'ordinal': seq, 'kind': 'ask', 'phase': 'settled',
                        'actorSiteId': site, 'actorOrdinal': seq}
                if node_outcome:
                    node['outcome'] = node_outcome
                run['nodes'].append(node)
                prior = next((a for a in run['actors'] if a.get('siteId') == site and a.get('ordinal') == seq), None)
                run['actors'] = [a for a in run['actors'] if not (a.get('siteId') == site and a.get('ordinal') == seq)]
                run['actors'].append({'siteId': site, 'ordinal': seq,
                                      'name': (prior or {}).get('name') or 'agent-%d' % seq, 'status': 'completed'})
            elif etype == 'tool-workflow/run-end':
                stop = str(data.get('stopReason') or '')
                run['status'] = self.WORKFLOW_RUN_STOP_STATUSES.get(stop, 'stopped' if stop else 'completed')
                if run['status'] == 'stopped':
                    run['stopReason'] = stop if stop in ('user', 'model', 'provider', 'interrupted', 'superseded') else 'interrupted'
                for node in run['nodes']:
                    if node.get('phase') != 'settled':
                        node['phase'] = 'settled'
                        node.setdefault('outcome', 'cancelled')
                for actor in run['actors']:
                    if actor.get('status') != 'completed':
                        actor['status'] = 'completed'
        from native_details import step_runs
        if turns is None:
            try:turns=self._facts(sid)[2]
            except ModelError as exc:
                if exc.code!='session_not_found':raise
                # A leftover sidecar cannot revive a purged session.
                return None
        from saved_workflows import journal,summaries,recoverable,session_journals
        saved_owner=getattr(self.server,'runs',None)
        # A Gloom DWF can operate entirely on files and artifacts. Its journal,
        # including the period before the first ask, is still a real run.
        persisted={row['runId']:row for row in session_journals(saved_owner,sid)}
        steps={run['runId']:run for run in step_runs(turns)}
        for key,saved in persisted.items():
            steps.setdefault(key,dict(runId=key,name=saved['name'],lastEventSequence=0,
                usage={'spentTokens':0,'nodesUsed':0},actors=[],nodes=[]))
        for run in steps.values():
            saved=persisted.get(run['runId']) or journal(saved_owner,run['runId'],sid)
            if saved:
                run.update(status=saved['status'],toolCallId=saved['toolCallId'],concurrencyCeiling=1)
                if saved['artifacts']:run['artifacts']=summaries(saved)
                for field in ('stopReason','supersededBy','resumedFrom','subagentModel','error'):
                    if saved.get(field):run[field]=saved[field]
                if recoverable(saved_owner,saved):run['resumable']=True
                limit=saved.get('maxConcurrency',1)
                if limit!=1:run['concurrency']=dict(cap=limit,ceiling=limit,limit=limit)
                # Resuming a stopped ask replaces the same native site instance
                # on the graph. Both physical attempts stay in the conversation.
                projected={(n['siteId'],n['ordinal']):n for n in run['nodes']}
                graph=list((saved.get('graph') or {}).values())
                if graph:
                    for node in graph:
                        previous=projected.get((node['siteId'],node['ordinal']),{})
                        if previous.get('instructionsHead') and 'instructionsHead' not in node:
                            node['instructionsHead']=previous['instructionsHead']
                    run['nodes']=graph
                else:run['nodes']=list(projected.values())
                run['usage'].update(nodesUsed=len(run['nodes']),spentTokens=saved['spentTokens'])
                run['lastEventSequence']=max(run['lastEventSequence'],saved.get('lastEventSequence',0))
            if run['runId'] not in runs:
                runs[run['runId']]=run
                order.append(run['runId'])
        kept = order[-8:]
        if not kept:
            return None
        return {'runs': [runs[key] for key in kept], 'revision': max(len(kept),sum(runs[key]['lastEventSequence'] for key in kept))}

    @staticmethod
    def _progress_turns(turns):
        # The journal keeps replaced versions. Until the replacement commits,
        # history and the live run may also both contain the previous head.
        replaced={t['replacesTurnId'] for t in turns if t.get('replacesTurnId')}
        return [t for t in turns if t.get('id') not in replaced] if replaced else turns

    def _progress_frames(self,sid,turns=None):
        # 状态栏只需要计划和目标事件，避免每次更新重读完整模型输出和工具结果。
        if turns is None:turns=self._facts(sid,with_frames=False)[2]
        ids=[turn['id'] for turn in self._progress_turns(turns) if turn.get('id')]
        if not ids:return []
        with self._reader() as db:
            if not self._table(db,'events'):return []
            rows=db.execute("""SELECT e.event_json FROM events e JOIN jobs j ON j.job_id=e.job_id
                JOIN sessions s ON s.session_id=e.session_id
                WHERE s.workspace=? AND json_extract(j.request_json,'$.guiSessionId')=?
                AND json_extract(j.request_json,'$.initialTurn.id') IN (SELECT value FROM json_each(?))
                AND (json_extract(e.event_json,'$.data.frame.method')='turn/plan/updated'
                  OR json_extract(e.event_json,'$.data.frame.params.update.sessionUpdate')='plan'
                  OR json_extract(e.event_json,'$.data.frame.params.event.type') IN ('todo/write','goal/change'))
                ORDER BY e.rowid""",(self.workspace,sid,json.dumps(ids)))
            return [json.loads(row[0]) for row in rows]

    @staticmethod
    def _plan_items(items):
        statuses={'inprogress':'inProgress','in_progress':'inProgress','running':'inProgress',
                  'done':'completed','completed':'completed','complete':'completed'}
        result=[]
        for i,item in enumerate(items):
            if not isinstance(item,dict):continue
            text=item.get('content') or item.get('step') or item.get('text') or item.get('title')
            if not isinstance(text,str) or not text.strip():continue
            result.append({'id':str(item.get('id') or i),'content':text[:4000],
                           'status':statuses.get(str(item.get('status')).lower(),'pending')})
        return result

    def _plan_state(self,sid,turns=None,events=None):
        latest=None
        def update(items,at):
            nonlocal latest
            if isinstance(items,list) and (latest is None or latest['updatedAt']<=at):
                latest={'items':self._plan_items(items),'updatedAt':at}
        if turns is None:turns=self._facts(sid)[2]
        for turn in self._progress_turns(turns):
            for tool in turn.get('tools') or []:
                if str(tool.get('name','')).lower() not in ('todowrite','todo_write','update_plan','write_todos'):continue
                raw=tool.get('input')
                if isinstance(raw,dict) and tool.get('state')=='succeeded':
                    update(raw.get('todos',raw.get('plan')),timestamp(tool.get('ended') or turn.get('ended') or turn.get('started')))
        for packet in self._progress_frames(sid,turns) if events is None else events:
            frame=packet.get('data',{}).get('frame') or {}
            params=frame.get('params') or {}
            event=params.get('event') or {}
            at=timestamp(packet.get('occurredAt') or event.get('time'))
            if frame.get('method')=='turn/plan/updated':update(params.get('plan'),at)
            elif (params.get('update') or {}).get('sessionUpdate')=='plan':update(params['update'].get('entries'),at)
            elif event.get('type')=='todo/write':update((event.get('data') or {}).get('todos'),at)
        return latest if latest and latest['items'] else None

    def activity(self,sid):
        config,_,turns,rows=self._facts(sid)
        events=self._progress_frames(sid,turns)
        goal_owner=config.get('nativeGoalExecutor')
        # A parent workflow is not the owner of its roles' DSH sessions.
        # A saved native_session event remains valid after the actor exits.
        dsh_bound=bool(self._native_id(sid,'dsh')) or any(
            row['turn'].get('executor')=='dsh' and not row['turn'].get('workflowStep')
            and any(event.get('kind')=='native_session' and event.get('sessionId') for event in row['frames'])
            for row in rows)
        return {'sessionId':sid,'plan':self._plan_state(sid,turns,events),'dshSessionBound':dsh_bound,
                **({'goalOwner':goal_owner} if goal_owner and goal_owner==config.get('executor') else {}),
                'subagents':self._subagents_projection_state(turns),
                'nativeGoal':self._dsh_goal_state(sid,events)}

    def _dsh_goal_state(self, sid, events=None):
        """Fold DSH goal/change events when the host modes service holds no goal.

        The model-facing goal tool writes durable goal/change session events; the
        plus-menu goal lives in modes state and wins when present.
        """
        state = None
        for packet in self._progress_frames(sid) if events is None else events:
            frame=packet.get('data',{}).get('frame') or {}
            if frame.get('kind') != 'native' or frame.get('method') != 'session.event':
                continue
            event = (frame.get('params') or {}).get('event') or {}
            if str(event.get('type') or '') != 'goal/change':
                continue
            data = event.get('data') if isinstance(event.get('data'), dict) else {}
            operation = str(data.get('operation') or data.get('op') or '')
            # DSH 的自动轮次可能只留下终态事件，完整目标在 data.goal 中。
            goal=data.get('goal')
            if isinstance(goal,dict) and goal.get('objective') and operation!='clear':
                phase=goal.get('phase')
                state={'targetId':str(goal.get('id') or ''),'objective':goal['objective'],
                       'status':{'complete':'verified','blocked':'paused','paused':'paused'}.get(phase,'active'),
                       'iteration':max(1,integer(data.get('roundsStarted'),1)),
                       'iterations':[],'verifications':[]}
                continue
            objective = str(data.get('objective') or '')
            revision = integer(data.get('revision'), 0) or ((state or {}).get('iteration', 0) + 1)
            if operation == 'create':
                state = {'objective': objective, 'status': 'active', 'iteration': revision, 'targetId':str(data.get('id') or data.get('goalId') or ''),
                         'verifications': [], 'iterations': []}
            elif operation == 'edit' and state is not None:
                state = {**state, 'objective': objective or state['objective'], 'iteration': revision}
            elif operation == 'pause' and state is not None:
                state = {**state, 'status': 'paused'}
            elif operation == 'resume' and state is not None:
                state = {**state, 'status': 'active'}
            elif operation == 'complete' and state is not None:
                state = {**state, 'status': 'verified'}
            elif operation == 'block' and state is not None:
                state = {**state, 'status': 'paused'}
            elif operation == 'clear':
                state = None
        if not state or not state.get('objective'):
            return None
        return state

    def _goal_state(self,sid,events=None):
        modes=getattr(self.server,'modes',None)
        if modes is None:return None
        with modes.lock:
            state=copy.deepcopy(modes.sessions.get(sid,{}) or {})
        goal=state.get('goal') if isinstance(state,dict) else None
        if not isinstance(goal,dict) or not goal.get('objective'):
            fallback=self._dsh_goal_state(sid,events)
            if fallback:return fallback
            return None
        phase=str(goal.get('phase') or 'active')
        status={'active':'active','paused':'paused','verifying':'verifying','verified':'verified',
                'notSatisfied':'notSatisfied','failed':'failed'}.get(phase,'active')
        return {'objective':str(goal.get('objective')),'status':status,
                'iteration':integer(goal.get('revision'),1),
                'verifications':goal.get('verifications') or [],'iterations':goal.get('iterations') or []}

    def adopted_child_rows(self,params,executor,epoch):
        """Read an existing DSH/ZCode child under its original parent. Never start a kernel."""
        from native_details import number
        child,parent=params.get('sessionId'),params.get('parentSessionId')
        if (not all(isinstance(value,str) and 0<len(value)<=256 for value in (parent,child))
                or parent==child or params.get('remoteSessionId')):
            raise ModelError(400,'invalid_subagent_target','无效的子会话目标')
        config=self._descriptors().get(child,{})
        if config and (config.get('sessionKind')!='subagent_child' or config.get('executor')!=executor
                       or config.get('nativeDeleted') or config.get('workspacePath')!=self.workspace):
            raise ModelError(404,'subagent_not_found','未找到此任务的子会话')
        # A parent can have used several kernels over its lifetime. Verify a
        # kernel-issued tool fact on that parent, never a title, input or path.
        try:
            _,_,turns,_=self._facts(parent,with_frames=False)
        except ModelError as error:
            if error.status!=404:raise
            raise ModelError(404,'subagent_not_found','未找到此任务的子会话') from None
        linked=[tool for turn in turns if turn.get('executor')==executor
                for tool in turn.get('tools') or [] if isinstance(tool,dict)
                and tool.get('childSessionId')==child and tool.get('name') in SUBAGENT_NAMES]
        if not linked:
            raise ModelError(404,'subagent_not_found','未找到此任务的子会话')
        if not config:
            raise ModelError(409,'subagent_not_ready','子会话启动中')
        owner=config.get('parentSessionId')
        if not owner or (owner!=parent and owner!=self._native_id(parent,executor)):
            raise ModelError(404,'subagent_not_found','子会话不属于此任务')
        # DSH wraps the delegated prompt in a sender block and optional delivery
        # guidance. Only an unambiguous launch has the original, verbatim task.
        args=linked[0].get('input') if len(linked)==1 else None
        prompt=args.get('prompt') if isinstance(args,dict) else None
        return self.conversation_rows_range(child,number(params,'limit',200,1000,1),
            number(params,'beforeRowId',None,2**53-1,1) if 'beforeRowId' in params else None,epoch,
            delegated_prompt=prompt if isinstance(prompt,str) and prompt.strip() else None)

    def conversation_rows_range(self,sid,limit=200,before_row_id=None,epoch=None,*,delegated_prompt=None):
        config,meta,turns,rows=self._facts(sid)
        ledger=None
        try:
            view=self.native_conversation_view(sid)
            if isinstance(view,dict) and isinstance(view.get('rows'),list) and view['rows']:ledger=view['rows']
        except ModelError:
            ledger=None
        all_rows=ledger if ledger is not None else self._conversation_rows(sid,turns)
        if ledger is not None:
            all_rows=[_plan_row(row) for row in all_rows]
        if delegated_prompt and turns and ledger is None and config.get('sessionKind')=='subagent_child':
            # Change only the opening bubble, before pagination. Later messages,
            # persisted history and the model's native input keep their contents.
            first=next((r for r in all_rows if r.get('turnId')==turns[0]['id']
                        and r.get('kind')=='userInput' and r.get('origin')=='realUser'),None)
            if first is not None:first['text']=delegated_prompt
        all_rows.sort(key=lambda row:integer(row.get('rowId'),0))
        total=len(all_rows)
        end=integer(all_rows[-1].get('rowId'),total)+1 if all_rows else 1
        cut=integer(before_row_id,end) if before_row_id is not None else end
        eligible=[row for row in all_rows if integer(row.get('rowId'),0)<cut]
        window=eligible[-max(1,integer(limit,200)):]
        return {'rows':window,'atSeq':self._event_seq(sid),'atRevision':integer(config.get('revision'),total),
                'atLogEpoch':epoch or '0','hasMore':len(eligible)>len(window)}

    def has_local_turns(self,sid):
        """Prefer the workspace ledger for a GUI id. Unbound native ids keep their original owner."""
        _,_,turns,_=self._thin_facts(sid,allow_unknown=True)
        return bool(turns)

    def conversation_plans(self,sid,epoch=None):
        # 目录覆盖当前会话完整有效分支，不能从聊天窗口最后一页截取。
        view=self.conversation_rows_range(sid,limit=2**53-1,epoch=epoch)
        rows=[row for row in reversed(view['rows']) if row.get('kind')=='toolCall'
              and row.get('toolName')=='ExitPlanMode'
              and row.get('status') in ('success','error','cancelled')]
        return {'plans':rows,'atSeq':view['atSeq'],'atLogEpoch':view['atLogEpoch']}

    def conversation_snapshot(self,sid,epoch):
        """The v4 conversation topic snapshot for one session; read-only, every kernel."""
        if not isinstance(epoch,str) or not epoch:raise ModelError(400,'invalid_epoch','会话日志代际无效')
        config,meta,turns,rows=self._facts(sid)
        summary=self._summary(sid,config,meta,turns,rows)
        mode,_=self._mode(sid,config,rows)
        selected=self._selection(config,turns) or {}
        thought=(selected.get('options') or {}).get('reasoningLevel') or ''
        latest=turns[-1] if turns else {}
        phase=summary['phase'];running=phase=='running'
        active=next((row for row in reversed(rows) if not row['done']),None)
        last_error=None
        if latest.get('error'):
            last_error={'code':'natsum_turn_error','message':str(latest['error'])[:4000],'recoverable':True,
                        'at':timestamp(latest.get('ended') or latest.get('started')),'source':'runtime'}
        control={'phase':phase,'sessionEnded':bool(summary['sessionEnded']),'canStop':running,
            'stopState':'stoppable' if running else 'idle','stopTargetKind':'unknown',
            'activeWorks':[{'kind':'primaryTurn','startedAt':timestamp(active['turn'].get('started'))}] if active else [],
            'lastError':last_error,'apiRetry':None}
        availability={name:{'allowed':True} for name in ('fork','compact','switchModelConfig','setFollowupMode','queueEdit','sendQueuedNow')}
        progress=self._progress_frames(sid,turns)
        goal=self._goal_state(sid,progress)
        for action,required in (('pauseGoal','active'),('resumeGoal','paused')):
            availability[action]=({'allowed':True} if goal and goal.get('status')==required
                                  else {'allowed':False,'reasonCode':'goal_not_active'})
        runs=getattr(self.server,'runs',None)
        queued=runs.queue_state(sid) if runs and hasattr(runs,'queue_state') else {'items':[],'autoDrain':True}
        queue_revision=queued.pop('revision',0)
        followup=queued.pop('followupMode','queue')
        for item in queued['items']:item.pop('sessionId',None)
        queue=queued
        if running:
            current=active['turn'] if active else latest
            from queue_commands import compact_input
            if (current.get('compaction') or {}).get('status')=='running' or compact_input(current,current.get('text')):
                routing={'mode':'enqueue','reasonCode':'compactingAcceptsFutureInput'}
            elif current.get('workflowStep') or not queue['autoDrain']:
                routing={'mode':'enqueue'}
            else:
                from queue_steering import STEER_KERNELS
                routing={'mode':'guide' if followup=='guide' and current.get('executor') in STEER_KERNELS else 'enqueue'}
        elif queue['items'] and not queue['autoDrain']:
            routing={'mode':'choice','reasonCode':'heldQueueInputRequiresChoice'}
        elif queue['items'] and queue['items'][0].get('editLock'):
            routing={'mode':'enqueue','reasonCode':'queueHeadEditLocked'}
        else:routing={'mode':'startNow'}
        source=meta.get('titleSource') or config.get('titleSource')
        if source not in ('default','generated','custom'):source='default'
        levels=[]
        for level in config.get('thoughtLevels') or []:
            if isinstance(level,str) and level:levels.append(level)
            elif isinstance(level,dict):
                value=level.get('value') or level.get('level') or level.get('id')
                if isinstance(value,str) and value:levels.append(value)
        levels=list(dict.fromkeys(levels))
        config_state={'provider':selected.get('providerId') or latest.get('provider') or '',
            'model':selected.get('modelId') or latest.get('model') or '','thought':thought,
            'thoughtLevels':levels,'followupMode':followup,'mode':mode}
        cumulative={'inputTokens':0,'outputTokens':0,'cacheReadTokens':0,'cacheWriteTokens':0}
        for turn in turns:
            usage=turn.get('usage') or {}
            cumulative['inputTokens']+=integer(usage.get('prompt_tokens'))
            cumulative['outputTokens']+=integer(usage.get('completion_tokens'))
            cumulative['cacheReadTokens']+=integer(usage.get('cached_tokens'))
            cumulative['cacheWriteTokens']+=integer(usage.get('cache_creation_input_tokens'))
        limits=config.get('limits') or {}
        window=integer(limits.get('contextWindow'))
        usage=latest.get('usage') or {}
        context=integer(usage.get('last_prompt_tokens',usage.get('prompt_tokens')))+integer(usage.get('last_completion_tokens',usage.get('completion_tokens')))
        usage_state={'contextWindow':{'usedTokens':context,'maxTokens':window,'autoCompactThresholdTokens':None} if window>0 else None,
                     'cumulative':cumulative}
        works=[]
        for row in rows:
            if row['done'] or not row['background']:continue
            turn=row['turn']
            works.append({'workId':turn['id'],'kind':'subagent','title':(turn.get('text') or '后台任务')[:120],
                          'status':'running','startedAt':timestamp(turn.get('started')),'anchorRowId':None})
        ledger=None
        try:
            view=self.native_conversation_view(sid)
            if isinstance(view,dict) and isinstance(view.get('rows'),list) and view['rows']:ledger=view['rows']
        except ModelError:
            ledger=None
        if ledger is not None:
            window_rows=ledger[-CONVERSATION_ROW_WINDOW:]
            rows_state={'window':window_rows,'totalCount':len(ledger),
                        'firstRowId':window_rows[0].get('rowId') if window_rows else None}
        else:
            all_rows=self._conversation_rows(sid,turns)
            window_rows=all_rows[-CONVERSATION_ROW_WINDOW:]
            rows_state={'window':window_rows,'totalCount':len(all_rows),
                        'firstRowId':window_rows[0]['rowId'] if window_rows else None}
        seq=self._event_seq(sid)
        result={'protocolVersion':1,'sessionId':sid,'logEpoch':epoch,'seq':seq,'revision':integer(config.get('revision'),seq)+queue_revision,
            'control':control,'availability':availability,'inputRouting':routing,
            'meta':{'title':meta['title'] or '','titleSource':source},
            'config':config_state,'usage':usage_state,'queue':queue,
            'pendingInteractions':self._conversation_interactions(self._pending(rows)),'pendingCommands':[],
            'backgroundWorks':works,'goal':goal,'plan':self._plan_state(sid,turns,progress),
            'subagents':self._subagents_projection_state(turns),'rows':rows_state}
        runs=self._workflow_runs_state(sid,turns)
        if runs:result['workflowRuns']=runs
        from workspace_hooks import projected
        admission,pending=projected(getattr(self.server,'native_services',None),sid)
        if admission:result['workspaceHookAdmission']=admission
        if pending:result['pendingInteractions'].extend(pending)
        return result

    def session_infos(self):
        return [self.session_snapshot(sid)['session'] for sid in self.session_ids()]

    @staticmethod
    def _tokens(turn):
        usage=turn.get('usage') or {}
        # Required legacy numeric fields mean "reported count". Missing vendor
        # counters remain visibly unreported in part metadata, never billing data.
        return {'input':integer(usage.get('prompt_tokens')),'output':integer(usage.get('completion_tokens')),
                'reasoning':integer(usage.get('reasoning_tokens')),'cache':{'read':integer(usage.get('cached_tokens')),'write':integer(usage.get('cache_creation_input_tokens'))},
                **({'total':integer(usage['total_tokens'])} if isinstance(usage.get('total_tokens'),(int,float)) else {})}

    @staticmethod
    def _usage_markers(turn):
        raw=copy.deepcopy(turn.get('usage'))
        usage=raw if isinstance(raw,dict) else {}
        diagnostics=copy.deepcopy(turn.get('usageDiagnostics'))
        incomplete=diagnostics.get('incompleteCounters',[]) if isinstance(diagnostics,dict) else []
        fields={'input':'prompt_tokens','output':'completion_tokens','total':'total_tokens','reasoning':'reasoning_tokens','cacheRead':'cached_tokens','cacheWrite':'cache_creation_input_tokens','cost':'cost'}
        unknown=[name for name,key in fields.items() if not isinstance(usage.get(key),(int,float)) or isinstance(usage.get(key),bool) or name in incomplete or key in incomplete]
        return {'natsumUsageUnreported':any(name!='cost' for name in unknown),'natsumCostUnreported':'cost' in unknown,
                'natsumUnreportedCounters':unknown,'natsumNativeUsage':raw,**({'natsumUsageDiagnostics':diagnostics} if diagnostics is not None else {})}

    def _messages(self,sid,config,turns):
        result=[]
        for turn in turns:
            tid=turn['id'];user=tid+':user';assistant=tid+':assistant';started=timestamp(turn.get('started'));ended=timestamp(turn.get('ended')) if turn.get('ended') is not None else None
            selected=self._selection({},[turn]);agent=turn.get('executor') or config.get('executor') or 'natsum'
            common={'sessionId':sid,'agent':agent,'time':{'created':started},**({'model':selected} if selected else {})}
            user_parts=[{'partId':user+':text','sessionId':sid,'messageId':user,'type':'text','text':turn.get('text','')}]
            for index,attachment in enumerate(turn.get('textAttachments') or []):
                if isinstance(attachment,dict) and isinstance(attachment.get('text'),str):
                    user_parts.append({'partId':user+':attachment:'+str(index),'sessionId':sid,'messageId':user,'type':'text','text':attachment['text'],'metadata':{'filename':attachment.get('fileName','attachment.txt'),'natsumTextAttachment':True}})
            user_info={**common,'messageId':user,'role':'user'}
            if turn.get('origin')=='backgroundResult':
                user_info.update(visibility='model-only',source='background_task',synthetic=True)
                if turn.get('originMeta'):user_info['metadata']={'originMeta':copy.deepcopy(turn['originMeta'])}
            result.append({'info':user_info,'parts':user_parts})
            parts=[]
            segments=text_segments(turn,legacy_parts=True)
            def add_parts(position):
                for field,content in segments[position].items():
                    kind='text' if field=='answer' else 'reasoning'
                    suffix=':'+str(position) if position else ''
                    parts.append({'partId':assistant+':'+field+suffix,'sessionId':sid,'messageId':assistant,'type':kind,
                                  'text':content,'metadata':self._usage_markers(turn)})
            for index,tool in enumerate(turn.get('tools') or []):
                add_parts(index)
                if not isinstance(tool,dict) or not tool.get('id'):continue
                state=tool.get('state');begin=timestamp(tool.get('started',started));finish=timestamp(tool.get('ended',ended or begin))
                raw={'summary':tool.get('summary','')}
                if state=='running':mapped={'status':'running','input':raw,'title':tool.get('name','tool'),'startedAt':begin}
                elif state=='succeeded':mapped={'status':'completed','input':raw,'output':str(tool.get('result','')),'title':tool.get('name','tool'),'metadata':{},'startedAt':begin,'completedAt':finish}
                elif state in ('failed','denied','cancelled'):mapped={'status':'error','input':raw,'error':str(tool.get('result') or state),'startedAt':begin,'completedAt':finish,'metadata':{'natsumState':state}}
                else:mapped={'status':'pending','input':raw,'raw':str(tool.get('summary',''))}
                parts.append({'partId':assistant+':tool:'+str(index),'sessionId':sid,'messageId':assistant,'type':'tool','callId':tool['id'],'tool':tool.get('name','tool'),'state':mapped,'metadata':self._usage_markers(turn)})
            add_parts(len(segments)-1)
            if not parts:parts.append({'partId':assistant+':metadata','sessionId':sid,'messageId':assistant,'type':'text','text':'','metadata':self._usage_markers(turn)})
            info={**common,'messageId':assistant,'role':'assistant','parentMessageId':user,'path':{'cwd':self.workspace,'root':self.workspace},
                  'cost':max(0,(turn.get('usage') or {}).get('cost',0)),'tokens':self._tokens(turn)}
            if ended is not None:info['time']={**info['time'],'completed':ended}
            if turn.get('state') in ('completedSuccess','completedInterrupted','failed'):info['finish']={'completedSuccess':'stop','completedInterrupted':'cancelled','failed':'error'}[turn['state']]
            if turn.get('error'):info['error']={'message':turn['error'],'source':'natsum'}
            result.append({'info':info,'parts':parts})
        return result

    def session_messages(self,sid):
        config,_,turns,_=self._facts(sid)
        return self._messages(sid,config,turns)

    def session_summaries(self,limit=1000,*,requested_ids=None):
        """会话摘要：sessions-index schema 要求 workspaceId/phase/sessionEnded/
        hasBackgroundWork/lastActivityAt/createdAt，取薄事实投影（_summary）；
        逐会话全量快照才有内核往返，薄事实只走 sqlite。"""
        out=[]
        # 对账须包含已经创建的空草稿，也不能被列表分页裁掉。
        ids=self.session_ids()
        if requested_ids is not None:
            requested=set(requested_ids)
            ids=[sid for sid in ids if sid in requested]
        for sid in ids:
            if len(out)>=limit:break
            try:
                facts=self._thin_facts(sid)
            except ModelError as error:
                if error.status!=404:raise
                continue
            config,meta,turns,rows=facts
            if requested_ids is None and config.get('sessionKind') in AUXILIARY_KINDS:continue
            # 启动预热的空草稿不进会话索引：无标题、无轮次、未置顶/归档。
            if requested_ids is None and not meta['title'] and not turns and not rows and not config.get('pinned') \
               and not config.get('archived'):
                continue
            summary=self._summary(sid,*facts)
            summary['updatedAt']=timestamp(meta['updated_at'])
            out.append(summary)
        return out

    def session_snapshot(self,sid,*,configuration=None):
        config,meta,turns,rows=self._facts(sid,configuration)
        if config.get('nativeImported') or config.get('nativeWorktree'):
            return self._ledger_snapshot(sid,config,meta)
        summary=self._summary(sid,config,meta,turns,rows);mode,mode_state=self._mode(sid,config,rows)
        pending=self._pending(rows);selected=self._selection(config,turns);latest=turns[-1] if turns else {}
        status='waiting' if pending else {'draft':'idle','prewarming':'running','running':'running','completedSuccess':'completed','completedInterrupted':'completed','error':'error'}[summary['phase']]
        info={'sessionId':sid,'workspace':{'workspacePath':self.workspace,'workspaceKey':self.workspace},'sessionKind':config.get('sessionKind','interactive'),
              'title':meta['title'],'mode':mode,'status':status,'createdAt':timestamp(meta['created_at']),'updatedAt':timestamp(meta['updated_at'])}
        for name in ('parentSessionId','traceId'):
            if config.get(name):info[name]=config[name]
        if summary.get('titleSource'):info['titleSource']=summary['titleSource']
        native_id=self._native_id(sid,config.get('executor') or latest.get('executor'))
        if native_id:info['directorySessionId']=native_id
        if selected:info['model']=selected
        thought=(selected or {}).get('options',{}).get('reasoningLevel')
        settings={'model':{'available':copy.deepcopy(config.get('models',[])),**({'current':selected} if selected else {})},
                  'thoughtLevel':{'enabled':bool(thought),'available':copy.deepcopy(config.get('thoughtLevels',[])),**({'current':thought} if thought else {})},'mode':{'current':mode}}
        reported=sum(integer((turn.get('usage') or {}).get('total_tokens')) for turn in turns)
        usage=latest.get('usage') or {}
        context=integer(usage.get('last_prompt_tokens',usage.get('prompt_tokens')))+integer(usage.get('last_completion_tokens',usage.get('completion_tokens')))
        limits=config.get('limits') or {}
        projection={'sessionId':sid,'status':status,'mode':mode,'turnCount':len(turns),'totalTokenCount':reported,'contextUsed':context,
                    'contextWindow':integer(limits.get('contextWindow')),'pendingPermissions':[],'activeToolCalls':[],'backgroundJobs':[]}
        sequence=self._event_seq(sid)
        runs=getattr(self.server,'runs',None)
        queue_revision=runs.queue_revision(sid) if runs and hasattr(runs,'queue_revision') else 0
        runtime={'eventSeq':sequence,'stateRevision':integer(config.get('revision'),sequence)+queue_revision,'pendingRequestIds':[frame['id'] for frame in pending]}
        if isinstance(config.get('pendingPermissions'),list):projection['pendingPermissions']=copy.deepcopy(config['pendingPermissions'])
        if rows and any(not row['done'] for row in rows):
            active=next(row for row in reversed(rows) if not row['done']);projection['currentTurnId']=active['turn']['id'];runtime.update(activeTurnId=active['turn']['id'],activeTurnKind='regular')
        for tool in latest.get('tools') or []:
            if tool.get('state')=='running':projection['activeToolCalls'].append({'toolCallId':tool['id'],'toolName':tool.get('name','tool'),'status':'running',**({'startedAt':timestamp(tool['started'])} if tool.get('started') is not None else {})})
        for row in rows:
            if row['background']:projection['backgroundJobs'].append({'requestId':row['turn']['id'],'sessionId':sid,'active':True,**({'count':row['turn']['backgroundTasks']} if row['turn'].get('backgroundTasks') is not None else {})})
        target=self._goal_state(sid,self._progress_frames(sid,turns))
        if target:projection['target']=target
        if latest.get('error'):projection['lastError']={'type':'natsum','message':latest['error']}
        # Pending interaction payload remains in real NativeServices producer.
        # No invented native permission options or risk classifications.
        return {'protocol':{'name':'Gloom Protocol','version':1},'session':info,'settings':settings,'projection':projection,'runtime':runtime,'messages':self._messages(sid,config,turns)}

    def _ledger_snapshot(self,sid,config,meta):
        service=getattr(self.server,'native_services',None)
        read=getattr(service,'native_snapshot',None)
        source=read(sid) if callable(read) else None
        if not isinstance(source,dict):raise ModelError(503,'native_ledger_snapshot_unavailable','原生会话的完整视图尚未就绪')
        snapshot=copy.deepcopy(source)
        native_sid=snapshot.get('session',{}).get('sessionId')
        expected=config.get('nativeSessionId')
        if not isinstance(native_sid,str) or expected and native_sid!=expected:
            raise ModelError(409,'native_ledger_snapshot_mismatch','账本视图不属于当前原生会话')
        protocol=copy.deepcopy(snapshot.get('protocol'))
        snapshot['protocol']={'name':'Gloom Protocol','version':1}
        snapshot['session'].update(sessionId=sid,directorySessionId=native_sid,
            workspace={'workspacePath':self.workspace,'workspaceKey':self.workspace})
        parent=snapshot['session'].get('parentSessionId')
        if parent:
            matches=[key for key,value in self._descriptors().items() if value.get('nativeSessionId')==parent]
            if len(matches)==1:snapshot['session']['parentSessionId']=matches[0]
        if meta.get('titleSource')=='custom':snapshot['session'].update(title=meta['title'],titleSource='custom')
        snapshot['projection']['sessionId']=sid
        # These are actual live owner settings, not a historical message's model.
        settings=snapshot.get('settings',{})
        if config.get('models') is not None:settings.setdefault('model',{})['available']=copy.deepcopy(config['models'])
        selected=self._selection(config,[])
        if selected:settings.setdefault('model',{})['current']=selected
        for message in snapshot.get('messages',[]):
            info=message.get('info',{});info['sessionId']=sid
            imported=any(part.get('metadata',{}).get('migrationSource') for part in message.get('parts',[])) or info.get('semantics',{}).get('origin')=='import'
            placeholder_model=info.pop('model',None) if imported else None
            for part in message.get('parts',[]):
                part['sessionId']=sid
                if not imported or part.get('type') not in ('text','reasoning','file','tool','compaction'):continue
                metadata=part.setdefault('metadata',{})
                metadata.update(natsumProjectionSource='native-imported-snapshot',natsumNativeProtocol=protocol,
                    natsumImportedHistorySource=config.get('importedHistorySource','native-import'),natsumModelUnreported=True,
                    natsumUnreportedCounters=['input','output','reasoning','cacheRead','cacheWrite','cost'],
                    natsumUsageDiagnostics={'source':'native-import-placeholder-counters','scope':'imported-history','incompleteCounters':['prompt_tokens','completion_tokens','reasoning_tokens','cached_tokens','cache_creation_input_tokens','cost']})
                if placeholder_model is not None:metadata['natsumNativePlaceholderModel']=copy.deepcopy(placeholder_model)
                if info.get('tokens') is not None:metadata['natsumNativePlaceholderUsage']=copy.deepcopy(info['tokens'])
        return snapshot

    def native_ledger_metadata(self,sid):
        config=self._descriptors().get(sid,{})
        imported=bool(config.get('nativeImported'))
        if not imported and not config.get('nativeWorktree'):return None
        read=getattr(getattr(self.server,'native_services',None),'native_snapshot',None)
        record=read(sid,with_metadata=True) if callable(read) else None
        if not isinstance(record,dict):raise ModelError(503,'native_ledger_snapshot_unavailable','原生会话的完整视图尚未就绪')
        return {key:copy.deepcopy(record[key]) for key in ('version','source','nativeSessionId','observedAt','provenance','coveredRequestIds','observedHistoryRevision') if key in record} | {
            'kind':'import' if imported else 'worktreeFork',
            **({'usageDiagnostics':{'source':'native-import','scope':'imported-history','modelUnreported':True,'usageUnreported':True}} if imported else {})}

    def native_import_metadata(self,sid):
        if not self._descriptors().get(sid,{}).get('nativeImported'):return None
        return self.native_ledger_metadata(sid)

    def native_conversation_view(self,sid):
        metadata=self.native_ledger_metadata(sid)
        if metadata is None:return None
        read=getattr(getattr(self.server,'native_services',None),'native_conversation_rows',None)
        result=read(sid) if callable(read) else None
        if not isinstance(result,dict) or not isinstance(result.get('rows'),list):
            raise ModelError(503,'native_ledger_rows_unavailable','原生会话的原始行投影尚未就绪')
        # DSH 内核的行投影不写 entityId，而轮尾分支入口以 onFork && entityId 为门：
        # 不回补则分支按钮永远被吞。与 _conversation_rows 同约定：entityId 取轮身份。
        for row in result['rows']:
            if not isinstance(row,dict) or row.get('entityId'):continue
            if row.get('kind')!='assistantText':continue
            turn_id=row.get('turnId')
            if isinstance(turn_id,str) and turn_id:row['entityId']=turn_id
        # Original identities and rich fields remain in their strict row schema.
        return {**metadata,**{key:copy.deepcopy(result[key]) for key in ('rows','atSeq','atRevision','atLogEpoch','hasMore','coveredRequestIds','observedHistoryRevision') if key in result}}

    def _event_rows(self,sid,after_seq=0,limit=None):
        with self._reader() as db:
            if not self._table(db,'events'):return []
            sql="""SELECT e.rowid AS cursor,e.event_json,j.request_json,
                (SELECT count(*) FROM jobs prior JOIN sessions ps ON ps.session_id=prior.session_id
                 WHERE ps.workspace=s.workspace AND json_extract(prior.request_json,'$.guiSessionId')=json_extract(j.request_json,'$.guiSessionId') AND prior.rowid<=j.rowid) AS turn_number,
                (SELECT terminal.event_json FROM events terminal WHERE terminal.job_id=j.job_id AND json_extract(terminal.event_json,'$.data.frame.kind')='run_end' ORDER BY terminal.rowid DESC LIMIT 1) AS terminal_json
                FROM events e JOIN jobs j ON j.job_id=e.job_id JOIN sessions s ON s.session_id=e.session_id WHERE s.workspace=? AND json_extract(j.request_json,'$.guiSessionId')=? AND e.rowid>? ORDER BY e.rowid"""
            values=[self.workspace,sid,integer(after_seq)]
            if limit is not None:sql+=' LIMIT ?';values.append(max(0,integer(limit)))
            return [dict(row) for row in db.execute(sql,values)]

    def _event_seq(self,sid):
        rows=self._event_rows(sid)
        return rows[-1]['cursor'] if rows else 0

    def session_events(self,sid,after_seq=0,limit=None):
        self._facts(sid)
        result=[]
        for row in self._event_rows(sid,after_seq,limit):
            event=json.loads(row['event_json']);request=json.loads(row['request_json']);frame=event.get('data',{}).get('frame')
            projected={'eventId':event['eventId'],'sessionId':sid,'seq':row['cursor'],'timestamp':timestamp(event['occurredAt'])}
            if request.get('initialTurn',{}).get('id'):projected['turnId']=request['initialTurn']['id']
            kind=frame.get('kind') if isinstance(frame,dict) else None
            state=event.get('data',{}).get('state') if event.get('kind')=='state' else None
            initial=request.get('initialTurn') or {}
            terminal=(json.loads(row['terminal_json']).get('data',{}).get('frame',{}).get('turn') or {}) if row.get('terminal_json') else {}
            if state=='running':
                projected.update(type='turn.started',payload={'turnNumber':integer(row['turn_number']),'input':initial.get('text',''),'inputId':request['requestId'],
                    'originMeta':{'projectionSource':'natsum-adapter','natsumCanonicalEventId':event['eventId']}})
                if initial.get('origin')=='backgroundResult':
                    projected['payload'].update(inputSource='background_task',inputVisibility='model-only')
                    if initial.get('originMeta'):
                        projected['payload']['originMeta'].update(initial['originMeta'])
                        # Legacy turn.started accepts only these two top-level
                        # sources. Workflow metadata remains in originMeta.
                        source=initial['originMeta'].get('backgroundSource')
                        if source in ('subagent','bash'):projected['payload']['backgroundSource']=source
            elif state in ('completed','cancelled') and terminal:
                usage=copy.deepcopy(terminal.get('usage') or {})
                usage.update(self._usage_markers(terminal),projectionSource='natsum-adapter')
                projected.update(type='turn.completed',payload={'response':terminal.get('answer',''),'tokenCount':integer((terminal.get('usage') or {}).get('total_tokens')),
                    'usage':usage,'toolCallCount':len(terminal.get('tools') or []),'duration':max(0,timestamp(terminal.get('ended',event['occurredAt']))-timestamp(terminal.get('started',initial.get('started')))),
                    'inputId':request['requestId'],'resultType':'cancelled' if state=='cancelled' else 'success'})
            elif state=='failed' and terminal:
                projected.update(type='turn.failed',payload={'error':{'type':'natsum-native','message':terminal.get('error') or 'Native run failed',
                    'data':{'projectionSource':'natsum-adapter','natsumCanonicalEventId':event['eventId']}},'turnPhase':'agent','inputId':request['requestId']})
            elif kind in ('text','reasoning'):
                projected.update(type='model.streaming',payload={'kind':'text_delta' if kind=='text' else 'reasoning_delta','delta':frame.get('text','')})
            elif kind=='tool':
                projected.update(type='tool.updated',payload={'kind':'raw','toolCallId':frame.get('id') or request['requestId'],'payload':copy.deepcopy(frame)})
            else:
                projected.update(type='session.updated',payload={'natsumCanonicalEvent':copy.deepcopy(event),'projectionSource':'natsum-adapter'})
            result.append(projected)
        return result

    def _organization(self):
        features=getattr(self.server,'local_features',None)
        if features is None:return {}
        tree=features.call({'service':'project','method':'readTree','args':[{'includeDeleted':True,'includeDeletedTasks':True}]})
        rows=[*tree.get('tasks',[]),*({**row,'deleted':True} for row in tree.get('deletedTasks',[]))]
        return {(row['workspacePath'],row['taskId']):row for row in rows if row.get('workspacePath')}

    def task_meta(self,sid):
        # A createTask receipt must include a real draft even before it
        # has a title. Only the sidebar list filters empty preparations.
        rows=self._task_metas_here(self._organization(),only=sid)
        if not rows:raise ModelError(404,'task_missing','会话不存在或已删除')
        return rows[0]

    def _task_metas_here(self,organization,*,only=None):
        result=[]
        for sid in ([only] if only else self.session_ids()):
            if not only and (sid=='native-settings' or sid.startswith('native-settings-')):continue
            config,meta,turns,rows=self._thin_facts(sid)
            if not only and config.get('sessionKind') in AUXILIARY_KINDS:continue
            prior=organization.get((self.workspace,sid),{})
            if prior.get('deleted'):continue
            summary=self._summary(sid,config,meta,turns,rows);mode,_=self._mode(sid,config,rows);last=turns[-1] if turns else {}
            # 启动预热产生的空草稿不进侧栏：无标题、无轮次、未置顶/归档。
            if not only and not meta['title'] and not turns and not rows and not prior.get('pinned') \
               and not prior.get('archived') and summary['phase'] in ('draft','prewarming'):continue
            value={**prior,'taskId':sid,'traceId':config.get('traceId',sid),'title':meta['title'],'workspacePath':self.workspace,
                   'createdAt':int(timestamp(meta['created_at'])),'updatedAt':int(timestamp(meta['updated_at'])),'mode':mode}
            value.pop('status',None)
            phase=summary['phase']
            if phase in ('running','prewarming'):value['status']='running'
            elif phase in ('completedSuccess','completedInterrupted'):value['status']='completed'
            elif phase=='error':value['status']='error'
            if last.get('model'):value['model']=last['model']
            if last.get('effort'):value['thoughtLevel']=last['effort']
            if meta.get('titleSource')=='custom':value['titleOverridden']=True
            if summary.get('pendingInteraction'):value['pendingInteraction']=summary['pendingInteraction']
            result.append(value)
        return result

    def task_metas(self,*,host=False):
        organization=self._organization();result=self._task_metas_here(organization)
        if not host:return result
        from types import SimpleNamespace
        owner=getattr(self.server,'owner',self.server)
        registry=getattr(owner,'workspace_contexts',None)
        contexts={}
        if registry is not None:
            with registry.lock:contexts=dict(registry.contexts)
        workspaces=set(contexts)
        with self._reader() as db:
            if self._table(db,'history_sessions'):workspaces.update(row['workspace'] for row in db.execute('SELECT DISTINCT workspace FROM history_sessions'))
        for workspace in workspaces-{self.workspace}:
            context=contexts.get(workspace)
            if context is None:
                context=SimpleNamespace(workspace=SimpleNamespace(root=workspace),history=getattr(owner,'history',None),native_services=None,runs=None,modes=None,local_features=None)
            result.extend(NativeProjection(context)._task_metas_here(organization))
        return result

    def task_snapshot(self,sid):
        snapshot=self.session_snapshot(sid)
        meta=self.task_meta(sid)
        features=getattr(self.server,'local_features',None)
        if features is None:raise ModelError(503,'task_projection_unavailable','原任务消息投影服务尚未连接')
        return features.call({'service':'nativeProjection','method':'projectTaskSnapshot','args':[{'snapshot':snapshot,'meta':meta}]})

    def _usage_rows(self,sid):
        self._thin_facts(sid)
        usage={}
        with self._reader() as db:
            if self._table(db,'history_turns'):
                for row in db.execute("SELECT turn_id,json_extract(turn_json,'$.usage') AS usage,json_extract(turn_json,'$.usageDiagnostics') AS diagnostics FROM history_turns WHERE workspace=? AND session_id=? ORDER BY ordinal",(self.workspace,sid)):
                    usage[row['turn_id']]={'usage':json.loads(row['usage']) if row['usage'] else None,'usageDiagnostics':json.loads(row['diagnostics']) if row['diagnostics'] else None}
        for row in self._run_rows(sid,metadata_only=True):usage[row['turn']['id']]={key:copy.deepcopy(row['turn'].get(key)) for key in ('usage','usageDiagnostics')}
        return usage

    def task_token_usage(self,sid):
        fields={'totalTokens':('total_tokens',),'inputTokens':('prompt_tokens',),'outputTokens':('completion_tokens',),
                'reasoningTokens':('reasoning_tokens',),'cacheCreationTokens':('cache_creation_input_tokens',),
                'cacheReadTokens':('cached_tokens','cache_read_input_tokens'),'modelRequestCount':('modelRequestCount','model_request_count'),
                'modelErrorCount':('modelErrorCount','model_error_count')}
        result={'sessionId':sid,**{name:0 for name in fields},'inputBaselineBySource':{}}
        for turn in self._usage_rows(sid).values():
            raw=turn.get('usage')
            if not isinstance(raw,dict):continue
            for name,keys in fields.items():
                reported=next((raw[key] for key in keys if isinstance(raw.get(key),(int,float)) and not isinstance(raw[key],bool)),None)
                if reported is not None:result[name]+=integer(reported)
            for source,value in (raw.get('inputBaselineBySource') or {}).items():
                if isinstance(source,str) and isinstance(value,(int,float)):result['inputBaselineBySource'][source]=result['inputBaselineBySource'].get(source,0)+integer(value)
        return result

    def task_usage_diagnostics(self,sid):
        rows=self._usage_rows(sid)
        def unreported(turn,keys):
            raw=turn.get('usage');diagnostics=turn.get('usageDiagnostics') or {}
            return not isinstance(raw,dict) or not any(key in raw for key in keys) or any(key in diagnostics.get('incompleteCounters',[]) for key in keys)
        imported=bool(self._descriptors().get(sid,{}).get('nativeImported'))
        return {'source':'natsum-reported-native-counters','turns':[{'turnId':tid,**self._usage_markers(turn)} for tid,turn in rows.items()],
                **({'importedHistoryUsageUnreported':True,'importedHistoryModelUnreported':True} if imported else {}),
                'unreportedModelRequestCount':imported or any(unreported(turn,('modelRequestCount','model_request_count')) for turn in rows.values()),
                'unreportedModelErrorCount':imported or any(unreported(turn,('modelErrorCount','model_error_count')) for turn in rows.values())}

    def list_task_list(self,query):
        if not isinstance(query,dict) or query.get('kind') not in ('all','active','timeline','pinned','archived'):raise ModelError(400,'invalid_task_query','任务查询无效')
        scopes=query.get('workspaceScopes','host')
        if scopes!='host' and not any(row.get('workspacePath')==self.workspace and not row.get('workspaceIdentity') for row in scopes):return {'items':[],'total':0,'hasMore':False}
        values=self.task_metas(host=scopes=='host');kind=query['kind']
        if kind=='pinned':values=[row for row in values if row.get('pinned') and not row.get('archived')]
        elif kind=='archived':values=[row for row in values if row.get('archived')]
        elif kind in ('active','timeline'):values=[row for row in values if not row.get('archived')]
        if query.get('taskIds') is not None:values=[row for row in values if row['taskId'] in query['taskIds']]
        search=(query.get('search') or '').strip().casefold()
        if search:
            matches={}
            history=getattr(self.server,'history',None)
            if history is not None:
                for workspace in {row['workspacePath'] for row in values}:
                    offset=0
                    while True:
                        # Explicit host search reuses the existing owned History
                        # reader for its own DB's known workspace rows. It never
                        # accepts a database/path from the public request.
                        request={'op':'search','query':query['search'],'limit':1000,'offset':offset}
                        page=history.call(request) if workspace==history.root else history.exchange({**request,'id':str(uuid4()),'workspace':workspace})
                        for row in page['sessions']:matches[(workspace,row['id'])]=row
                        if not page.get('hasMore',False):break
                        offset+=1000
            owner=getattr(self.server,'owner',self.server);contexts=[owner]
            registry=getattr(owner,'workspace_contexts',None)
            if registry is not None:
                with registry.lock:contexts.extend(registry.contexts.values())
            for context in contexts:
                for live in NativeProjection(context)._run_rows():
                    turn=live['turn'];parts=[]
                    for text in (turn.get('text',''),turn.get('answer','')):
                        index=text.casefold().find(search)
                        if index>=0:parts.append(text[max(0,index-45):index+len(search)+75])
                    if parts:matches[(str(context.workspace.root),live['sessionId'])]={'searchSnippet':parts[0],'searchSnippets':parts}
            values=[{**row,**{key:matches[(row['workspacePath'],row['taskId'])][key] for key in ('searchSnippet','searchSnippets') if key in matches.get((row['workspacePath'],row['taskId']),{})}} for row in values if (row['workspacePath'],row['taskId']) in matches or search in row['title'].casefold()]
        sort='createdAt' if query.get('sortBy')=='created' else 'updatedAt';values.sort(key=lambda row:(-row[sort],row['taskId']))
        total=len(values);limit=query.get('limit')
        if limit is not None:values=values[:integer(limit)]
        return {'items':values,'total':total,'hasMore':len(values)<total}
