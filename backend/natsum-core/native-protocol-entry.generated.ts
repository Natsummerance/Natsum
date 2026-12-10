// Generated from pinned original AgentFacade expressions; edit the build extractor.
import {gloomProtocolMethods,resolveWorkspaceKey,gloomSessionSubagentsResultSchema,sessionDebugSnapshotSchema,gloomWorkspaceHookTrustGrantResultSchema,gloomPluginsListResultSchema,gloomSkillsReferenceCatalogResultSchema,gloomMcpUiOpenInstanceResultSchema,gloomMcpUiResourceSubscriptionResultSchema as mcpUiEmptyResultSchema,gloomMcpUiCloseInstanceResultSchema,gloomMcpReadResourceResultSchema,gloomMcpUiCallToolResultSchema,gloomMcpUiCancelCallResultSchema,gloomMcpUiReadResourceResultSchema,gloomMcpUiListResourcesResultSchema,gloomMcpUiListResourceTemplatesResultSchema,gloomMcpUiResourceSubscriptionResultSchema,gloomMcpUiRegisterAppToolsResultSchema,gloomMcpUiUnregisterAppToolsResultSchema,gloomMcpUiAppToolAcceptedResultSchema,gloomPluginsListUiSurfacesResultSchema,gloomWorkflowsListResultSchema,gloomWorkflowsGetResultSchema,gloomWorkflowsUpdateMetaResultSchema,gloomWorkflowsDeleteResultSchema,gloomWorkflowsRunsResultSchema,gloomWorkflowsMoveResultSchema,gloomWorkflowsSaveResultSchema,gloomWorkflowsForRunResultSchema,gloomPluginsResolveSuggestedReferenceResultSchema,gloomPluginsMarketplaceMutationResultSchema,gloomPluginsInstallResultSchema,gloomPluginsCancelOperationResultSchema,gloomPluginsUninstallResultSchema,gloomPluginsRestoreBuiltinResultSchema,gloomPluginsConfigureResultSchema,gloomPluginsValidateResultSchema,gloomPluginsDescribeResultSchema,gloomPluginsSetEnabledResultSchema,gloomPluginsWorkspaceTrustResultSchema} from "../../frontend/gloom-app/packages/shared/src/index.ts";
import {v4AttachmentReadParamsSchema,V4_METHODS,v4AttachmentReadResultSchema,v4ConversationAttachmentReadParamsSchema,v4ConversationAttachmentReadResultSchema,v4ConversationAttachmentStatParamsSchema,v4ConversationAttachmentStatResultSchema,v4ConversationRowsRangeResultSchema,v4ConversationPlansResultSchema,v4ConversationWorkflowRunEventsResultSchema,v4ConversationWorkflowRunsResultSchema,v4ConversationWorkflowRunArtifactsResultSchema,v4ConversationWorkflowRunArtifactDataResultSchema,v4ConversationWorkflowRunArtifactReadResultSchema,v4ConversationWorkflowRunWorkspaceResultSchema,v4ConversationWorkflowRunNodeResultResultSchema,v4ConversationFileChangesResultSchema,v4ConversationFileRewindPreviewResultSchema} from "../../frontend/gloom-app/packages/shared/src/gloom-protocol-v4/index.ts";
function buildWorkspaceRef(params: GloomAgentWorkspaceTarget): GloomWorkspaceRef {
  return {
    workspacePath: params.workspacePath,
    workspaceIdentity: params.workspaceIdentity,
    remoteSessionId: params.remoteSessionId,
    workspaceKey: resolveWorkspaceKey(params),
  };
}
function savedWorkflowScopeParam(params: GloomAgentSavedWorkflowTarget): {
  scope?: GloomSavedWorkflowScope;
} {
  return params.scope === undefined ? {} : { scope: params.scope };
}
function coldResumeWorkspace(params: GloomAgentWorkspaceTarget): {
  workspace?: GloomWorkspaceRef;
} {
  return params.remoteSessionId ? {} : { workspace: buildWorkspaceRef(params) };
}
import {parseCommandEnvelope,clientHelloSchema} from '../../frontend/gloom-app/packages/shared/src/gloom-protocol-v4/index.ts';
import {gloomSessionImportHistorySchema} from '../../frontend/gloom-app/packages/shared/src/gloom-protocol/index.ts';
export function validateNativeImport(value){return gloomSessionImportHistorySchema.parse(value);}
import {sessionsIndexReconcileResultSchema} from '../../frontend/gloom-app/packages/shared/src/gloom-protocol-v4/sessions-index.ts';
export function validateNativeReconcile(value){return sessionsIndexReconcileResultSchema.parse(value);}
import {gloomWorkspaceGenerateTextParamsSchema,gloomWorkspaceGenerateTextResultSchema} from '../../frontend/gloom-app/packages/shared/src/gloom-protocol/index.ts';
export function validateWorkspaceTextRequest(value){return gloomWorkspaceGenerateTextParamsSchema.parse(value);}
export function validateWorkspaceTextResult(value){return gloomWorkspaceGenerateTextResultSchema.parse(value);}
export function validateNativeCommand({envelope,workspace}){const value={...envelope,workspace};const result=parseCommandEnvelope(value);if(!result.ok)throw result.error;return result.envelope;}
export function validateNativeClientHello(value){return clientHelloSchema.parse(value); }
export const originalNativeMethods={
"listSessionSubagents":{protocol:gloomProtocolMethods.sessionSubagents,sourceLine:5016,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          sessionId: params.sessionId,
          endedCursor: params.endedCursor,
          endedLimit: params.endedLimit ?? 20,
        };},decode:(value)=>{value=gloomSessionSubagentsResultSchema.parse(value);return value;}},
