// Source-owned validation command. Reuse the original strict schemas, public
// projection boundary and canonical JS hashing; never hash a Python re-encoding.
import {conversationSharePreparationRequestSchema,conversationShareConfirmRequestSchema,conversationShareContinuationRequestSchema,conversationShareArtifactDescriptorSchema,assertConversationSharePublicProjection,buildConversationShareConfirmRequest,sha256ConversationShareJson} from './src/upstream-share.mjs';
let raw='';for await(const chunk of process.stdin){raw+=chunk;if(Buffer.byteLength(raw)>12*1024*1024)throw Error('Share payload is too large');}
try{
 const {kind,value,artifacts=[]}=JSON.parse(raw);let normalized;
 if(kind==='preparation')normalized=conversationSharePreparationRequestSchema.parse(value);
 else if(kind==='artifact')normalized=conversationShareArtifactDescriptorSchema.parse(value);
 else if(kind==='continuation')normalized=conversationShareContinuationRequestSchema.parse(value);
 else if(kind==='confirm'){
  normalized=conversationShareConfirmRequestSchema.parse(value);
  assertConversationSharePublicProjection({rows:normalized.projection.rows,selectedProductTurnIds:normalized.selected_product_turn_ids});
  const descriptors=artifacts.map(item=>conversationShareArtifactDescriptorSchema.parse(item));
  const rebuilt=buildConversationShareConfirmRequest({...normalized,artifacts:descriptors});
  if(JSON.stringify(rebuilt.integrity)!==JSON.stringify(normalized.integrity))throw Error('Public share integrity mismatch');
  const byId=new Map(descriptors.map(item=>[item.artifact_id,item]));if(byId.size!==descriptors.length)throw Error('Duplicate public artifact identity');
  for(const row of normalized.projection.rows){
   if(row.kind==='artifact'){
    const item=byId.get(row.artifactVersionId);
    if(!item||item.logical_artifact_key!==row.logicalArtifactKey||item.producer_product_turn_id!==row.productTurnId||item.ref!==row.ref||item.artifact_type!==row.artifactType)throw Error('Public artifact reference is not covered by its manifest');
   }
   for(const item of row.kind==='userInput'?row.attachments??[]:[]){for(const ref of [item.ref,item.previewRef].filter(Boolean))if(!byId.has(ref.split('/').at(-1)))throw Error('Public attachment reference is not covered by its manifest');}
  }
  const turns=new Set(normalized.selected_product_turn_ids);
  for(const item of descriptors)if(!turns.has(item.producer_product_turn_id)||item.ref!=='gloom-artifact://share/'+item.artifact_id)throw Error('Artifact identity is not in the selected public projection');
  for(const block of normalized.projection.content_blocks??[])for(const id of block.resource_ids??[])if(!byId.has(id))throw Error('Public content resource is not covered by its manifest');
 }else throw Error('Unknown public share contract');
 process.stdout.write(JSON.stringify({valid:true,value:normalized,sha256:sha256ConversationShareJson(normalized)})+'\n');
}catch(error){process.stdout.write(JSON.stringify({valid:false,error:error.message})+'\n');process.exitCode=1;}
