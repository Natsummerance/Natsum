#!/usr/bin/env python3
"""Merge an owned local runtime description into the existing complete AST map.

Does not regenerate/discard Native executor evidence, platform gaps, retired
contracts, original method signatures, private Main receipts or baseline data.
Input must come from runtime.describe in an isolated profile/workspace.
"""
import argparse
from collections import Counter
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
parser=argparse.ArgumentParser();parser.add_argument('--local-description',type=Path,required=True);args=parser.parse_args()
local=json.loads(args.local_description.read_text())
if not isinstance(local,dict) or not all(isinstance(name,str) and isinstance(methods,list) and all(isinstance(method,str) for method in methods) for name,methods in local.items()):raise ValueError('Expected original runtime.describe service -> method[] map')
path=ROOT/'docs/service-interface-coverage.json';matrix=json.loads(path.read_text());old_observed=matrix['generatedAt'];now=datetime.now(timezone.utc).isoformat()
receipts={
 'feedback':(['backend/natsum-core/src/feedback.mjs','tests/feedback-services.mjs','../deeksuck/backend/harness_feedback.py','../deeksuck/backend/tests/test_harness_feedback.py'],'原15成员factory+独立会员工单/实际8MiB分片+取消/日志/平台揭示；Node与网站隔离fixture通过，Root真实HTTP装配fixture通过。未验真实用户日志/反馈。'),
 'clientConfig':(['backend/natsum-core/src/client-content.mjs','tests/client-content.mjs','../deeksuck/backend/harness_client_publication.py'],'原配置factory+版本化本站发布配置；实际schema/CAS与同origin发布owner，非Gloom云。'),
 'clientScenes':(['backend/natsum-core/src/client-content.mjs','tests/client-content.mjs','../deeksuck/backend/harness_client_publication.py'],'原场景factory+实际本站发布owner；未发布时真实404，已移除空成功覆盖。'),
 'marketingTouch':(['backend/natsum-core/src/client-content.mjs','tests/client-content.mjs','../deeksuck/backend/harness_client_publication.py'],'原query/report+真实版本化发布与member/device行动账本；无活动时404，不伪造Gloom套餐领取。'),
 'cloudContent':(['backend/natsum-core/src/client-content.mjs','tests/client-content.mjs','../deeksuck/backend/harness_client_publication.py'],'原3成员factory/哈希缓存/ZIP校验/真实lease+同源私有lease代理；Chrome opaque sandbox资源加载/释放通过，未放开原CSP。'),
 'conversationShare':(['backend/natsum-core/src/conversation-share.mjs','tests/conversation-share.mjs','../deeksuck/backend/harness_share.py','../deeksuck/backend/tests/test_harness_share.py'],'原13成员factory/公开投影/完整性/进度/原子导入+独立Deek发布归属/附件grant/撤销恢复删除；真实源owner+Chrome公开页fixture通过。Native rows/附件/导入目前仅ZCode同源adapter；typed native fixture不等于全7核验收。'),
 'mediaPreview':(['backend/natsum-core/src/media-preview.mjs','backend/natsum-service/service.py'],'原3成员Host factory与实际同源stream/range、授权、刷新、释放，Root隔离HTTP专项通过。'),
}
for service in matrix['services']:
 key=service.get('runtimeServiceKey');methods=local.get(key)
 if methods is None:continue
 service.setdefault('runtimeDescription',{})['local']=methods
 for member in service['members']:
  if member['name'] not in methods or member['status']=='original_retired_contract':continue
  member['previousSnapshotStatus']=member['status'];member['status']='original_factory_source_wired'
  paths,note=receipts.get(key,(['backend/natsum-core/src/services-jsonl.mjs'],'实际原factory/Host装配与runtime.describe声明，未据方法目录宣称逐项业务或全kernel验收。'))
  member['note']=note;member['validation']='isolated_runtime_description_and_targeted_receipts' if key in receipts else 'isolated_runtime_description_and_owning_source'
  member['evidence']=[{'path':item,'line':1} for item in paths if (ROOT/item).is_file()]
 service['memberStatusCounts']=dict(Counter(member['status'] for member in service['members']))