"readSessionDebug":{protocol:gloomProtocolMethods.sessionDebug,sourceLine:5202,encode:(params)=>{const workspace=buildWorkspaceRef(params);return { sessionId: params.sessionId };},decode:(value)=>{value=sessionDebugSnapshotSchema.parse(value);return value;}},
"grantWorkspaceHookTrust":{protocol:gloomProtocolMethods.workspaceHookTrustGrant,sourceLine:5294,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          workspace: buildWorkspaceRef(params),
          bundleDigest: params.bundleDigest,
          hookDeclarationDigest: params.hookDeclarationDigest,
        };},decode:(value)=>{value=gloomWorkspaceHookTrustGrantResultSchema.parse(value);return value;}},
"listPlugins":{protocol:gloomProtocolMethods.pluginsList,sourceLine:5386,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
            workspace: buildWorkspaceRef(params),
            ...(params.configScope ? { configScope: params.configScope } : {}),
          };},decode:(value)=>{value=gloomPluginsListResultSchema.parse(value);return value;}},
"getSkillReferenceCatalog":{protocol:gloomProtocolMethods.skillsReferenceCatalog,sourceLine:5429,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          workspace: buildWorkspaceRef(params),
          ...(params.sessionId ? { sessionId: params.sessionId } : {}),
        };},decode:(value)=>{value=gloomSkillsReferenceCatalogResultSchema.parse(value);return value;}},
"openMcpUiInstance":{protocol:gloomProtocolMethods.mcpUiOpenInstance,sourceLine:5443,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          workspace: buildWorkspaceRef(params),
          sessionId: params.sessionId,
          pluginId: params.pluginId,
          serverName: params.serverName,
          scopeId: params.scopeId,
          accountContext: params.accountContext,
          resourceUri: params.resourceUri,
          ownerWebContentsId: params.ownerWebContentsId,
        };},decode:(value)=>{value=gloomMcpUiOpenInstanceResultSchema.parse(value);return value;}},
"validateMcpUiInstance":{protocol:gloomProtocolMethods.mcpUiValidateInstance,sourceLine:5460,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          workspace: buildWorkspaceRef(params),
          sessionId: params.sessionId,
          pluginId: params.pluginId,
          serverName: params.serverName,
          instance: params.instance,
        };},decode:(value)=>{value=mcpUiEmptyResultSchema.parse(value);return undefined;}},
