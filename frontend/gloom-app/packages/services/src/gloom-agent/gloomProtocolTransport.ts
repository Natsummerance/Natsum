import type { Event, IDisposable } from "@gloom/rpc";
import type { GloomProtocolMessage } from "@gloom/shared";

export type GloomProtocolTransportKind = "stdio" | "websocket" | "memory";

export interface GloomProtocolTransportClosedEvent {
  code?: number | null;
  signal?: NodeJS.Signals | null;
  reason?: string;
}

export interface GloomProtocolTransport extends IDisposable {
  readonly kind: GloomProtocolTransportKind;
  readonly onMessage: Event<GloomProtocolMessage>;
  readonly onClose: Event<GloomProtocolTransportClosedEvent>;
  send(message: GloomProtocolMessage): Promise<void>;
  disposeAndWait?(options?: { deadlineAtMs?: number }): Promise<void>;
}
