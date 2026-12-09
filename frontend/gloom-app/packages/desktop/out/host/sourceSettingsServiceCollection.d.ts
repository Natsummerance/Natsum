import { ServiceCollection, IManagedWorktreeInventoryService, type IServiceAccessor } from "@gloom/services";
import { type SourceServerConnectionState } from "@gloom/shared";
export declare function shouldDetachSourceSettingsAttachment(state: SourceServerConnectionState): boolean;
/**
 * Source settings attachment 只暴露 skills/MCP/plugins/hooks/settings-sync 等远端配置面。
 * 模型 Provider 设置永远绑定本地 Environment，远端 Provider 事实只经 Provisioning 单向下发，
 * 因此这里不注册 provider-settings / model-selection。
 *
 * managedWorktreeInventory 是该设备物理连接上的 inventory 代理，只在握手声明 managedWorktrees 时存在。
 * 设置页 Worktrees 总是经这个频道读取（docs/git/worktree.md §6.1）：renderer 从端口得不到设备能力，
 * 向未注册的频道发请求要等超时才失败，所以没有能力时注册"设备不支持"的实现。
 */
export declare function createSourceSettingsServiceCollection(services: IServiceAccessor | ServiceCollection, managedWorktreeInventory?: IManagedWorktreeInventoryService): ServiceCollection;
//# sourceMappingURL=sourceSettingsServiceCollection.d.ts.map