"""Keep MCP Apps' native V4 mailboxes private to the owning desktop connection."""
import base64
import binascii
from collections import deque
import json
import threading
from uuid import uuid4
import weakref

from omlx import ModelError

OPS = frozenset(('pluginUi.resourceUpdated','pluginUi.resourceListChanged',
                 'pluginUi.appToolCall','pluginUi.instanceClosed'))


class PluginUiFeeds:
    """One native subscription per CLI session, shared by its open MCP Apps."""
    def __init__(self, exchange):
        self.exchange=exchange
        self.lifecycle=threading.Lock()
        self.lock=threading.Lock()
        self.channels={}
        self.opening=set()
        self.retired=deque(maxlen=128)

    def attach(self, owner, sid, native_sid, workspace, instance):
        token=instance['token']
        topic='conversation/'+native_sid
        with self.lifecycle:
            with owner.lock:
                current=owner._zcode_ui_instances.get((sid,token))
                if not current or current['instance']!=instance:
                    raise ModelError(409,'inactive_sandbox','交互页面已关闭')
            with self.lock:
                for channel in self.channels.values():
                    if channel['topic']==topic and channel['owner']() is owner and channel['sid']==sid:
                        channel['tokens'].add(token)
                        return
                self.opening.add(topic)
            connection='natsum-mcp-'+uuid4().hex
            try:
                result=self.exchange('v4/conversation/subscribe',{
                    'connectionId':connection,'clientMode':'desktop-continuous','workspace':workspace,'topic':topic})
                subscription=result['ack']['subscriptionId']
                with self.lock:
                    self.channels[subscription]={'topic':topic,'connectionId':connection,'sid':sid,
                        'owner':weakref.ref(owner),'tokens':{token},'ordinal':0}
            finally:
                with self.lock:self.opening.discard(topic)

    def release(self, token):
        with self.lifecycle:
            with self.lock:
                found=next(((key,value) for key,value in self.channels.items() if token in value['tokens']),None)
                if not found:return
                subscription,channel=found
                channel['tokens'].discard(token)
                if channel['tokens']:return
            try:
                self.exchange('v4/conversation/unsubscribe',{'connectionId':channel['connectionId'],
                    'topic':channel['topic'],'subscriptionId':subscription})
            except (ModelError,OSError):
                # Native session teardown can already have dropped the subscription.
                pass
            finally:
                with self.lock:
                    self.channels.pop(subscription,None)
                    # The native unsubscribe ACK can precede the last frame.
                    self.retired.append(subscription)

    @staticmethod
    def _payload(channel, wire):
        # The native stdio stream is ordered. Never copy a snapshot, a fragment
        # or a credential to the chat journal or to a mobile listener.
        if wire.get('deliveryKind')!='online':return
        ordinal=wire.get('logicalFrameOrdinal')
        if type(ordinal) is not int or ordinal<=channel['ordinal']:return
        if wire.get('kind')=='complete':frame=wire['frame']
        elif wire.get('kind')=='fragment':
            if not 0<wire['logicalBytes']<=16*1024*1024:return
            if wire['fragmentIndex']==0:
                channel['parts']=(wire['logicalFrameId'],bytearray(),0)
            key,data,index=channel.get('parts',(None,None,-1))
            if key!=wire['logicalFrameId'] or wire['fragmentIndex']!=index:return
            data.extend(base64.b64decode(wire['dataBase64'],validate=True))
            if len(data)>wire['logicalBytes']:
                channel.pop('parts',None)
                return
            if index+1<wire['fragmentCount']:
                channel['parts']=(key,data,index+1)
                return
            channel.pop('parts',None)
            if len(data)!=wire['logicalBytes'] or wire['checksum']!={'algorithm':'crc32','value':f'{binascii.crc32(data):08x}'}:return
            frame=json.loads(data)
        else:return
        if frame['topic']!=channel['topic'] or frame['subscriptionId']!=wire['subscriptionId']:return
        channel['ordinal']=ordinal
        if frame['payload']['kind']=='deltas':return frame['payload']['deltas']

    def accept(self, wire):
        """Run only on the reader thread. No RPC or application callbacks here."""
        if not isinstance(wire,dict) or not isinstance(wire.get('subscriptionId'),str):return True
        with self.lock:
            channel=self.channels.get(wire['subscriptionId'])
            if not channel:
                return wire['subscriptionId'] in self.retired or wire.get('topic') in self.opening
            if channel['topic']!=wire.get('topic'):return True
            try:deltas=self._payload(channel,wire)
            except (ValueError,KeyError,TypeError):return True
            owner=channel['owner']()
            sid=channel['sid']
            tokens=channel['tokens'].copy()
        if not isinstance(deltas,list) or owner is None or owner.closed.is_set():return True
        with owner.lock:
            for delta in deltas:
                if not isinstance(delta,dict) or delta.get('op') not in OPS:continue
                for recipient in delta.get('subscribers',[]):
                    if not isinstance(recipient,dict):continue
                    token=recipient.get('scopeId')
                    if not isinstance(token,str) or token not in tokens:continue
                    bound=owner._zcode_ui_instances.get((sid,token))
                    if (not bound or not bound['attachment'] or recipient.get('instance')!=bound['instance']
                            or recipient.get('generation')!=bound['instance']['generation']
                            or any(delta.get(k)!=bound[k] for k in ('pluginId','serverName'))):continue
                    for row in owner.conversation_subscriptions.values():
                        if (row['sessionId']!=sid or row.get('mobile') or
                                row.get('attachment')!=bound['attachment']):continue
                        # Strip peers even if the native server notified several pages at once.
                        row.setdefault('pluginEvents',[]).append((bound['account'],{**delta,'subscribers':[recipient]}))
                        owner.dirty.set()
        return True
