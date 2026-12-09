import type { BrowserWindow, UtilityProcess, IpcMain, WebContents } from "electron";
/** IPC sender 决定窗口，payload 不接受自报 windowId。手机没有这条 Electron 通道。 */
export declare function registerAppControlNavigationIpc(ipcMain: Pick<IpcMain, "on">, fromWebContents: (contents: WebContents) => BrowserWindow | null): void;
/** 缺省使用可信 Host→window 绑定；显式目标只从 Main 当前窗口注册表解析。 */
export declare function bindAppControlNavigationHost(win: BrowserWindow, host: UtilityProcess, findWindow?: (id: number) => BrowserWindow | null): () => void;
//# sourceMappingURL=electronBridge.d.ts.map