"recycleMcpUiInstance":{protocol:gloomProtocolMethods.mcpUiCloseInstance,sourceLine:5474,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          workspace: buildWorkspaceRef(params),
          sessionId: params.sessionId,
          pluginId: params.pluginId,
          serverName: params.serverName,
          instance: params.instance,
          onlyIfIdle: true,
        };},decode:(value)=>{value=gloomMcpUiCloseInstanceResultSchema.parse(value);return value.closed;}},
"closeMcpUiInstance":{protocol:gloomProtocolMethods.mcpUiCloseInstance,sourceLine:5490,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          workspace: buildWorkspaceRef(params),
          sessionId: params.sessionId,
          pluginId: params.pluginId,
          serverName: params.serverName,
          instance: params.instance,
        };},decode:(value)=>{value=gloomMcpUiCloseInstanceResultSchema.parse(value);return undefined;}},
"readMcpResource":{protocol:gloomProtocolMethods.mcpReadResource,sourceLine:5504,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          workspace: buildWorkspaceRef(params),
          sessionId: params.sessionId,
          instance: params.instance,
          pluginId: params.pluginId,
          serverName: params.serverName,
          uri: params.uri,
        };},decode:(value)=>{value=gloomMcpReadResourceResultSchema.parse(value);return value;}},
"callMcpToolForUi":{protocol:gloomProtocolMethods.mcpUiCallTool,sourceLine:5554,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          workspace: buildWorkspaceRef(params),
          sessionId: params.sessionId,
          instance: params.instance,
          pluginId: params.pluginId,
          serverName: params.serverName,
          toolName: params.toolName,
          ...(params.arguments ? { arguments: params.arguments } : {}),
          callId: params.callId,
        };},decode:(value)=>{value=gloomMcpUiCallToolResultSchema.parse(value);return value;}},
"cancelMcpToolCallForUi":{protocol:gloomProtocolMethods.mcpUiCancelCall,sourceLine:5572,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          workspace: buildWorkspaceRef(params),
          sessionId: params.sessionId,
          instance: params.instance,
          pluginId: params.pluginId,
          serverName: params.serverName,
          callId: params.callId,
        };},decode:(value)=>{value=gloomMcpUiCancelCallResultSchema.parse(value);return value;}},
"readMcpResourceForUi":{protocol:gloomProtocolMethods.mcpUiReadResource,sourceLine:5588,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          workspace: buildWorkspaceRef(params),
          sessionId: params.sessionId,
          instance: params.instance,
          pluginId: params.pluginId,
          serverName: params.serverName,
          uri: params.uri,
        };},decode:(value)=>{value=gloomMcpUiReadResourceResultSchema.parse(value);return value;}},
"listMcpResourcesForUi":{protocol:gloomProtocolMethods.mcpUiListResources,sourceLine:5605,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          workspace: buildWorkspaceRef(params),
          sessionId: params.sessionId,
          instance: params.instance,
          pluginId: params.pluginId,
          serverName: params.serverName,
          ...(params.cursor ? { cursor: params.cursor } : {}),
        };},decode:(value)=>{value=gloomMcpUiListResourcesResultSchema.parse(value);return value;}},
"listMcpResourceTemplatesForUi":{protocol:gloomProtocolMethods.mcpUiListResourceTemplates,sourceLine:5621,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          workspace: buildWorkspaceRef(params),
          sessionId: params.sessionId,
          instance: params.instance,
          pluginId: params.pluginId,
          serverName: params.serverName,
          ...(params.cursor ? { cursor: params.cursor } : {}),
        };},decode:(value)=>{value=gloomMcpUiListResourceTemplatesResultSchema.parse(value);return value;}},
"subscribeMcpResourceForUi":{protocol:gloomProtocolMethods.mcpUiSubscribeResource,sourceLine:5637,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          workspace: buildWorkspaceRef(params),
          sessionId: params.sessionId,
          instance: params.instance,
          pluginId: params.pluginId,
          serverName: params.serverName,
          scopeId: params.scopeId,
          generation: params.generation,
          uri: params.uri,
        };},decode:(value)=>{value=gloomMcpUiResourceSubscriptionResultSchema.parse(value);return undefined;}},
