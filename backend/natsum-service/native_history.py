"""Read original native ledgers alongside owned turns, without inventing turns."""
import copy
import math
from omlx import ModelError


def read_history(history, params, native):
    operation=params.get('op')
    if operation=='load':
        sid=params.get('sessionId')
        with native.lock:deleted=bool(native.sessions.get(sid,{}).get('nativeDeleted'))
        if deleted:raise ModelError(404,'NOT_FOUND','会话已永久删除')
        # Validate the existing public contract even when no flat turn exists.
        try:result=history.call(params)
        except ModelError as error:
            if error.code!='NOT_FOUND':raise
            with native.lock:descriptor=native.sessions.get(sid,{})
            native_ledger=bool(descriptor.get('nativeImported') or descriptor.get('nativeWorktree'))
            # 原生会话（直接经 /chat 创建、未走 GUI 历史写入）也必须可打开，
            # 否则侧栏任务点进去是「会话不可用」。
            if not native_ledger:
                try:native_ledger=sid in native.projection.session_ids()
                except Exception:native_ledger=False
            if not native_ledger:raise
            result={'id':sid,'turns':[]}
            # 原生直连会话的轮次（含 usage）仍在运行记录里；附带返回，
            # 让每轮用量投影与标题/统计可见。coveredRequestIds 会防重复行。
            try:
                run_turns=[row['turn'] for row in native.projection._run_rows(sid)]
                if run_turns:result={'id':sid,'turns':run_turns}
            except Exception:pass
        view=native.projection.native_conversation_view(sid)
        if view is None:return result
        metadata={key:copy.deepcopy(value) for key,value in view.items() if key!='rows'}
        return {**result,'nativeRows':view['rows'],'nativeLedger':metadata,
                **({'nativeImport':metadata} if metadata.get('kind')=='import' else {})}
    result=history.call(params)
    if operation!='list':return result
    with native.lock:
        deleted={sid for sid,value in native.sessions.items() if value.get('nativeDeleted')}
        descriptors={sid:copy.deepcopy(value) for sid,value in native.sessions.items()
                     if (value.get('nativeImported') or value.get('nativeWorktree')) and not value.get('nativeDeleted')}
    if deleted:result={**result,'sessions':[row for row in result['sessions'] if row['id'] not in deleted]}
    # 无 import/worktree 标记时也继续：原生直连会话的合并在末尾统一处理。
    # The original reader remains the sole SQLite owner. Only directory
    # metadata is read here; listing never reads imported message bodies.
    summaries={}
    offset=0
    while True:
        page=history.call({'op':'list','limit':200,'offset':offset})['sessions']
        for item in page:
            if item['id'] not in deleted:summaries[item['id']]=item
        if len(page)<200:break
        offset+=200
    for sid,descriptor in descriptors.items():
        path=native.snapshot_path(sid)
        if path.is_symlink() or not path.is_file():continue
        original=summaries.get(sid,{})
        created=descriptor.get('createdAt')
        updated=descriptor.get('nativeUpdatedAt',created)
        if any(not isinstance(value,(int,float)) or isinstance(value,bool) or not math.isfinite(value) for value in (created,updated)):
            raise ModelError(503,'native_directory_unavailable','原生会话目录缺少实际时间信息')
        summaries[sid]={**original,'id':sid,
            'title':original.get('title') or descriptor.get('title') or ('导入会话' if descriptor.get('nativeImported') else '分叉会话'),
            'createdAt':min(original.get('createdAt',created),created),
            'updatedAt':max(original.get('updatedAt',updated),updated),
            'turnCount':original.get('turnCount',0),
            'nativeLedger':{'kind':'import' if descriptor.get('nativeImported') else 'worktreeFork',
                'source':descriptor.get('importedHistorySource','worktreeFork'),
                'nativeMessageCount':descriptor.get('nativeMessageCount'),
                'nativeSessionId':descriptor.get('nativeSessionId')},
            **({'nativeImport':{'source':descriptor['importedHistorySource'],
                'nativeMessageCount':descriptor.get('nativeMessageCount'),
                'nativeSessionId':descriptor.get('nativeSessionId')}} if descriptor.get('nativeImported') else {})}
    # 原生直连会话（无 history 行、无 import/worktree 标记）同样进入列表，
    # 保证侧栏任务与聊天历史读取同一份会话集合。
    known=set(summaries)
    for sid in native.projection.session_ids():
        if sid in known:continue
        descriptor=native.projection._descriptors().get(sid,{})
        created=descriptor.get('createdAt')
        if not isinstance(created,(int,float)) or isinstance(created,bool):continue
        if not descriptor.get('title'):continue
        updated=descriptor.get('nativeUpdatedAt') or created
        summaries[sid]={'id':sid,'title':descriptor.get('title') or sid,
            'createdAt':created,'updatedAt':max(created,updated),'turnCount':0}
    rows=sorted(summaries.values(),key=lambda row:(-row['updatedAt'],row['id']))
    start=params.get('offset',0);limit=params.get('limit',100)
    return {**result,'sessions':rows[start:start+limit]}
