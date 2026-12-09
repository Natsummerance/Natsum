import type { AppControlNavigationBridge, AppNavigationHostMessage } from "#src/app-control-navigation/contract.js";
/** 只关联在途导航 RPC；项目权限与会话事实仍由 AppControlService 校验。 */
export declare function createAppControlNavigationBridge(deps: {
    post(message: AppNavigationHostMessage): void;
}): AppControlNavigationBridge;
//# sourceMappingURL=hostBridge.d.ts.map