"unsubscribeMcpResourceForUi":{protocol:gloomProtocolMethods.mcpUiUnsubscribeResource,sourceLine:5656,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          workspace: buildWorkspaceRef(params),
          sessionId: params.sessionId,
          instance: params.instance,
          pluginId: params.pluginId,
          serverName: params.serverName,
          scopeId: params.scopeId,
          generation: params.generation,
          uri: params.uri,
        };},decode:(value)=>{value=gloomMcpUiResourceSubscriptionResultSchema.parse(value);return undefined;}},
"registerAppToolsForUi":{protocol:gloomProtocolMethods.mcpUiRegisterAppTools,sourceLine:5674,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          workspace: buildWorkspaceRef(params),
          sessionId: params.sessionId,
          instance: params.instance,
          pluginId: params.pluginId,
          serverName: params.serverName,
          scopeId: params.scopeId,
          generation: params.generation,
          tools: params.tools,
        };},decode:(value)=>{value=gloomMcpUiRegisterAppToolsResultSchema.parse(value);return value;}},
"unregisterAppToolsForUi":{protocol:gloomProtocolMethods.mcpUiUnregisterAppTools,sourceLine:5692,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          workspace: buildWorkspaceRef(params),
          sessionId: params.sessionId,
          instance: params.instance,
          pluginId: params.pluginId,
          serverName: params.serverName,
          scopeId: params.scopeId,
          generation: params.generation,
        };},decode:(value)=>{value=gloomMcpUiUnregisterAppToolsResultSchema.parse(value);return value;}},
"claimAppToolCallForUi":{protocol:gloomProtocolMethods.mcpUiClaimAppToolCall,sourceLine:5709,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          workspace: buildWorkspaceRef(params),
          sessionId: params.sessionId,
          instance: params.instance,
          pluginId: params.pluginId,
          serverName: params.serverName,
          scopeId: params.scopeId,
          generation: params.generation,
          callId: params.callId,
        };},decode:(value)=>{value=gloomMcpUiAppToolAcceptedResultSchema.parse(value);return value;}},
"resolveAppToolCallForUi":{protocol:gloomProtocolMethods.mcpUiResolveAppToolCall,sourceLine:5727,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          workspace: buildWorkspaceRef(params),
          sessionId: params.sessionId,
          instance: params.instance,
          pluginId: params.pluginId,
          serverName: params.serverName,
          scopeId: params.scopeId,
          generation: params.generation,
          callId: params.callId,
          ...(params.result ? { result: params.result } : {}),
          ...(params.error ? { error: params.error } : {}),
        };},decode:(value)=>{value=gloomMcpUiAppToolAcceptedResultSchema.parse(value);return value;}},
"listPluginUiSurfaces":{protocol:gloomProtocolMethods.pluginsListUiSurfaces,sourceLine:5747,encode:(params)=>{const workspace=buildWorkspaceRef(params);return { workspace: buildWorkspaceRef(params) };},decode:(value)=>{value=gloomPluginsListUiSurfacesResultSchema.parse(value);return value;}},
"listSavedWorkflows":{protocol:gloomProtocolMethods.workflowsList,sourceLine:5762,encode:(params)=>{const workspace=buildWorkspaceRef(params);return { workspace, ...savedWorkflowScopeParam(params) };},decode:(value)=>{value=gloomWorkflowsListResultSchema.parse(value);return value;}},
"getSavedWorkflow":{protocol:gloomProtocolMethods.workflowsGet,sourceLine:5771,encode:(params)=>{const workspace=buildWorkspaceRef(params);return { workspace, name: params.name, ...savedWorkflowScopeParam(params) };},decode:(value)=>{value=gloomWorkflowsGetResultSchema.parse(value);return value;}},
"updateSavedWorkflowMeta":{protocol:gloomProtocolMethods.workflowsUpdateMeta,sourceLine:5780,encode:(params)=>{const workspace=buildWorkspaceRef(params);return { workspace, name: params.name, meta: params.meta, ...savedWorkflowScopeParam(params) };},decode:(value)=>{value=gloomWorkflowsUpdateMetaResultSchema.parse(value);return value;}},
"deleteSavedWorkflow":{protocol:gloomProtocolMethods.workflowsDelete,sourceLine:5789,encode:(params)=>{const workspace=buildWorkspaceRef(params);return { workspace, name: params.name, ...savedWorkflowScopeParam(params) };},decode:(value)=>{value=gloomWorkflowsDeleteResultSchema.parse(value);return value;}},
"listSavedWorkflowRuns":{protocol:gloomProtocolMethods.workflowsRuns,sourceLine:5798,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          workspace,
          ...(params.name === undefined ? {} : { name: params.name }),
          limit: params.limit,
          ...savedWorkflowScopeParam(params),
        };},decode:(value)=>{value=gloomWorkflowsRunsResultSchema.parse(value);return value;}},
