import type { ReactNode } from "react";

export interface KnowledgeScope {
  workspace: string;
  sessionId: string;
  /** Last completed native collection in this turn. */
  collectionRevision?: string;
  /** Only called after the user chooses to save an answer as a note. */
  lastAnswer?: () => string | undefined;
}

export interface KnowledgeMenu {
  id: "knowledge";
  label: string;
  checked: boolean;
  icon: ReactNode;
  /** Opens the native dialog without binding, downloading or leaving the chat. */
  onSelect: () => void;
}

export interface NatsumKnowledgeContract {
  action?: KnowledgeMenu;
  dialog: ReactNode;
}
