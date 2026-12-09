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
            if not native_ledger:raise
            result={'id':sid,'turns':[]}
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
    if not descriptors:return result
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
    rows=sorted(summaries.values(),key=lambda row:(-row['updatedAt'],row['id']))
    start=params.get('offset',0);limit=params.get('limit',100)
    return {**result,'sessions':rows[start:start+limit]}