"moveSavedWorkflow":{protocol:gloomProtocolMethods.workflowsMove,sourceLine:5815,encode:(params)=>{const workspace=buildWorkspaceRef(params);return { workspace: buildWorkspaceRef(params), name: params.name };},decode:(value)=>{value=gloomWorkflowsMoveResultSchema.parse(value);return value;}},
"saveSavedWorkflowFromRun":{protocol:gloomProtocolMethods.workflowsSave,sourceLine:5827,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          workspace: buildWorkspaceRef(params),
          runId: params.runId,
          name: params.name,
          meta: params.meta,
          ...(params.scope === undefined ? {} : { scope: params.scope }),
          ...(params.overwrite === undefined ? {} : { overwrite: params.overwrite }),
        };},decode:(value)=>{value=gloomWorkflowsSaveResultSchema.parse(value);return value;}},
"findSavedWorkflowForRun":{protocol:gloomProtocolMethods.workflowsForRun,sourceLine:5843,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          workspace: buildWorkspaceRef(params),
          runId: params.runId,
          ...(params.candidates === undefined ? {} : { candidates: [...params.candidates] }),
        };},decode:(value)=>{value=gloomWorkflowsForRunResultSchema.parse(value);return value;}},
"resolveSuggestedPluginReference":{protocol:gloomProtocolMethods.pluginsResolveSuggestedReference,sourceLine:5856,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          workspace: buildWorkspaceRef(params),
          stableId: params.stableId,
          operationId: params.operationId,
          clientMode: params.clientMode,
          deliveryKind: params.deliveryKind,
        };},decode:(value)=>{value=gloomPluginsResolveSuggestedReferenceResultSchema.parse(value);return value;}},
"addPluginMarketplace":{protocol:gloomProtocolMethods.pluginsMarketplaceAdd,sourceLine:5924,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          workspace: buildWorkspaceRef(params),
          source: params.source,
          ...(params.dryRun !== undefined ? { dryRun: params.dryRun } : {}),
          ...(params.operationId ? { operationId: params.operationId } : {}),
        };},decode:(value)=>{value=gloomPluginsMarketplaceMutationResultSchema.parse(value);return value;}},
"removePluginMarketplace":{protocol:gloomProtocolMethods.pluginsMarketplaceRemove,sourceLine:5939,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          workspace: buildWorkspaceRef(params),
          marketplace: params.marketplace,
        };},decode:(value)=>{value=gloomPluginsMarketplaceMutationResultSchema.parse(value);return value;}},
"updatePluginMarketplace":{protocol:gloomProtocolMethods.pluginsMarketplaceUpdate,sourceLine:5952,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          workspace: buildWorkspaceRef(params),
          ...(params.marketplace ? { marketplace: params.marketplace } : {}),
          ...(params.operationId ? { operationId: params.operationId } : {}),
        };},decode:(value)=>{value=gloomPluginsMarketplaceMutationResultSchema.parse(value);return value;}},
"installPlugin":{protocol:gloomProtocolMethods.pluginsInstall,sourceLine:5966,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          workspace: buildWorkspaceRef(params),
          pluginName: params.pluginName,
          marketplace: params.marketplace,
          ...(params.scope ? { scope: params.scope } : {}),
          ...(params.dryRun !== undefined ? { dryRun: params.dryRun } : {}),
          ...(params.operationId ? { operationId: params.operationId } : {}),
        };},decode:(value)=>{value=gloomPluginsInstallResultSchema.parse(value);return value;}},
