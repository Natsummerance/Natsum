import type { Event } from "@gloom/rpc";
import type {
  GenUiDocument,
  GenUiScope,
  GenUiStateChange,
  GenUiStateEntry,
  GenUiStateTarget,
  GenUiWidgetState,
} from "@gloom/shared/gen-ui";
import type { PluginSandboxHandle } from "@gloom/shared/mcp-apps";
import { createServiceDescriptor } from "../descriptors.js";

export interface GenUiPrepareParams extends GenUiStateTarget {
  html: string;
  ownerWebContentsId: number;
  instanceKey: string;
}
/** The desktop Host derives the source and state from its registered sandbox. */
export interface NatsumSandboxInput {
  workspacePath: string;
  sessionId: string;
  sandboxId: string;
  initId: number;
  requestId: string;
  text: string;
  title?: string;
  attachments?: import("@gloom/shared/gloom-protocol-v4").AttachmentRef[];
}
/** readDocument runs on the executor Host. State and sandbox methods run on desktop base services. */
export interface IGenUiService {
  sendNatsumFollowUp?(input: NatsumSandboxInput): Promise<import("@gloom/shared/gloom-protocol-v4").CommandAck>;
  releaseNatsumSandbox?(input: Pick<NatsumSandboxInput, "sandboxId" | "initId">): Promise<void>;
  readDocument(target: GenUiStateTarget): Promise<GenUiDocument>;
  prepareSandbox(input: GenUiPrepareParams): Promise<PluginSandboxHandle>;
  getState(target: GenUiStateTarget): Promise<GenUiWidgetState | null>;
  setState(input: { target: GenUiStateTarget; state: GenUiWidgetState }): Promise<void>;
  listState(scope: GenUiScope): Promise<GenUiStateEntry[]>;
  onStateChanged: Event<GenUiStateChange>;
}
export const IGenUiService = createServiceDescriptor<IGenUiService>("gen-ui");
