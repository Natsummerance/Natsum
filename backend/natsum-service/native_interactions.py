"""Map Gloom V4 dialogs to the exact outstanding native run interaction."""
from omlx import ModelError


def still_pending(server,frame):
    """A journal frame describes what was asked. Only the live waiter can accept a reply."""
    registry=getattr(server,'questions' if frame['kind']=='question' else 'approvals',None)
    if registry is None:return True  # Journal-only projections have no live answer endpoint.
    # 回答已接受或请求已取消时，原生线程还可能尚未写入结束帧。
    # 不在登记表锁内发事件，避免与 Runs 的快照锁互相等待。
    with registry.lock:
        item=registry.pending.get(frame['id'])
        return bool(item and item['requestId']==frame['requestId']
                    and not item['done'].is_set() and not item['cancel'].is_set())


def _invalid():
    raise ModelError(400,'invalid_question','请选择本次问题的有效选项')


def _value(question,value):
    if not isinstance(value,str):_invalid()
    options=question.get('options') or []
    if any(opt['id']==value for opt in options):return value
    matches=[opt['id'] for opt in options if opt.get('label')==value]
    if len(matches)==1:return matches[0]
    if matches or not question.get('allowFreeText',not options):_invalid()
    return value


def _responses(questions,answer):
    # ElicitationDialog supplies answer_i (unambiguous) and older clients
    # supply answers[question text]. Never split a label at a comma.
    content=answer.get('content') or {}
    mapped=content.get('answers',{})
    if not isinstance(mapped,dict):_invalid()
    values={}
    for index,question in enumerate(questions):
        key=question['id']
        value=content.get('answer_'+str(index))
        if value is None:value=mapped.get(key)
        if value is None and sum(q['question']==question['question'] for q in questions)==1:
            value=mapped.get(question['question'])
        if value is None and len(questions)==1:
            value=content.get('answer',answer.get('optionId',answer.get('freeText')))
        if value is None:_invalid()
        if isinstance(value,list):
            if not question.get('multiple') or not value:_invalid()
            values[key]=[_value(question,item) for item in value]
        else:
            values[key]=_value(question,value)
    return values


def execute(service,envelope):
    server=service.server
    sid=envelope['sessionId']
    runs=getattr(server,'runs',None)
    payload=envelope['payload']
    token=payload['interactionId']
    matches=[f for kind in ('approval','question') for f in (runs.pending(kind,sid) if runs else [])
             if f['id']==token]
    if envelope['type']=='snoozeInteractionAutoResolution':
        # Late or repeated snoozes are explicitly idempotent in Gloom.
        if len(matches)==1 and matches[0]['kind']=='question':
            server.questions.snooze(matches[0]['requestId'],token)
        return None
    if len(matches)!=1:raise ModelError(409,'expired_interaction','确认请求已结束或属于其他会话')
    frame=matches[0]
    answer=payload['answer']
    fields={'requestId':frame['requestId'],'id':token}
    option=answer.get('optionId')
    cancelled=answer.get('action') in ('decline','cancel')
    if frame['kind']=='approval':
        if cancelled:option='deny'
        if option not in ('allow','deny'):raise ModelError(400,'invalid_approval','请明确允许或拒绝本次操作')
        server.approvals.respond({**fields,'allow':option=='allow','feedback':answer.get('freeText','')})
    else:
        answers={} if cancelled else _responses(frame['questions'],answer)
        server.questions.respond({**fields,'answers':answers,'cancelled':cancelled})
    return {'type':'resolveInteraction','resolvedBy':{'clientId':envelope['clientId'],
            **({'optionId':option} if option is not None else {})}}

