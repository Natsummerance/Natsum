export {};
declare global {
  interface Window {
    __NATSUM_MAC_DESKTOP__?: boolean;
    __NATSUM_DESKTOP_PLATFORM__?: string;
    __NATSUM_STORAGE__?: import("../../ui/src/NatsumIntegration.js").StorageControl;
    __NATSUM_POCKET__?: boolean;
    __NATSUM_BASE_PATH__?: string;
  }
}
