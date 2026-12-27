/**
 * Gloom Agent Slash Commands 便捷 hook
 *
 * 返回当前 workspace 下 Agent 广播的可用 slash commands 列表。
 */
import { useContext, useMemo, useSyncExternalStore } from "react";
import { useGloomSessionStore, selectWorkspaceGloomState } from "../store/gloomSessionStore.js";
import { NatsumConversation } from "@/v4/NatsumConversation.js";

const noSubscribe = () => () => {};

export function useSlashCommands(workspacePath: string, workspaceIdentity?: string) {
  const workspaceCommands = useGloomSessionStore(
    (state) => selectWorkspaceGloomState(state, workspacePath, workspaceIdentity).slashCommands,
  );
  // 同一项目切换内核时工作区目录未必变化。直接订阅当前内核的目录，
  // 避免把其他会话的命令写回共享 store，也避免每个文字增量都刷新候选菜单。
  const local = useContext(NatsumConversation);
  const commands = useSyncExternalStore(
    local?.subscribe ?? noSubscribe,
    () => local?.getSnapshot().slashCommands,
  );
  const executor = useSyncExternalStore(
    local?.subscribe ?? noSubscribe,
    () => local?.getSnapshot().executor,
  );
  return useMemo(() => {
    // Claude 的 /goal 后面只有目标正文和清除等命令，pause、resume 会成为新目标。
    if (commands && executor === "claude") {
      return commands.filter(({ name }) => !/^\/?(?:goal|target)\s+(?:pause|resume)$/i.test(name));
    }
    return commands ?? workspaceCommands;
  }, [commands, executor, workspaceCommands]);
}
