import type { AppControlNavigationWindow, AppNavigationRendererMessage } from "#src/app-control-navigation/contract.js";
/** BrowserWindow 生命周期内的在途关联；不持有 session、项目或已接纳命令状态。 */
export declare function createAppControlNavigationWindow(deps: {
    uiTarget: string;
    send(message: AppNavigationRendererMessage): void;
}): AppControlNavigationWindow;
//# sourceMappingURL=windowBridge.d.ts.map