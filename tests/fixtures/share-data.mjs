import {createHash} from 'node:crypto';
import {buildConversationSharePublicProjection,buildConversationShareConfirmRequest,sha256ConversationShareJson} from '../../backend/natsum-core/src/upstream-share.mjs';
export const bytes=Buffer.from('Owned synthetic artifact.\n');
export function shareData(path='/synthetic/workspace/synthetic.md'){
 const base={turnId:'private-turn',productTurnId:'private-product',createdAt:100,createdAtSeq:1};
 const rows=[{...base,rowId:41,entityId:'private-input',kind:'turnHeader',origin:'userInput',state:'completedSuccess',startedAt:100,endedAt:105},
 {...base,rowId:42,kind:'userInput',origin:'realUser',text:'Synthetic request'},
 {...base,rowId:43,kind:'assistantText',assistantResponseId:'private-assistant',text:'Synthetic response. [synthetic.md](synthetic.md)',state:'complete'},
 {...base,rowId:44,entityId:'private-artifact',kind:'artifact',artifactVersionId:'private-artifact',logicalArtifactKey:'private-artifact-key',artifactType:'md',displayName:'synthetic.md',mimeType:'text/markdown',sizeBytes:bytes.length,sha256:createHash('sha256').update(bytes).digest('hex'),ref:path,state:'current'}];
 const projection=buildConversationSharePublicProjection({rows,selectedProductTurnIds:['private-product']});
 const artifacts=projection.artifacts.map(item=>item.descriptor);
 const confirm=buildConversationShareConfirmRequest({selected_product_turn_ids:projection.selectedProductTurnIds,projection:{rows:projection.rows},artifacts,disclosure_confirmation:{version:1,accepted_at:100,acknowledged_no_secret_detection:true}});
 return {rows,projection,artifacts,confirm,payloadSha256:sha256ConversationShareJson(confirm)};
}
if(process.argv[1]===new URL(import.meta.url).pathname)process.stdout.write(JSON.stringify(shareData())+'\n');
