export const REMOTE_WORKSPACE_RPC_CONTRACT_VERSION = 1;
export const REMOTE_WORKSPACE_RPC_CHANNELS = [
    "fileService",
    "genUiService",
    "gitService",
    "gitCheckpointService",
    "systemService",
    "terminalService",
    "settingService",
    "onboardingRecordService",
    "credentialService",
    "broadcastService",
    "gloomTaskService",
    "gloomAgentService",
    "gloomSessionService",
    "conversationShareService",
    "botsService",
    "fileWatcherService",
    "oauthService",
    "providerSettingsService",
    "modelSelectionService",
    "mediaPreviewService",
    "sourceServerWorkspaceService",
    "usageStatsService",
    "codingPlanSubscriptionService",
    "clientScenesService",
    "skillsService",
    "skillSyncService",
    "mcpSyncService",
    "pluginSyncService",
    "userConfigSyncService",
    "pluginsService",
    "pluginManagementService",
    "subagentsService",
    "commandsService",
    "hooksService",
    "memoryService",
    "outputStyleService",
    "settingsSyncService",
    "promptAttachmentTransferService",
];
export function assertRemoteWorkspaceRpcContract(value) {
    const missing = REMOTE_WORKSPACE_RPC_CHANNELS.filter((channel) => {
        const service = value[channel];
        return (typeof service !== "object" || service === null) && typeof service !== "function";
    });
    if (missing.length > 0) {
        throw new Error(`Remote workspace RPC v${REMOTE_WORKSPACE_RPC_CONTRACT_VERSION} channel 不完整: ${missing.join(", ")}`);
    }
}
//# sourceMappingURL=remoteWorkspaceRpcContract.js.map