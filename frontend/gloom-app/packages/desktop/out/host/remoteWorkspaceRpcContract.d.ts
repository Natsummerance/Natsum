import type { IServiceAccessor } from "@gloom/services";
export declare const REMOTE_WORKSPACE_RPC_CONTRACT_VERSION: 1;
export declare const REMOTE_WORKSPACE_RPC_CHANNELS: readonly ["fileService", "genUiService", "gitService", "gitCheckpointService", "systemService", "terminalService", "settingService", "onboardingRecordService", "credentialService", "broadcastService", "gloomTaskService", "gloomAgentService", "gloomSessionService", "conversationShareService", "botsService", "fileWatcherService", "oauthService", "providerSettingsService", "modelSelectionService", "mediaPreviewService", "sourceServerWorkspaceService", "usageStatsService", "codingPlanSubscriptionService", "clientScenesService", "skillsService", "skillSyncService", "mcpSyncService", "pluginSyncService", "userConfigSyncService", "pluginsService", "pluginManagementService", "subagentsService", "commandsService", "hooksService", "memoryService", "outputStyleService", "settingsSyncService", "promptAttachmentTransferService"];
/**
 * 合同内的 channel 一律按“远端必须提供”收口：IServiceAccessor 上可选的 mediaPreviewService
 * 经 assertRemoteWorkspaceRpcContract 校验后也是必有的，类型上同步去掉可选性。
 */
export type RemoteWorkspaceRpcContract = {
    readonly [K in (typeof REMOTE_WORKSPACE_RPC_CHANNELS)[number]]: NonNullable<IServiceAccessor[K]>;
};
export declare function assertRemoteWorkspaceRpcContract(value: Partial<IServiceAccessor>): asserts value is Partial<IServiceAccessor> & RemoteWorkspaceRpcContract;
//# sourceMappingURL=remoteWorkspaceRpcContract.d.ts.map