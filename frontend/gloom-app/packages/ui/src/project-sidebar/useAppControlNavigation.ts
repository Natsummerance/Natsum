import { useEffect, useLayoutEffect, useRef } from "react";
import { useOptionalPlatform } from "@/hooks/usePlatform.js";
import { useOptionalProjectDirectoryActions } from "@/project-sidebar/ProjectDirectoryProvider.js";
import { onTaskNavigationCommitted } from "@/store/gloomSessionStoreNavigation.js";
import type {
  AppNavigationHandler,
  ProjectSidebarProps,
  ProjectTaskNavigation,
  ProjectTree,
} from "@/project-sidebar/contract.js";

/** 桌面只登记既有导航 owner；手机共享目录/事件不会因此接收桌面导航。 */
export function useAppControlNavigation(
  props: Pick<ProjectSidebarProps, "isDesktop" | "isWebRemoteControl">,
  tree: ProjectTree,
  navigate: ProjectTaskNavigation,
): void {
  const platform = useOptionalPlatform();
  const commitCreatedTask = useOptionalProjectDirectoryActions()?.commitCreatedTask;
  const latest = useRef({ tree, navigate });
  useLayoutEffect(() => {
    latest.current = { tree, navigate };
  });
  useEffect(() => {
    if (!props.isDesktop || props.isWebRemoteControl || !platform?.onAppControlNavigation) return;
    const lifetime = new AbortController();
    let waiting: AbortController | undefined;
    const handler: AppNavigationHandler = async (target, signal) => {
      const activeSignal = AbortSignal.any([signal, lifetime.signal]);
      if (activeSignal.aborted)
        return { status: "unavailable", reason: "project.navigation-cancelled" };
      waiting?.abort();
      const findTask = () =>
        latest.current.tree.tasks.find(
          (task) =>
            task.taskId === target.taskId &&
            (task.workspaceIdentity || task.workspacePath) ===
              (target.workspaceIdentity || target.workspacePath),
        );
      // 插件创建完成时，侧栏可能还在读取上一份目录。沿用首发的目录提交，
      // 只打开已出现在本地项目树的任务，等待期间让位于用户的新导航。
      if (!findTask() && !target.workspaceIdentity && commitCreatedTask) {
        const pending = new AbortController();
        waiting = pending;
        const observer = onTaskNavigationCommitted(() => pending.abort());
        const waitSignal = AbortSignal.any([
          activeSignal,
          pending.signal,
          AbortSignal.timeout(6000),
        ]);
        let published = false;
        try {
          await commitCreatedTask(
            target,
            () => {
              published = true;
            },
            waitSignal,
          );
        } finally {
          observer.dispose();
          if (waiting === pending) waiting = undefined;
        }
        if (activeSignal.aborted || pending.signal.aborted)
          return { status: "unavailable", reason: "project.navigation-cancelled" };
        if (!published) return { status: "unavailable", reason: "project.task-not-found" };
      }
      const task = findTask();
      if (!task) return { status: "unavailable", reason: "project.task-not-found" };
      const result = await latest.current.navigate(
        target.workspacePath,
        target.taskId,
        target.workspaceIdentity,
        undefined,
        task.unreadAt,
        { signal: activeSignal },
      );
      return activeSignal.aborted
        ? { status: "unavailable", reason: "project.navigation-cancelled" }
        : result;
    };
    const unregister = platform.onAppControlNavigation(handler);
    return () => {
      lifetime.abort();
      unregister();
    };
  }, [commitCreatedTask, platform, props.isDesktop, props.isWebRemoteControl]);
}
