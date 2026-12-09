import type { GloomSessionStateSnapshot } from "@gloom/shared";
import type {
  GloomSessionWorkspaceTarget,
  GloomTaskTarget,
} from "#src/gloom-session/gloomSession.js";

function getWorkspaceKey(target: GloomSessionWorkspaceTarget): string {
  return target.workspaceIdentity?.trim() || target.workspacePath;
}

function getSessionScopedKey(target: GloomTaskTarget): string {
  return `${getWorkspaceKey(target)}\0${target.sessionId}`;
}

export function createGloomDeferredDraftRegistry() {
  const sessionKeys = new Set<string>();

  return {
    remember(params: GloomSessionWorkspaceTarget, snapshot: GloomSessionStateSnapshot): void {
      sessionKeys.add(
        getSessionScopedKey({
          workspacePath: snapshot.session.workspace.workspacePath,
          workspaceIdentity:
            snapshot.session.workspace.workspaceIdentity ?? params.workspaceIdentity,
          sessionId: snapshot.session.sessionId,
        }),
      );
    },

    has(target: GloomTaskTarget): boolean {
      return sessionKeys.has(getSessionScopedKey(target));
    },

    forget(target: GloomTaskTarget): void {
      sessionKeys.delete(getSessionScopedKey(target));
    },
  };
}