"cancelPluginOperation":{protocol:gloomProtocolMethods.pluginsCancelOperation,sourceLine:5983,encode:(params)=>{const workspace=buildWorkspaceRef(params);return { operationId: params.operationId };},decode:(value)=>{value=gloomPluginsCancelOperationResultSchema.parse(value);return value;}},
"uninstallPlugin":{protocol:gloomProtocolMethods.pluginsUninstall,sourceLine:5993,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          workspace: buildWorkspaceRef(params),
          ...(params.pluginId ? { pluginId: params.pluginId } : {}),
          ...(params.pluginName ? { pluginName: params.pluginName } : {}),
          ...(params.marketplace ? { marketplace: params.marketplace } : {}),
          ...(params.removeCache !== undefined ? { removeCache: params.removeCache } : {}),
        };},decode:(value)=>{value=gloomPluginsUninstallResultSchema.parse(value);return value;}},
"updatePlugin":{protocol:gloomProtocolMethods.pluginsUpdate,sourceLine:6009,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          workspace: buildWorkspaceRef(params),
          ...(params.pluginId ? { pluginId: params.pluginId } : {}),
          ...(params.marketplace ? { marketplace: params.marketplace } : {}),
        };},decode:(value)=>{value=gloomPluginsInstallResultSchema.parse(value);return value;}},
"restoreBuiltinPlugin":{protocol:gloomProtocolMethods.pluginsRestoreBuiltin,sourceLine:6023,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          workspace: buildWorkspaceRef(params),
          pluginId: params.pluginId,
        };},decode:(value)=>{value=gloomPluginsRestoreBuiltinResultSchema.parse(value);return value;}},
"configurePlugin":{protocol:gloomProtocolMethods.pluginsConfigure,sourceLine:6036,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          workspace: buildWorkspaceRef(params),
          pluginId: params.pluginId,
          options: params.options,
          ...(params.clearOptionKeys?.length ? { clearOptionKeys: params.clearOptionKeys } : {}),
          ...(params.scope ? { scope: params.scope } : {}),
          ...(params.dryRun !== undefined ? { dryRun: params.dryRun } : {}),
        };},decode:(value)=>{value=gloomPluginsConfigureResultSchema.parse(value);return value;}},
"resetPluginConfig":{protocol:gloomProtocolMethods.pluginsResetConfig,sourceLine:6053,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          workspace: buildWorkspaceRef(params),
          pluginId: params.pluginId,
          ...(params.scope ? { scope: params.scope } : {}),
        };},decode:(value)=>{value=gloomPluginsConfigureResultSchema.parse(value);return value;}},
"validatePlugin":{protocol:gloomProtocolMethods.pluginsValidate,sourceLine:6067,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          workspace: buildWorkspaceRef(params),
          ...(params.pluginName ? { pluginName: params.pluginName } : {}),
          ...(params.marketplace ? { marketplace: params.marketplace } : {}),
          ...(params.source ? { source: params.source } : {}),
        };},decode:(value)=>{value=gloomPluginsValidateResultSchema.parse(value);return value;}},
"describePlugin":{protocol:gloomProtocolMethods.pluginsDescribe,sourceLine:6082,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          workspace: buildWorkspaceRef(params),
          marketplace: params.marketplace,
          pluginName: params.pluginName,
        };},decode:(value)=>{value=gloomPluginsDescribeResultSchema.parse(value);return value;}},
"setPluginEnabled":{protocol:gloomProtocolMethods.pluginsSetEnabled,sourceLine:6096,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          workspace: buildWorkspaceRef(params),
          pluginId: params.pluginId,
          enabled: params.enabled,
          ...(params.operationId ? { operationId: params.operationId } : {}),
          ...(params.scope ? { scope: params.scope } : {}),
        };},decode:(value)=>{value=gloomPluginsSetEnabledResultSchema.parse(value);return value;}},
"setWorkspacePluginTrust":{protocol:gloomProtocolMethods.pluginsWorkspaceTrust,sourceLine:6112,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          workspace: buildWorkspaceRef(params),
          pluginRoot: params.pluginRoot,
          declarationDigest: params.declarationDigest,
          trusted: params.trusted,
        };},decode:(value)=>{value=gloomPluginsWorkspaceTrustResultSchema.parse(value);return value;}},
