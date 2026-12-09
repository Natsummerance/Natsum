/** Natsum v0: design contract, not yet bound to a transport or executable adapters. */
export type Capability = "yes" | "no" | "unknown";
export type ExecutorId = "zcode" | "dsh" | "codex" | "opencode" | "pi" | "claude" | "loop" | "natsum";
export type EventState = "transient" | "committed" | "unknown";
export type RunState = "queued" | "starting" | "running" | "waiting_approval" | "cancelling" | "completed" | "failed" | "cancelled" | "uncertain";

export interface ExecutorCapabilities {
  executor: ExecutorId;
  version: string;
  supports: Record<string, Capability>;
  models: Array<{ id: string; provider: string; effortValues: string[]; tools: Capability; images: Capability }>;
}

export interface TaskRequest {
  requestId: string; // idempotency key: must not by itself authorize re-execution
  workspace: string;
  task: string;
  model: { id: string; provider: string; effort?: string };
  executor?: ExecutorId; // omitted means policy-based routing, never silent model substitution
  requiredCapabilities: string[];
  allowedActions: string[];
  allowRemote: boolean;
}

export interface Decision {
  executor: ExecutorId;
  model: TaskRequest["model"];
  policyVersion: string;
  reason: string[];
  exclusions: Array<{ executor: ExecutorId; reason: string }>;
}

export interface NatsumEvent {
  schemaVersion: 1;
  eventId: string;
  jobId: string;
  sessionId: string;
  sequence: number; // assigned by the durable Natsum store, never assumed from an upstream
  occurredAt: string;
  executor: ExecutorId;
  nativeSessionId?: string;
  nativeTurnId?: string;
  kind: "state" | "text" | "reasoning" | "tool" | "approval" | "usage" | "error" | "gap";
  durability: EventState;
  data: unknown;
  rawRef?: string; // optional restricted reference; do not invent missing events
}

export interface Usage {
  inputTokens?: number;
  cachedInputTokens?: number;
  outputTokens?: number;
  provenance: "provider" | "adapter" | "estimated" | "unknown";
}

export interface Adapter {
  capabilities(): Promise<ExecutorCapabilities>;
  createSession(workspace: string, decision: Decision): Promise<{ nativeSessionId: string }>;
  resumeSession(nativeSessionId: string, workspace: string): Promise<void>;
  startTurn(nativeSessionId: string, request: TaskRequest): Promise<{ nativeTurnId?: string }>;
  steer(nativeSessionId: string, message: string): Promise<void>;
  cancel(nativeSessionId: string): Promise<void>; // cancellation is confirmed by subsequent events
  resolvePermission(nativeSessionId: string, approvalId: string, decision: "allow_once" | "deny"): Promise<void>;
  events(nativeSessionId: string): AsyncIterable<NatsumEvent>;
}
