// The original schemas/physical encoder validate and fragment adapter facts.
import {randomUUID} from 'node:crypto';
import {displayConversationRowSchema,gloomTaskMetaSchema} from './upstream-window-controller.mjs';
import {gloomSessionStateSnapshotSchema,gloomSessionEventSchema,gloomMessageWithPartsSchema,gloomSessionInfoSchema,
 sessionSummarySchema,sessionsIndexSnapshotSchema,sessionsIndexTopicFrameSchema,sessionsIndexTopicWireFrameSchema,encodeTopicWireFrames,measureTopicNotificationEnvelopeBytes,conversationTelemetryFactSchema,workspaceConfigSnapshotSchema,workspaceConfigTopicFrameSchema,workspaceConfigTopicWireFrameSchema,conversationSnapshotSchema,conversationTopicFrameSchema,conversationTopicWireFrameSchema,mapOriginalTaskMessage,contextUsageFromProjection,sessionTodosToPlanSteps,sessionGoalStatsToRuntime,sessionTodoGroupsToRuntime,pendingPermissionToStreamEvent,settingsToConfigOptions,gloomSessionFileSchema,getGloomUserVisibleMessages,coalesceConsecutiveGloomAssistants,gloomTaskTokenUsageResultSchema} from './upstream-window-controller.mjs';
const schemas={snapshot:gloomSessionStateSnapshotSchema,event:gloomSessionEventSchema,message:gloomMessageWithPartsSchema,session:gloomSessionInfoSchema,summary:sessionSummarySchema,sessionsIndex:sessionsIndexSnapshotSchema,taskSnapshot:gloomSessionFileSchema,tokenUsage:gloomTaskTokenUsageResultSchema,telemetry:conversationTelemetryFactSchema,workspaceConfig:workspaceConfigSnapshotSchema,conversationRows:displayConversationRowSchema,conversation:conversationSnapshotSchema};
export function validateProjection({kind,value}){
 const schema=kind==='taskMeta'?gloomTaskMetaSchema:schemas[kind];if(!schema)throw Error('Unknown projection schema');
 return Array.isArray(value)?value.map(item=>schema.parse(item)):schema.parse(value);
}
export function buildSessionsIndexFrames({snapshot,subscriptionId,seq,fromSeq=0,sentAt,deltas,deliveryKind='initial',logicalFrameOrdinal=1,logicalFrameId=randomUUID()}){
 if(typeof subscriptionId!=='string'||!subscriptionId||!Number.isSafeInteger(seq)||seq<0||!Number.isSafeInteger(fromSeq)||fromSeq<0||!Number.isFinite(sentAt))throw Error('Invalid sessions-index envelope');
 const state=sessionsIndexSnapshotSchema.parse(snapshot);
 const topic='sessions-index/'+state.workspaceId;
 const frame=sessionsIndexTopicFrameSchema.parse({topic,subscriptionId,fromSeq,toSeq:seq,sentAt,
  payload:deltas?{kind:'deltas',deltas}:{kind:'snapshot',snapshot:state}});
 return encodeTopicWireFrames(frame,{deliveryKind,topic,subscriptionId,logicalFrameId,logicalFrameOrdinal,
  measurePhysicalFrameBytes:wire=>measureTopicNotificationEnvelopeBytes(wire).maxBytes}).map(wire=>sessionsIndexTopicWireFrameSchema.parse(wire));
}

// The v4 conversation topic mirrors the sessions-index physical envelope: the
// original schemas/encoder validate and fragment adapter-supplied snapshots.
export function buildConversationFrames({snapshot,subscriptionId,seq,fromSeq=0,sentAt,deltas,deliveryKind='initial',logicalFrameOrdinal=1,logicalFrameId=randomUUID()}){
 if(typeof subscriptionId!=='string'||!subscriptionId||!Number.isSafeInteger(seq)||seq<0||!Number.isSafeInteger(fromSeq)||fromSeq<0||!Number.isFinite(sentAt))throw Error('Invalid conversation envelope');
 const state=conversationSnapshotSchema.parse(snapshot);
 const topic='conversation/'+state.sessionId;
 const frame=conversationTopicFrameSchema.parse({topic,subscriptionId,fromSeq,toSeq:seq,sentAt,
  payload:deltas?{kind:'deltas',deltas}:{kind:'snapshot',snapshot:state}});
 return encodeTopicWireFrames(frame,{deliveryKind,topic,subscriptionId,logicalFrameId,logicalFrameOrdinal,
  measurePhysicalFrameBytes:wire=>measureTopicNotificationEnvelopeBytes(wire).maxBytes}).map(wire=>conversationTopicWireFrameSchema.parse(wire));
}

export function projectWorkspaceConfig({workspaceId,epoch,settings,slashCommands=[]}){
 return workspaceConfigSnapshotSchema.parse({protocolVersion:1,workspaceId,logEpoch:epoch,
  config:{configOptions:settingsToConfigOptions(settings),slashCommands}});
}
export function buildWorkspaceConfigFrames({snapshot,subscriptionId,seq,fromSeq=0,sentAt,deltas,deliveryKind='initial',logicalFrameOrdinal=1,logicalFrameId=randomUUID()}){
 if(typeof subscriptionId!=='string'||!subscriptionId||!Number.isSafeInteger(seq)||seq<0||!Number.isSafeInteger(fromSeq)||fromSeq<0||!Number.isFinite(sentAt))throw Error('Invalid workspace-config envelope');
 const state=workspaceConfigSnapshotSchema.parse(snapshot),topic='workspace-config/'+state.workspaceId;
 const frame=workspaceConfigTopicFrameSchema.parse({topic,subscriptionId,fromSeq,toSeq:seq,sentAt,
  payload:deltas?{kind:'deltas',deltas}:{kind:'snapshot',snapshot:state}});
 return encodeTopicWireFrames(frame,{deliveryKind,topic,subscriptionId,logicalFrameId,logicalFrameOrdinal,
  measurePhysicalFrameBytes:wire=>measureTopicNotificationEnvelopeBytes(wire).maxBytes}).map(wire=>workspaceConfigTopicWireFrameSchema.parse(wire));
}

export function projectTaskSnapshot({snapshot,meta}){
 const source=gloomSessionStateSnapshotSchema.parse(snapshot);
 const messages=coalesceConsecutiveGloomAssistants(getGloomUserVisibleMessages(source.messages,{target:source.projection.target}).map(message=>mapOriginalTaskMessage(message)));
 const runtime={
  ...(source.runtime.activeTurnKind?{activeTurnKind:source.runtime.activeTurnKind}:{}),
  ...(contextUsageFromProjection(source.projection)?{contextUsage:contextUsageFromProjection(source.projection)}:{}),
  ...(source.projection.pendingPermissions.length?{pendingPermissions:source.projection.pendingPermissions.map(permission=>pendingPermissionToStreamEvent(source.session.sessionId,permission))}:{}),
  ...(source.todos?{plan:sessionTodosToPlanSteps(source.todos)}:{}),
  ...(source.goalStats?{goalStats:sessionGoalStatsToRuntime(source.goalStats)}:{}),
  ...(source.todoGroups?{todoGroups:sessionTodoGroupsToRuntime(source.todoGroups)}:{}),
 };
 const result={meta,messages,runtime,history:{truncatedBefore:false,totalMessages:messages.length},configOptions:settingsToConfigOptions(source.settings),
  ...(source.slashCommands?{slashCommands:source.slashCommands}:{})};
 gloomSessionFileSchema.parse(result);
 return result;
}