"attachmentReadV4":{protocol:V4_METHODS.attachmentRead,sourceLine:7408,encode:(params)=>{const workspace=buildWorkspaceRef(params);const trusted={clientMode:params.trustedClientMode};if(!['desktop-continuous','web-remote-replayable'].includes(trusted.clientMode))throw Error('Trusted client mode required');const residentOnly=params.residency==='resident-only';return v4AttachmentReadParamsSchema.parse({
        ...coldResumeWorkspace(params),
        sessionId: params.sessionId,
        ref: params.ref,
        ...(params.target ? { target: params.target } : {}),
        ...(params.attachmentIndex !== undefined
          ? { attachmentIndex: params.attachmentIndex }
          : {}),
        offset: params.offset,
        limit: params.limit,
      });},decode:(value)=>{value=v4AttachmentReadResultSchema.parse(value);return value;}},
"conversationAttachmentReadV4":{protocol:V4_METHODS.conversationAttachmentRead,sourceLine:7427,encode:(params)=>{const workspace=buildWorkspaceRef(params);const trusted={clientMode:params.trustedClientMode};if(!['desktop-continuous','web-remote-replayable'].includes(trusted.clientMode))throw Error('Trusted client mode required');const residentOnly=params.residency==='resident-only';return v4ConversationAttachmentReadParamsSchema.parse({
        ...coldResumeWorkspace(params),
        sessionId: params.sessionId,
        ref: params.ref,
        target: params.target,
        attachmentIndex: params.attachmentIndex,
        offset: params.offset,
        limit: params.limit,
      });},decode:(value)=>{value=v4ConversationAttachmentReadResultSchema.parse(value);return value;}},
"conversationAttachmentStatV4":{protocol:V4_METHODS.conversationAttachmentStat,sourceLine:7450,encode:(params)=>{const workspace=buildWorkspaceRef(params);const trusted={clientMode:params.trustedClientMode};if(!['desktop-continuous','web-remote-replayable'].includes(trusted.clientMode))throw Error('Trusted client mode required');const residentOnly=params.residency==='resident-only';return v4ConversationAttachmentStatParamsSchema.parse({
        ...coldResumeWorkspace(params),
        sessionId: params.sessionId,
        ref: params.ref,
        target: params.target,
        attachmentIndex: params.attachmentIndex,
      });},decode:(value)=>{value=v4ConversationAttachmentStatResultSchema.parse(value);return value;}},
"conversationRowsRangeV4":{protocol:V4_METHODS.conversationRowsRange,sourceLine:7504,encode:(params)=>{const workspace=buildWorkspaceRef(params);const trusted={clientMode:params.trustedClientMode};if(!['desktop-continuous','web-remote-replayable'].includes(trusted.clientMode))throw Error('Trusted client mode required');const residentOnly=params.residency==='resident-only';return {
          ...coldResumeWorkspace(params),
          sessionId: params.sessionId,
          clientMode: trusted.clientMode,
          ...(params.beforeRowId !== undefined ? { beforeRowId: params.beforeRowId } : {}),
          limit: params.limit,
          ...(residentOnly ? { residency: "resident-only" as const } : {}),
        };},decode:(value)=>{value=v4ConversationRowsRangeResultSchema.parse(value);return value;}},
"conversationPlansV4":{protocol:V4_METHODS.conversationPlans,sourceLine:7526,encode:(params)=>{const workspace=buildWorkspaceRef(params);return { ...coldResumeWorkspace(params), sessionId: params.sessionId };},decode:(value)=>{value=v4ConversationPlansResultSchema.parse(value);return value;}},
"conversationWorkflowRunEventsV4":{protocol:V4_METHODS.conversationWorkflowRunEvents,sourceLine:7561,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          ...coldResumeWorkspace(params),
          sessionId: params.sessionId,
          runId: params.runId,
          ...(params.afterSequence !== undefined ? { afterSequence: params.afterSequence } : {}),
          ...(params.limit !== undefined ? { limit: params.limit } : {}),
        };},decode:(value)=>{value=v4ConversationWorkflowRunEventsResultSchema.parse(value);return value;}},
