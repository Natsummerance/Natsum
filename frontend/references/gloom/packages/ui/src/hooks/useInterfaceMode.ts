import { useGloomStoreWithDefault } from "@/store/StoreProvider.js";

export function useIsOfficeMode(): boolean {
  return useGloomStoreWithDefault((state) => state.interfaceMode === "office", false);
}
