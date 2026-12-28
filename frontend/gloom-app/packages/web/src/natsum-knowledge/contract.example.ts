import { useKnowledge } from "./index.js";

export function useExampleKnowledge(workspace: string, sessionId: string) {
  const { action, dialog } = useKnowledge({ workspace, sessionId });
  return { sessionActions: action ? [action] : [], dialog };
}
