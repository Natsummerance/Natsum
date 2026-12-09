import { createContext, useContext, useSyncExternalStore } from "react";
import type { AttachmentRef, ConversationRow, SessionPhase } from "@gloom/shared/gloom-protocol-v4";
import type { ConversationComposerSendOptions } from "./ConversationComposer.js";

export interface LocalSnapshot {
  sessionId: string;
  rows: ConversationRow[];
  phase: SessionPhase;
  ready: boolean;
  notice?: string;
}
export interface NatsumTextFiles {
  put(sessionId:string,file:File,signal?:AbortSignal):Promise<AttachmentRef>;
  release(sessionId:string, ref:string):void;
  read(params:{sessionId:string;ref:string;signal?:AbortSignal}):Promise<{bytes:Uint8Array;mediaType:string}>;
}
export interface LocalConversation {
  textFiles?: NatsumTextFiles;
  subscribe(listener: () => void): () => void;
  getSnapshot(): LocalSnapshot;
  send(text: string, options?: ConversationComposerSendOptions): Promise<"sent" | "blocked">;
  stop(): void;
  select(id?: string): void;
}
export const NatsumConversation = createContext<LocalConversation | null>(null);
const idle = () => () => {};
const empty = () => null;
export function useNatsumConversation() {
  const controller = useContext(NatsumConversation);
  const state = useSyncExternalStore(controller?.subscribe ?? idle, controller?.getSnapshot ?? empty);
  return controller && state ? { controller, state } : null;
}
