import type { IPlatformService } from "@gloom/shared";

type DesktopBrowserPlatformBridge = Pick<
  IPlatformService,
  | "onBrowserViewDownloadStarted"
  | "onBrowserViewReady"
  | "onBrowserViewOperation"
  | "onBrowserViewViewportChanged"
  | "onBrowserViewVisibility"
  | "onBrowserViewCloseTab"
  | "onBrowserViewSuspend"
  | "onBrowserViewRestore"
  | "browserViewLoadUrl"
  | "resolveBrowserPreviewSource"
  | "browserViewAttachGuest"
  | "browserViewDetachGuest"
  | "browserViewCloseTab"
  | "browserViewReportResidency"
  | "browserViewPromoteDraftTabs"
  | "browserViewSuspendReady"
  | "browserViewEnsureResident"
  | "browserViewRestoreTabs"
  | "browserViewUpdateViewport"
  | "importChromeBrowserData"
  | "clearEmbeddedBrowserData"
  | "getChromeExtensionBridgeStatus"
  | "onChromeExtensionBridgeStatusChanged"
  | "openChromeExtensionDirectory"
  | "openBrowserExtensionsPage"
  | "getPathForFile"
  | "saveFile"
  | "printPageToPdf"
  | "microphone"
  | "captureBrowserGuestPage"
>;

// Rebase 集成：browser bridge 若继续内联在 renderer 入口，会让入口越过 max-lines 门禁。
// 独立对象只做 preload 委托与旧 bridge 兼容兜底，不持有 Browser 业务状态。
export const desktopBrowserPlatformBridge = {
  getPathForFile: (file) => window.gloom.getPathForFile?.(file) ?? null,
  saveFile: (payload) =>
    window.gloom.saveFile?.(payload) ?? Promise.resolve({ success: false, error: "not_supported" }),
  // 条件定义而非兜底返回失败：UI 靠方法是否存在做能力检测，旧 preload 下必须保持 undefined
  printPageToPdf: window.gloom.printPageToPdf ? () => window.gloom.printPageToPdf!() : undefined,
  // 与 printPageToPdf 一样按 preload 是否提供决定能力是否存在，UI 据此决定是否显示语音输入。
  microphone:
    window.gloom.ensureMicrophoneAccess &&
    window.gloom.resetMicrophoneAccess &&
    window.gloom.openMicrophoneSettings
      ? {
          ensureAccess: () => window.gloom.ensureMicrophoneAccess!(),
          resetAccess: () => window.gloom.resetMicrophoneAccess!(),
          openSettings: (target) => window.gloom.openMicrophoneSettings!(target),
        }
      : undefined,
  onBrowserViewDownloadStarted: (handler) =>
    window.gloom.onBrowserViewDownloadStarted?.(handler) ?? (() => {}),
  captureBrowserGuestPage: window.gloom.captureBrowserGuestPage
    ? (payload) => window.gloom.captureBrowserGuestPage!(payload)
    : undefined,
  onBrowserViewReady: (handler) => window.gloom.onBrowserViewReady?.(handler) ?? (() => {}),
  onBrowserViewOperation: (handler) => window.gloom.onBrowserViewOperation?.(handler) ?? (() => {}),
  onBrowserViewViewportChanged: (handler) =>
    window.gloom.onBrowserViewViewportChanged?.(handler) ?? (() => {}),
  onBrowserViewVisibility: (handler) =>
    window.gloom.onBrowserViewVisibility?.(handler) ?? (() => {}),
  onBrowserViewCloseTab: (handler) => window.gloom.onBrowserViewCloseTab?.(handler) ?? (() => {}),
  onBrowserViewSuspend: (handler) => window.gloom.onBrowserViewSuspend?.(handler) ?? (() => {}),
  onBrowserViewRestore: (handler) => window.gloom.onBrowserViewRestore?.(handler) ?? (() => {}),
  browserViewLoadUrl: (payload) => window.gloom.browserViewLoadUrl!(payload),
  // 旧 preload 没有该通道时按「还原不了」处理：特权动作不执行，不退回到按页面地址解码。
  resolveBrowserPreviewSource: (url) =>
    window.gloom.resolveBrowserPreviewSource?.(url) ?? Promise.resolve(null),
  browserViewAttachGuest: (payload) =>
    window.gloom.browserViewAttachGuest?.(payload) ??
    Promise.resolve({ ok: false, reason: "not-found", recoveryRequested: false }),
  browserViewDetachGuest: (payload) =>
    window.gloom.browserViewDetachGuest?.(payload) ?? Promise.resolve(false),
  browserViewCloseTab: (payload) =>
    window.gloom.browserViewCloseTab?.(payload) ?? Promise.resolve(),
  browserViewReportResidency: (payload) =>
    window.gloom.browserViewReportResidency?.(payload) ?? Promise.resolve(),
  browserViewPromoteDraftTabs: (payload) =>
    window.gloom.browserViewPromoteDraftTabs?.(payload) ?? Promise.resolve([]),
  browserViewSuspendReady: (payload) =>
    window.gloom.browserViewSuspendReady?.(payload) ?? Promise.resolve(),
  browserViewEnsureResident: (payload) =>
    window.gloom.browserViewEnsureResident?.(payload) ?? Promise.resolve(),
  browserViewRestoreTabs: (payload) =>
    window.gloom.browserViewRestoreTabs?.(payload) ?? Promise.resolve([]),
  browserViewUpdateViewport: (payload) =>
    window.gloom.browserViewUpdateViewport?.(payload) ?? Promise.resolve(),
  importChromeBrowserData: (options) =>
    window.gloom.importChromeBrowserData?.(options) ??
    Promise.resolve({
      success: false,
      cookies: { imported: 0, skipped: 0, failed: 0 },
      localStorage: {
        originsImported: 0,
        entriesImported: 0,
        originsSkipped: 0,
        originsFailed: 0,
      },
      error: "unsupported",
    }),
  clearEmbeddedBrowserData: (mode) =>
    window.gloom.clearEmbeddedBrowserData?.(mode) ??
    Promise.resolve({ success: false, error: "unsupported" }),
  // 与 printPageToPdf 相同：按 preload 是否提供决定能力是否存在，设置页据此决定是否渲染 Chrome 扩展分区。
  getChromeExtensionBridgeStatus: window.gloom.getChromeExtensionBridgeStatus
    ? () => window.gloom.getChromeExtensionBridgeStatus!()
    : undefined,
  onChromeExtensionBridgeStatusChanged: window.gloom.onChromeExtensionBridgeStatusChanged
    ? (callback) => window.gloom.onChromeExtensionBridgeStatusChanged!(callback)
    : undefined,
  openChromeExtensionDirectory: window.gloom.openChromeExtensionDirectory
    ? () => window.gloom.openChromeExtensionDirectory!()
    : undefined,
  openBrowserExtensionsPage: window.gloom.openBrowserExtensionsPage
    ? (browser) => window.gloom.openBrowserExtensionsPage!(browser)
    : undefined,
} satisfies DesktopBrowserPlatformBridge;
