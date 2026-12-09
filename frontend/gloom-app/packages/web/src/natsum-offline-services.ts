import type { Root } from "@gloom/ui";
type IServiceAccessor = Parameters<typeof Root>[0]["services"];

/** Disconnected means unknown, not a successful request or an empty result. */
export class NatsumDisconnectedError extends Error {
  constructor(operation: string) {
    super(`Natsum 未连接：${operation} 不可用`);
    this.name = "NatsumDisconnectedError";
  }
}

const emptyEvent = () => ({ dispose() {} });
const unavailable = (operation: string) => async () => { throw new NatsumDisconnectedError(operation); };

function disconnectedService(name: string, overrides: Record<string, unknown> = {}) {
  return new Proxy(overrides, {
    get(target, property) {
      if (typeof property !== "string") return undefined;
      if (Object.hasOwn(target, property)) return target[property];
      if (/^onDynamic[A-Z]/.test(property)) return () => emptyEvent;
      if (/^on[A-Z]/.test(property)) return emptyEvent;
      return unavailable(`${name}.${property}`);
    },
  });
}

/** No network, filesystem, backend or persisted task/model state is accessed. */
export function createNatsumOfflineServices(): IServiceAccessor {
  const optional = new Set([
    "taskGroupService", "projectService", "managedWorktreeService", "managedWorktreeInventoryService",
    "remoteProjectService", "windowProjectDirectory", "mediaPreviewService", "cloudContentService",
    "marketingTouchService", "onboardingRecordService", "windowControllerService", "cuaPermissionService",
    "sourceServerManagementService", "deviceSyncStateService", "providerProvisioningStatusService",
    "extensionsService", "extensionViewsService", "extensionGrantsService", "voiceInputService",
    "genUiService", "pluginUiBridgeService", "pluginUiSamplingService", "pluginUiAppToolsService",
  ]);
  const overrides: Record<string, Record<string, unknown>> = {
    settingService: { get: async () => ({ locale: "zh-CN" }) },
    broadcastService: { send: unavailable("broadcastService.send") },
    oauthService: {
      restoreCachedSession: async () => null,
      restoreCachedSessionState: async () => ({ status: "signed-out" }),
      restoreSession: async () => null,
      getActiveProvider: async () => null,
    },
    gloomAgentService: { disposeAll: () => {} },
  };
  const cache = new Map<string, object>();
  return new Proxy({}, {
    get(_target, property) {
      if (typeof property !== "string") return undefined;
      if (optional.has(property)) return undefined;
      if (!cache.has(property)) cache.set(property, disconnectedService(property, overrides[property]));
      return cache.get(property);
    },
  }) as IServiceAccessor;
}
