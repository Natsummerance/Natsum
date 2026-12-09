import type { GloomSessionStateSnapshot } from "@gloom/shared";
import { createServiceLogger } from "#src/logger/serviceLogger.js";
import { repairImportedClaudeSessionSnapshot } from "#src/session/claude-native/importedClaudeHistoryRepair.js";
import type { IGloomAgentService } from "#src/gloom-agent/gloomAgent.js";
import type {
  GloomSessionReadParams,
  GloomSessionResumeParams,
} from "#src/gloom-session/gloomSession.js";

const logger = createServiceLogger("gloom-session-service");

export async function repairEmptyImportedClaudeSessionSnapshot(params: {
  agentService: IGloomAgentService;
  snapshot: GloomSessionStateSnapshot;
  target: GloomSessionResumeParams | GloomSessionReadParams;
}): Promise<GloomSessionStateSnapshot> {
  const repaired = await repairImportedClaudeSessionSnapshot({
    snapshot: params.snapshot,
    target: {
      workspacePath: params.target.workspacePath,
      workspaceIdentity: params.target.workspaceIdentity,
      taskId: params.target.sessionId,
      ...("mcpServers" in params.target && params.target.mcpServers
        ? { mcpServers: params.target.mcpServers }
        : {}),
    },
    createSession: (input) => params.agentService.createSession(input),
    onRepair: (history) => {
      logger.warn(
        undefined,
        `[gloom-session-service] Claude 导入 session 历史异常，按 ${history.source} 回填 taskId=${params.target.sessionId}`,
      );
    },
  });
  return repaired ?? params.snapshot;
}
