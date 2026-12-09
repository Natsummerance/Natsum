import { ServiceCollection, IClientConfigService, IProjectService, type IServiceAccessor } from "@gloom/services";
import type { RemoteTarget } from "@gloom/shared";
export declare const REMOTE_WORKSPACE_RPC_REGISTRATIONS: readonly [["fileService", any], ["genUiService", any], ["mediaPreviewService", any], ["gitService", any], ["gitCheckpointService", any], ["systemService", any], ["terminalService", any], ["settingService", any], ["onboardingRecordService", any], ["credentialService", any], ["broadcastService", any], ["gloomTaskService", any], ["gloomAgentService", any], ["gloomSessionService", any], ["conversationShareService", any], ["botsService", any], ["fileWatcherService", any], ["oauthService", any], ["providerSettingsService", any], ["modelSelectionService", any], ["sourceServerWorkspaceService", any], ["usageStatsService", any], ["codingPlanSubscriptionService", any], ["clientScenesService", any], ["skillsService", any], ["skillSyncService", any], ["mcpSyncService", any], ["pluginSyncService", any], ["userConfigSyncService", any], ["pluginsService", any], ["pluginManagementService", any], ["subagentsService", any], ["commandsService", any], ["hooksService", any], ["memoryService", any], ["outputStyleService", any], ["settingsSyncService", any], ["promptAttachmentTransferService", any]];
export declare function resolveServerProjectService(params: {
    connectionServices: IServiceAccessor;
    serverId: string;
    virtualProjects?: boolean;
    sourceServices?: ServiceCollection;
}): IProjectService;
export declare function createServerRemoteWorkspaceServiceCollection(params: {
    clientConfigService: IClientConfigService;
    connectionServices: IServiceAccessor;
    virtualProjects?: boolean;
    serverId?: string;
    targetKind: RemoteTarget["kind"];
    /** 本机 Local Host 服务；提供 Provider Provisioning Source，缺失时 Provisioning 按 unsupported 处理。 */
    sourceServices?: ServiceCollection;
}): ServiceCollection;
//# sourceMappingURL=remoteWorkspaceServiceCollection.d.ts.map