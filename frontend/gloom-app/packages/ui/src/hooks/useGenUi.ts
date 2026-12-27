import { useContext, useEffect, useLayoutEffect, useRef, useState } from "react";
import { NatsumIntegration } from "@/NatsumIntegration.js";
import type { GloomWorkspaceEvent } from "@gloom/shared";
import { useOptionalPlatform } from "./usePlatform.js";
import {
  useOptionalBaseWorkspaceServices,
  useWorkspaceServicesResolution,
} from "./useWorkspaceServices.js";
import { acquireGenUiPage, type GenUiCardTarget, type RetainedGenUiPage } from "@/gen-ui/host.js";
export function useGenUi(
  target: GenUiCardTarget,
  confirm: (prompt: string) => Promise<string | null>,
  retry: number,
) {
  const platformService = useOptionalPlatform();
  const natsum = Boolean(useContext(NatsumIntegration));
  const platform = platformService?.pluginSandbox;
  const services = useOptionalBaseWorkspaceServices();
  const state = services?.genUiService;
  const resolution = useWorkspaceServicesResolution(
    target.workspacePath,
    target.remoteSessionId,
    target.workspaceIdentity,
  );
  const files = resolution.services.genUiService;
  const [result, setResult] = useState<{
    key: string;
    page: RetainedGenUiPage | null;
    error?: string;
  }>({ key: "", page: null });
  const targetRef = useRef(target);
  targetRef.current = target;
  const key = JSON.stringify(target);
  useEffect(() => {
    if (!platformService || !platform || !state || !files || !resolution.rpcReady) {
      setResult({ key, page: null });
      return;
    }
    let cancelled = false;
    const currentTarget = targetRef.current;
    void acquireGenUiPage({
      target: currentTarget,
      platform,
      state,
      files,
      ...(natsum ? { releaseSandbox: (scope) => state.releaseNatsumSandbox?.(scope) } : {}),
      openExternal: (url) => platformService.openExternal(url),
      watchTaskRemoved(run) {
        // 守卫保留为兜底；事件合同修复见 ./gloomTaskServiceEvents.ts。
        const subscribe = (services?.gloomTaskService as {
          onDynamicWorkspaceEvent?: (
            s: unknown,
          ) => (fn: (event: GloomWorkspaceEvent) => void) => { dispose(): void };
        } | undefined)?.onDynamicWorkspaceEvent;
        const subscription = typeof subscribe === "function"
          ? subscribe({
              workspacePath: currentTarget.workspacePath,
              workspaceIdentity: currentTarget.workspaceIdentity,
            })((event) => {
          if (
            event.type === "workspace_task_list_changed" &&
            event.reason === "task_deleted" &&
            event.taskId === currentTarget.sessionId
          )
            run();
        })
          : undefined;
        return () => subscription?.dispose();
      },
    }).then(
      (owner) => {
        if (!cancelled) {
          if (retry && owner.getSnapshot().phase === "error") owner.retry();
          setResult({ key, page: owner });
        }
      },
      (error) => {
        if (!cancelled) setResult({ key, page: null, error: String(error) });
      },
    );
    return () => {
      cancelled = true;
    };
  }, [key, platformService, platform, state, files, services, retry, resolution.rpcReady, natsum]);
  const page = key === result.key ? result.page : null;
  useLayoutEffect(() => page?.attachConfirmation(confirm), [page, confirm]);
  return {
    page,
    error: key === result.key ? result.error : undefined,
    supported: Boolean(platform),
    online: resolution.rpcReady,
  };
}