"conversationWorkflowRunsV4":{protocol:V4_METHODS.conversationWorkflowRuns,sourceLine:7577,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          ...coldResumeWorkspace(params),
          sessionId: params.sessionId,
          ...(params.limit !== undefined ? { limit: params.limit } : {}),
        };},decode:(value)=>{value=v4ConversationWorkflowRunsResultSchema.parse(value);return value;}},
"conversationWorkflowRunArtifactsV4":{protocol:V4_METHODS.conversationWorkflowRunArtifacts,sourceLine:7593,encode:(params)=>{const workspace=buildWorkspaceRef(params);return { ...coldResumeWorkspace(params), sessionId: params.sessionId, runId: params.runId };},decode:(value)=>{value=v4ConversationWorkflowRunArtifactsResultSchema.parse(value);return value;}},
"conversationWorkflowRunArtifactDataV4":{protocol:V4_METHODS.conversationWorkflowRunArtifactData,sourceLine:7606,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          ...coldResumeWorkspace(params),
          sessionId: params.sessionId,
          runId: params.runId,
          artifactId: params.artifactId,
          ...(params.afterSequence !== undefined ? { afterSequence: params.afterSequence } : {}),
          ...(params.limit !== undefined ? { limit: params.limit } : {}),
        };},decode:(value)=>{value=v4ConversationWorkflowRunArtifactDataResultSchema.parse(value);return value;}},
"conversationWorkflowRunArtifactReadV4":{protocol:V4_METHODS.conversationWorkflowRunArtifactRead,sourceLine:7626,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          ...coldResumeWorkspace(params),
          sessionId: params.sessionId,
          runId: params.runId,
          artifactId: params.artifactId,
          version: params.version,
          offset: params.offset,
          limit: params.limit,
        };},decode:(value)=>{value=v4ConversationWorkflowRunArtifactReadResultSchema.parse(value);return value;}},
"conversationWorkflowRunWorkspaceV4":{protocol:V4_METHODS.conversationWorkflowRunWorkspace,sourceLine:7647,encode:(params)=>{const workspace=buildWorkspaceRef(params);return { ...coldResumeWorkspace(params), sessionId: params.sessionId, runId: params.runId };},decode:(value)=>{value=v4ConversationWorkflowRunWorkspaceResultSchema.parse(value);return value;}},
"conversationWorkflowRunNodeResultV4":{protocol:V4_METHODS.conversationWorkflowRunNodeResult,sourceLine:7658,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          ...coldResumeWorkspace(params),
          sessionId: params.sessionId,
          runId: params.runId,
          siteId: params.siteId,
          ordinal: params.ordinal,
          ...(params.maxBytes !== undefined ? { maxBytes: params.maxBytes } : {}),
        };},decode:(value)=>{value=v4ConversationWorkflowRunNodeResultResultSchema.parse(value);return value;}},
"conversationFileChangesV4":{protocol:V4_METHODS.conversationFileChanges,sourceLine:7704,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          ...coldResumeWorkspace(params),
          sessionId: params.sessionId,
          target: params.target,
          baseRevision: params.baseRevision,
          baseLogEpoch: params.baseLogEpoch,
        };},decode:(value)=>{value=v4ConversationFileChangesResultSchema.parse(value);return value;}},
"conversationFileRewindPreviewV4":{protocol:V4_METHODS.conversationFileRewindPreview,sourceLine:7719,encode:(params)=>{const workspace=buildWorkspaceRef(params);return {
          ...coldResumeWorkspace(params),
          sessionId: params.sessionId,
          target: params.target,
          baseRevision: params.baseRevision,
          baseLogEpoch: params.baseLogEpoch,
        };},decode:(value)=>{value=v4ConversationFileRewindPreviewResultSchema.parse(value);return value;}}
};
export function encodeNativeProtocol({method,params}){const row=originalNativeMethods[method];if(!row)throw Error('Unknown original native method');return {method:row.protocol,params:row.encode(params)};}
export function decodeNativeProtocol({method,value}){const row=originalNativeMethods[method];if(!row)throw Error('Unknown original native method');return row.decode(value);}
