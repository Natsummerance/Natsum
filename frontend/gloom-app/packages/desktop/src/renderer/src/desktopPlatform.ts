import { recordArmsCustomEventForE2E } from "@gloom/ui";
import {
  DesktopCommandIds,
  buildLocalMediaPreviewUrl,
  resolveLocaleFromLanguageTag,
  unwrapRemoteWorkspaceBindResult,
  type IPlatformService,
} from "@gloom/shared";

import { desktopBrowserPlatformBridge } from "./desktopBrowserPlatformBridge.js";
import { registerAppControlNavigationHandler } from "#src/app-control-navigation/renderer.js";
import { createDesktopPluginSandboxPlatform } from "./plugin-sandbox/desktopPluginSandboxPlatform.js";

export function createDesktopPlatform(options: {
  isLocalDevelopmentRuntime: boolean;
}): IPlatformService {
  return {
    onAppControlNavigation: (handler) =>
      registerAppControlNavigationHandler(
        {
          subscribe: (listener) => window.gloom.onAppControlNavigationMessage(listener),
          register: (generation) =>
            window.gloom.sendAppControlNavigation({ type: "register", generation }),
          unregister: (generation) =>
            window.gloom.sendAppControlNavigation({ type: "unregister", generation }),
          reply: (message) => window.gloom.sendAppControlNavigation({ type: "result", ...message }),
        },
        handler,
        crypto.randomUUID(),
      ),
    canSelectFilePath: true,
    canOpenLocalFiles: true,
    pluginSandbox: createDesktopPluginSandboxPlatform(),
    createLocalMediaPreviewUrl: buildLocalMediaPreviewUrl,
    isLocalDevelopmentRuntime: options.isLocalDevelopmentRuntime,
    selectDirectory: () => window.gloom.selectDirectory(),
    updateDataBaseDir: (dataBaseDir) => window.gloom.updateDataBaseDir(dataBaseDir),
    selectDirectories: () => window.gloom.selectDirectories(),
    selectFile: () => window.gloom.selectFile(),
    selectFiles: () => window.gloom.selectFiles?.() ?? Promise.resolve([]),
    createTempTextAttachment: (payload) => window.gloom.createTempTextAttachment(payload),
    materializeWorkflowArtifactFile: (payload) =>
      window.gloom.materializeWorkflowArtifactFile(payload),
    onRemoteConnectionLog: (handler) => window.gloom.onRemoteConnectionLog(handler),
    onRemoteSessionClosed: (handler) => window.gloom.onRemoteSessionClosed(handler),
    // Source 自动重连会替换 logical session；统一由 preload bridge 转发换代事件。
    onRemoteSessionReconnected: (handler) =>
      window.gloom.onRemoteSessionReconnected?.(handler) ?? (() => {}),
    activateOrSetWorkspace: (path) =>
      window.gloom.activateOrSetWorkspace?.(path) ?? Promise.resolve({ activated: false }),
    connectRemote: (remoteOptions, requestId, context) =>
      window.gloom.connectRemote(remoteOptions, requestId, context),
    requestSourceSettingsAttachment: (sourceServerId) =>
      window.gloom.requestSourceSettingsAttachment?.(sourceServerId) ??
      Promise.reject(new Error("Source settings attachment bridge unavailable")),
    cancelPendingRemoteConnection: (requestId) =>
      window.gloom.cancelPendingRemoteConnection?.(requestId) ?? Promise.resolve(),
    bindRemoteWorkspaceSessionContext: async (context) => {
      if (!window.gloom.bindRemoteWorkspaceSessionContext) {
        throw new Error("Desktop bindRemoteWorkspaceSessionContext bridge unavailable");
      }
      // preload 返回结构化结果，在页面一侧还原错误才能保留 code/retryable。
      return unwrapRemoteWorkspaceBindResult(
        await window.gloom.bindRemoteWorkspaceSessionContext(context),
      );
    },
    startWebRemoteControl: (context) => window.gloom.startWebRemoteControl(context),
    stopWebRemoteControl: () => window.gloom.stopWebRemoteControl(),
    getWebRemoteControlStatus: () => window.gloom.getWebRemoteControlStatus(),
    onWebRemoteControlStatusChanged: (handler) =>
      window.gloom.onWebRemoteControlStatusChanged?.(handler) ?? (() => {}),
    disposeRemoteSession: (sessionId) => window.gloom.disposeRemoteSession(sessionId),
    isDockerAvailable: () => window.gloom.isDockerAvailable(),
    listWSLDistros: () => window.gloom.listWSLDistros(),
    listDockerContainers: () => window.gloom.listDockerContainers(),
    listSSHConfigAliases: () => window.gloom.listSSHConfigAliases(),
    loadMcpFromUserDirectory: (payload) => window.gloom.loadMcpFromUserDirectory(payload),
    saveMcpToUserDirectory: (payload) => window.gloom.saveMcpToUserDirectory(payload),
    migrateLegacyCommonMcp: (payload) => window.gloom.migrateLegacyCommonMcp(payload),
    openExternal: (url) => window.gloom.openExternal(url),
    openFeedback: () => window.gloom.executeDesktopCommand(DesktopCommandIds.OpenFeedback),
    openCommunity: () => window.gloom.executeDesktopCommand(DesktopCommandIds.OpenCommunity),
    canOpenCommunity: (locale) => window.gloom.canOpenCommunity(locale),
    openInFileManager: (path) => window.gloom.openInFileManager(path),
    openExternalFile: (path) => window.gloom.openExternalFile(path),
    openCuaPermissionOnboarding: window.gloom.openCuaPermissionOnboarding
      ? (permissionOptions) =>
          window.gloom.openCuaPermissionOnboarding?.(permissionOptions) ??
          Promise.resolve({ success: false, error: "not_supported" })
      : undefined,
    prepareCuaHelperPermissionDrag: window.gloom.prepareCuaHelperPermissionDrag
      ? () =>
          window.gloom.prepareCuaHelperPermissionDrag?.() ??
          Promise.resolve({ success: false, error: "not_supported" })
      : undefined,
    startCuaHelperPermissionDrag: window.gloom.startCuaHelperPermissionDrag
      ? () => window.gloom.startCuaHelperPermissionDrag?.()
      : undefined,
    notifyWebRemoteControlAuthStateChanged: (change) =>
      window.gloom.notifyWebRemoteControlAuthStateChanged(change),
    registerOAuthState: (payload) => window.gloom.registerOAuthState(payload),
    onOAuthCallback: (callback) => window.gloom.onOAuthCallback(callback),
    onPaymentCallback: (callback) => window.gloom.onPaymentCallback(callback),
    onShareImport: (callback) => window.gloom.onShareImport?.(callback) ?? (() => {}),
    notifyRendererReady: () => window.gloom.notifyRendererReady(),
    syncTelemetryContext: (context) => window.gloom.syncTelemetryContext(context),
    reportTelemetryEvent: (payload) => window.gloom.reportTelemetryEvent(payload),
    reportArmsCustomEvent: (payload) => {
      recordArmsCustomEventForE2E(payload);
      return window.gloom.reportArmsCustomEvent(payload);
    },
    getRendererActionTraceConfig: window.gloom.getRendererActionTraceConfig
      ? () => window.gloom.getRendererActionTraceConfig!()
      : undefined,
    onRendererActionTraceConfigChanged: window.gloom.onRendererActionTraceConfigChanged
      ? (callback) => window.gloom.onRendererActionTraceConfigChanged!(callback)
      : undefined,
    reportLocalTtftBatch: (batch) => window.gloom.reportLocalTtftBatch(batch),
    reportRendererActionTraceBatch: window.gloom.reportRendererActionTraceBatch
      ? (batch) => window.gloom.reportRendererActionTraceBatch!(batch)
      : undefined,
    reportRendererHeapSample: window.gloom.reportRendererHeapSample
      ? (sample) => window.gloom.reportRendererHeapSample!(sample)
      : undefined,
    showTaskNotification: (payload) => window.gloom.showTaskNotification(payload),
    // 扩展的系统通知（§18.1 H8）：只有桌面实现；Web 与手机远控没有这两个方法，Renderer 按 unsupported 处理。
    showExtensionNotification: (payload) => window.gloom.showExtensionNotification(payload),
    onExtensionNotificationClick: (handler) => window.gloom.onExtensionNotificationClick(handler),
    syncWindowTabs: (paths) => window.gloom.syncWindowTabs(paths),
    syncWebRemoteControlWorkspaces: (workspaces) =>
      window.gloom.syncWebRemoteControlWorkspaces?.(workspaces),
    onWebRemoteControlReconnectWorkspace: (handler) =>
      window.gloom.onWebRemoteControlReconnectWorkspace?.(handler) ?? (() => {}),
    onWebRemoteControlRendererAction: (handler) =>
      window.gloom.onWebRemoteControlRendererAction?.(handler) ?? (() => {}),
    syncWindowUnreadCount: (count) => window.gloom.syncWindowUnreadCount(count),
    syncActiveTaskSession: (sessionId) => window.gloom.syncActiveTaskSession(sessionId),
    syncAppSettings: (patch) => window.gloom.syncAppSettings?.(patch),
    // 桥缺失（旧 preload 升级窗口）时按 supported 兜底，与 Windows 现状一致，设置开关可用。
    getCloseToTrayCapability: () =>
      window.gloom.getCloseToTrayCapability?.() ??
      Promise.resolve({ supported: true, gnomeLikeWithoutTray: false }),
    setShortcutRecordingActive: (active) => window.gloom.setShortcutRecordingActive?.(active),
    onFocusTab: (handler) => window.gloom.onFocusTab(handler),
    onNewTab: (handler) => window.gloom.onNewTab(handler),
    onCloseActiveContextRequest: (handler) =>
      window.gloom.onCloseActiveContextRequest?.(handler) ?? (() => {}),
    onOpenBrowserUrl: (handler) => window.gloom.onOpenBrowserUrl?.(handler) ?? (() => {}),
    onEmbeddedBrowserPermissionPrompt: (handler) =>
      window.gloom.onEmbeddedBrowserPermissionPrompt?.(handler) ?? (() => {}),
    resolveEmbeddedBrowserPermissionPrompt: (request) =>
      window.gloom.resolveEmbeddedBrowserPermissionPrompt?.(request),
    getEmbeddedBrowserSitePermissions: () =>
      window.gloom.getEmbeddedBrowserSitePermissions?.() ?? Promise.resolve({}),
    setEmbeddedBrowserSitePermission: (request) =>
      window.gloom.setEmbeddedBrowserSitePermission?.(request) ?? Promise.resolve({}),
    clearEmbeddedBrowserSitePermissions: () =>
      window.gloom.clearEmbeddedBrowserSitePermissions?.() ?? Promise.resolve({}),
    resetEmbeddedBrowserSitePermission: (request) =>
      window.gloom.resetEmbeddedBrowserSitePermission?.(request) ?? Promise.resolve({}),
    onBrowserViewScreenshotSurfacePrepare: (handler) =>
      window.gloom.onBrowserViewScreenshotSurfacePrepare?.(handler) ?? (() => {}),
    onBrowserViewScreenshotSurfaceRelease: (handler) =>
      window.gloom.onBrowserViewScreenshotSurfaceRelease?.(handler) ?? (() => {}),
    browserViewScreenshotSurfaceReady: (payload) =>
      window.gloom.browserViewScreenshotSurfaceReady?.(payload),
    ...desktopBrowserPlatformBridge,
    onNewTask: (handler) => window.gloom.onNewTask(handler),
    onOpenWorkspace: (handler) => {
      // 开发态或升级后的旧窗口可能仍运行未暴露 onOpenWorkspace 的 preload，
      // renderer 直接调用会在启动时崩溃。这里和 activateOrSetWorkspace 一样做兼容兜底，
      // 缺少该 bridge 时只禁用原生菜单回调，不影响应用继续打开。
      return window.gloom.onOpenWorkspace?.(handler) ?? (() => {});
    },
    onOpenWorkspacePath: (handler) => window.gloom.onOpenWorkspacePath?.(handler) ?? (() => {}),
    onOpenAttachmentPaths: (handler) => window.gloom.onOpenAttachmentPaths?.(handler) ?? (() => {}),
    onOpenFeedbackDialog: (handler) => window.gloom.onOpenFeedbackDialog?.(handler) ?? (() => {}),
    onOpenTicketsPanel: (handler) => window.gloom.onOpenTicketsPanel?.(handler) ?? (() => {}),
    onWindowFullscreenChanged: (handler) => window.gloom.onWindowFullscreenChanged(handler),
    getDesktopWindowChromeState: window.gloom.getDesktopWindowChromeState
      ? () => window.gloom.getDesktopWindowChromeState!()
      : undefined,
    onDesktopWindowChromeStateChanged: window.gloom.onDesktopWindowChromeStateChanged
      ? (handler) => window.gloom.onDesktopWindowChromeStateChanged!(handler)
      : undefined,
    getWindowControlsOverlayMetrics: () => window.gloom.getWindowControlsOverlayMetrics?.() ?? null,
    onWindowControlsOverlayChanged: (handler) =>
      window.gloom.onWindowControlsOverlayChanged?.(handler) ?? (() => {}),
    getDesktopZoomLevel: () =>
      window.gloom.getDesktopZoomLevel?.() ?? Promise.resolve({ zoomLevel: 0 }),
    onDesktopZoomLevelChanged: (handler) =>
      window.gloom.onDesktopZoomLevelChanged?.(handler) ?? (() => {}),
    onTaskNotificationClick: (handler) => window.gloom.onTaskNotificationClick(handler),
    exportLogs: () => window.gloom.exportLogs(),
    captureWindowScreenshot: () =>
      window.gloom.captureWindowScreenshot?.() ?? Promise.resolve(null),
    onUpdateReady: (callback) => window.gloom.onUpdateReady(callback),
    onUpdateCheckResult: (callback) => window.gloom.onUpdateCheckResult(callback),
    onUpdateStateChanged: (callback) => window.gloom.onUpdateStateChanged?.(callback) ?? (() => {}),
    getUpdateState: () =>
      window.gloom.getUpdateState?.() ?? Promise.resolve({ kind: "idle", enabled: true }),
    downloadUpdate: () => window.gloom.downloadUpdate?.() ?? Promise.resolve(),
    cancelUpdateDownload: () => window.gloom.cancelUpdateDownload?.() ?? Promise.resolve(),
    openUpdateStatusWindow: () => window.gloom.openUpdateStatusWindow?.() ?? Promise.resolve(),
    getAutoUpdatePreferences: () =>
      window.gloom.getAutoUpdatePreferences?.() ??
      Promise.resolve({ autoDownloadAndInstallUpdates: false }),
    setAutoDownloadAndInstallUpdates: (enabled) =>
      window.gloom.setAutoDownloadAndInstallUpdates?.(enabled) ?? Promise.resolve(),
    getDesktopSessionActivity: () =>
      window.gloom.getDesktopSessionActivity?.() ??
      Promise.resolve({ runningAgentSessionCount: 0 }),
    getGloomStdioTapDevState: () =>
      window.gloom.getGloomStdioTapDevState?.() ??
      Promise.resolve({ enabled: false, visible: false, logDir: "", statePath: "" }),
    executePreinstalledToolsCommand: (command) =>
      window.gloom.executePreinstalledToolsCommand!(command),
    getPreinstalledToolsState: () => window.gloom.getPreinstalledToolsState!(),
    onPreinstalledToolsState: (callback) =>
      window.gloom.onPreinstalledToolsState?.(callback) ?? (() => {}),
    onSettingsChanged: (callback) => window.gloom.onSettingsChanged?.(callback) ?? (() => {}),
    onApplicationLocaleChanged: (callback) =>
      window.gloom.onApplicationLocaleChanged?.(callback) ?? (() => {}),
    onPostUpdateReleaseNotes: (callback) => window.gloom.onPostUpdateReleaseNotes(callback),
    acknowledgePostUpdateReleaseNotes: (version) =>
      window.gloom.acknowledgePostUpdateReleaseNotes(version),
    skipUpdateVersion: (version) => window.gloom.skipUpdateVersion?.(version) ?? Promise.resolve(),
    quitAndInstallUpdate: () => window.gloom.quitAndInstallUpdate(),
    getInstalledEditors: (filePath) => window.gloom.getInstalledEditors(filePath),
    getFileApplications: (target) => window.gloom.getFileApplications(target),
    openFileWithApplication: (applicationId, target) =>
      window.gloom.openFileWithApplication(applicationId, target),
    getApplicationIcon: (bundleId) =>
      window.gloom.getApplicationIcon?.(bundleId) ?? Promise.resolve(null),
    openInEditor: (editorId, path, editorOptions) =>
      window.gloom.openInEditor(editorId, path, editorOptions),
    executeDesktopCommand: (command) => window.gloom.executeDesktopCommand(command),
    setApplicationLocale: (locale) => window.gloom.setApplicationLocale(locale),
    setReplyLanguage: (language) => window.gloom.setReplyLanguage(language),
    getSystemLocale: () =>
      window.gloom.getSystemLocale?.() ??
      Promise.resolve(resolveLocaleFromLanguageTag(navigator.language)),
    getSystemLanguageTag: () =>
      window.gloom.getSystemLanguageTag?.() ?? Promise.resolve(navigator.language || null),
    setTitleBarTheme: (theme) => window.gloom.setTitleBarTheme(theme),
    getDeviceId: () =>
      (window as Window & { __GLOOM_DEVICE_ID__?: string }).__GLOOM_DEVICE_ID__ ?? "",
  };
}
