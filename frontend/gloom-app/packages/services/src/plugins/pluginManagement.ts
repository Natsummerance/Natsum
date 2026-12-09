// 平台能力面收敛：设置页「插件管理」的薄服务接口。
//
// 背景：pluginManagementStore / usePluginUninstall 过去直接注入 IGloomAgentService，
// UI 层因此散布 13 个 plugins/* 旧协议词的消费点。收敛为独立薄 service 后，UI 只依赖
// 本接口；plugins/* 词表的 host 侧消费点收拢到 pluginManagementService 一处（插件的
// 事实源在 gloom-cli 进程，服务实现仍经 agent 协议往返——plugins 词表的收口归属
// 插件能力面自身的协议演进，不在会话 v4 词表范围内）。
// 注意与既有 IPluginsService（已 retired 的 marketplace pluginStore 通道）区分：
// 那套接口按 pluginName+marketplace 寻址且方法语义过时，不复用避免签名冲突。
import type { Event } from "@gloom/rpc";
import type {
  GloomPluginOperationProgressNotification,
  GloomPluginsConfigureResult,
  GloomPluginsCancelOperationResult,
  GloomPluginsDescribeResult,
  GloomPluginsInstallResult,
  GloomPluginsListResult,
  GloomPluginsMarketplaceMutationResult,
  GloomPluginsOverviewResult,
  GloomPluginsReferenceCatalogResult,
  GloomPluginsRestoreBuiltinResult,
  GloomPluginsSetEnabledResult,
  GloomPluginsWorkspaceTrustResult,
  GloomPluginsUninstallResult,
  GloomPluginsValidateResult,
} from "@gloom/shared";
import { ServiceChannels } from "@gloom/shared";
import { createServiceDescriptor } from "../descriptors.js";
import type {
  GloomAgentAddPluginMarketplaceParams,
  GloomAgentConfigurePluginParams,
  GloomAgentCancelPluginOperationParams,
  GloomAgentDescribePluginParams,
  GloomAgentInstallPluginParams,
  GloomAgentPluginReferenceCatalogParams,
  GloomAgentResolveSuggestedPluginReferenceParams,
  GloomAgentResetPluginConfigParams,
  GloomAgentPluginViewParams,
  GloomAgentRemovePluginMarketplaceParams,
  GloomAgentRestoreBuiltinPluginParams,
  GloomAgentSetPluginEnabledParams,
  GloomAgentSetWorkspacePluginTrustParams,
  GloomAgentUninstallPluginParams,
  GloomAgentUpdatePluginMarketplaceParams,
  GloomAgentUpdatePluginParams,
  GloomAgentValidatePluginParams,
} from "../gloom-agent/gloomAgentPluginParams.js";

export interface IPluginManagementService {
  listPlugins(params: GloomAgentPluginViewParams): Promise<GloomPluginsListResult>;
  /**
   * Plugin 对话引用 catalog：
   * 带 sessionId → session-owned 冻结 catalog；不带 → workspace 当前 catalog。
   * 实现路由到 workspace 级 agent client，不走插件管理独立进程。
   */
  getPluginReferenceCatalog(
    params: GloomAgentPluginReferenceCatalogParams,
  ): Promise<GloomPluginsReferenceCatalogResult>;
  resolveSuggestedPluginReference(
    params: GloomAgentResolveSuggestedPluginReferenceParams,
  ): Promise<import("@gloom/shared").GloomPluginsResolveSuggestedReferenceResult>;
  onDynamicPluginOperationProgress(
    operationId: string,
  ): Event<GloomPluginOperationProgressNotification>;
  getPluginsOverview(params: GloomAgentPluginViewParams): Promise<GloomPluginsOverviewResult>;
  addPluginMarketplace(
    params: GloomAgentAddPluginMarketplaceParams,
  ): Promise<GloomPluginsMarketplaceMutationResult>;
  removePluginMarketplace(
    params: GloomAgentRemovePluginMarketplaceParams,
  ): Promise<GloomPluginsMarketplaceMutationResult>;
  updatePluginMarketplace(
    params: GloomAgentUpdatePluginMarketplaceParams,
  ): Promise<GloomPluginsMarketplaceMutationResult>;
  installPlugin(params: GloomAgentInstallPluginParams): Promise<GloomPluginsInstallResult>;
  cancelPluginOperation(
    params: GloomAgentCancelPluginOperationParams,
  ): Promise<GloomPluginsCancelOperationResult>;
  uninstallPlugin(params: GloomAgentUninstallPluginParams): Promise<GloomPluginsUninstallResult>;
  updatePlugin(params: GloomAgentUpdatePluginParams): Promise<GloomPluginsInstallResult>;
  restoreBuiltinPlugin(
    params: GloomAgentRestoreBuiltinPluginParams,
  ): Promise<GloomPluginsRestoreBuiltinResult>;
  configurePlugin(params: GloomAgentConfigurePluginParams): Promise<GloomPluginsConfigureResult>;
  resetPluginConfig(
    params: GloomAgentResetPluginConfigParams,
  ): Promise<GloomPluginsConfigureResult>;
  validatePlugin(params: GloomAgentValidatePluginParams): Promise<GloomPluginsValidateResult>;
  describePlugin(params: GloomAgentDescribePluginParams): Promise<GloomPluginsDescribeResult>;
  setPluginEnabled(params: GloomAgentSetPluginEnabledParams): Promise<GloomPluginsSetEnabledResult>;
  /** 信任项目目录插件：只写目标 Host 的用户域记录，对之后新建的会话生效。 */
  setWorkspacePluginTrust(
    params: GloomAgentSetWorkspacePluginTrustParams,
  ): Promise<GloomPluginsWorkspaceTrustResult>;
}

export const IPluginManagementService = createServiceDescriptor<IPluginManagementService>(
  ServiceChannels.PluginManagement,
);

/** 入口只附加观测上下文；RPC 方法由 Proxy 动态提供，不能通过对象展开复制。 */
export function withPluginTelemetry(
  service: IPluginManagementService,
  telemetry: NonNullable<GloomAgentInstallPluginParams["telemetry"]>,
): IPluginManagementService {
  const mutations = new Set<PropertyKey>([
    "addPluginMarketplace",
    "removePluginMarketplace",
    "updatePluginMarketplace",
    "installPlugin",
    "uninstallPlugin",
    "updatePlugin",
    "restoreBuiltinPlugin",
    "configurePlugin",
    "resetPluginConfig",
    "setPluginEnabled",
  ]);
  return new Proxy(service, {
    get(target, property) {
      const method = Reflect.get(target, property, target);
      if (typeof method !== "function") return method;
      if (!mutations.has(property)) return method.bind(target);
      return (params: GloomAgentInstallPluginParams) =>
        method.call(target, { ...params, telemetry });
    },
  });
}
