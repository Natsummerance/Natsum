"""Native structured interactions, preserving opaque question/option identities."""
import secrets
import threading
import time
from omlx import ModelError

class Questions:
    def __init__(self):
        self.lock=threading.Lock()
        self.pending={}
    def snooze(self,request_id,token):
        with self.lock:
            entry=self.pending.get(token)
            if entry and entry['requestId']==request_id and not entry['done'].is_set():
                entry['snoozed']=True

    def respond(self,params):
        if (not isinstance(params,dict) or set(params)-{'requestId','id','answers','cancelled'}
            or not isinstance(params.get('requestId'),str) or not isinstance(params.get('id'),str)
            or type(params.get('cancelled',False)) is not bool or not isinstance(params.get('answers',{}),dict)):
            raise ModelError(400,'invalid_question','问答参数无效')
        with self.lock:
            entry=self.pending.get(params['id'])
            if not entry or entry['requestId']!=params['requestId'] or entry['done'].is_set() or entry['cancel'].is_set():
                raise ModelError(409,'expired_question','问答请求已过期')
            answers=params.get('answers',{})
            for key,value in answers.items():
                question=next((q for q in entry['questions'] if q['id']==key),None)
                if not question or not (isinstance(value,str) or isinstance(value,list) and all(isinstance(x,str) for x in value)):
                    raise ModelError(400,'invalid_question','问答答案格式无效')
                if isinstance(value,list) and not question.get('multiple',False):
                    raise ModelError(400,'invalid_question','此问题只接受一个答案')
                choices={o['id'] for o in question.get('options',[])}
                values=value if isinstance(value,list) else [value]
                if not question.get('allowFreeText',not choices) and any(v not in choices for v in values):
                    raise ModelError(400,'invalid_question','请从原生选项中选择')
            if not params.get('cancelled') and any(q['id'] not in answers for q in entry['questions']):
                raise ModelError(400,'invalid_question','请回答每个问题')
            entry['result']={'answers':answers,'cancelled':params.get('cancelled',False)}
            entry['done'].set()
        return {'accepted':True}
    def wait(self,agent,request):
        questions=request.get('questions')
        if not isinstance(questions,list) or not 1<=len(questions)<=32 or any(not isinstance(q,dict) or not isinstance(q.get('id'),str) or not isinstance(q.get('question'),str) for q in questions):
            raise ValueError('Invalid native questions')
        if len({q['id'] for q in questions})!=len(questions) or any(
            not isinstance(q.get('options',[]),list) or any(not isinstance(o,dict) or not isinstance(o.get('id'),str) or not isinstance(o.get('label'),str) for o in q.get('options',[]))
            or len({o['id'] for o in q.get('options',[])})!=len(q.get('options',[])) for q in questions):
            raise ValueError('Invalid native question identities')
        key=secrets.token_urlsafe(20)
        entry={'requestId':agent.id,'questions':questions,'done':threading.Event(),'cancel':agent.active.cancelled,'result':{'answers':{},'cancelled':True}}
        with self.lock:self.pending[key]=entry
        try:
            agent.emit({'kind':'question','id':key,'requestId':agent.id,'questions':questions,'native':request.get('native')})
            deadline=time.monotonic()+1800
            while not entry['done'].wait(.1):
                if entry['cancel'].is_set() or (not entry.get('snoozed') and time.monotonic()>=deadline):
                    return {'answers':{},'cancelled':True}
            return entry['result']
        finally:
            with self.lock:self.pending.pop(key,None)
            agent.emit({'kind':'question_end','id':key})