matrix['generatedAt']=now
matrix['currentRuntimeDescription']['local']=local
matrix['currentRuntimeDescription']['localObservedAt']=now
matrix['currentRuntimeDescription'].setdefault('nativePreviousSnapshotObservedAt',old_observed)
matrix['summary']['localRuntimeOwners']=len(local);matrix['summary']['localRuntimeAdvertisedMembers']=sum(map(len,local.values()))
counts=Counter(member['status'] for service in matrix['services'] for member in service['members']);matrix['summary']['accessorMemberStatuses']=dict(counts)
matrix.setdefault('targetedOwnerReceipts',{}).update({key:{'paths':paths,'scope':note,'modelRequests':0,'privateDataRead':False} for key,(paths,note) in receipts.items()})
sources={row['path']:row for row in matrix['sourceSnapshot']}
for paths,_ in receipts.values():
 for item in paths:
  if (ROOT/item).is_file():sources[item]={'path':item,'sha256':hashlib.sha256((ROOT/item).read_bytes()).hexdigest()}
for item in sources:
 if (ROOT/item).is_file():sources[item]['sha256']=hashlib.sha256((ROOT/item).read_bytes()).hexdigest()
matrix['sourceSnapshot']=sorted(sources.values(),key=lambda row:row['path']);matrix['summary']['proofSourceFiles']=len(sources)
path.write_text(json.dumps(matrix,ensure_ascii=False,indent=2)+'\n')

path=ROOT/'docs/service-interface-remaining.json';remaining=json.loads(path.read_text());remaining['generatedAt']=now
by_name={service['name']:service for service in matrix['services']};groups=[]
for group in remaining['remainingServices']:
 service=by_name[group['service']];members={member['name']:member for member in service['members']}
 missing=[name for name in group['missingMembers'] if members[name]['status']!='original_factory_source_wired']
 if not missing:continue
 group['missingMembers']=missing;group['memberStatusCounts']=service.get('memberStatusCounts',dict(Counter(member['status'] for member in service['members'])))
 groups.append(group)
remaining['remainingServices']=groups
owned={group['service']:group for group in remaining['ownedPartialGroups']}
for service in matrix['services']:
 key=service.get('runtimeServiceKey')
 if key in receipts:
  owned[service['name']]={'service':service['name'],'members':len(service['members']),'status':'original_factory_targeted_source_owner_verified','boundary':receipts[key][1],'receipts':receipts[key][0],'businessCompletenessClaim':False}
remaining['ownedPartialGroups']=list(owned.values());path.write_text(json.dumps(remaining,ensure_ascii=False,indent=2)+'\n')

doc=ROOT/'docs/service-interface-coverage.md';text=doc.read_text()
import re
text=re.sub(r'当前\d+个原Node owner共\d+个声明成员',f'当前{len(local)}个原Node owner共{sum(map(len,local.values()))}个声明成员',text)
text=text.replace('| OAuth / ConversationShare / OffPeak / Feedback |17 /13 /11 /15|仍缺DeekSuck真实等价后端与原业务owner，不能启原Gloom云图或返回空成功。|','| OAuth / OffPeak / Highspeed |17 /11 /5|尚无真实等价产品owner，不伪造OAuth token、套餐票号、加速卡或费用。|\n| Share / Feedback / 客户端内容 |13 /15 /7|已接原factory与本站独立发布/工单owner，原事件、附件、取消与公开页有隔离专项；Share原生账本与导入仅ZCode当前同源adapter。|')
text=re.sub(r'\| `[^`]+` \| \d+ \|\n','',text)
marker='| 状态 | 数量 |\n|---|---:|\n';text=text.replace(marker,marker+''.join(f'| `{key}` | {value} |\n' for key,value in sorted(counts.items())))
text=text.replace('原Node有44 owner/425声明，HTTP合并Native后46组；这些不是功能完成率。',f'原Node当前{len(local)} owner/{sum(map(len,local.values()))}声明；这些不是功能完成率。')
text+='\n本批只重取独立临时profile/workspace的Node `runtime.describe`，Native逐executor描述仍保留前次快照并注明观察时间；未把未更新的Native清单冒充本批重新验收。完整Agent171、dataRoot迁移、完整原Main产品入口仍按实际owner保留缺口。刷新入口：`scripts/refresh-service-interface-owners.py --local-description <隔离runtime.describe输出.json>`，保留757成员签名、65事件、聚合属性及既有Main/Native证据。\n'
doc.write_text(text)
print(json.dumps({'localOwners':len(local),'localDeclaredMembers':sum(map(len,local.values())),'accessorMembers':sum(counts.values()),'remainingGroups':len(groups),'modelRequests':0}))
