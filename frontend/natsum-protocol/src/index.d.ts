export type CapabilityStatus = 'yes' | 'no' | 'unknown';
export type EventDurability = 'transient' | 'committed' | 'unknown';
export interface ModelCapability {
  id: string;
  provider: string;
  effortValues: string[];
  tools: CapabilityStatus;
  images: CapabilityStatus;
}
export interface ExecutorCapabilities {
  executor: string;
  version: string;
  supports: Record<string, CapabilityStatus>;
  models: ModelCapability[];
}
export interface NatsumEvent {
  schemaVersion: 1;
  eventId: string;
  jobId: string;
  sessionId: string;
  sequence: number;
  occurredAt: string;
  executor: string;
  nativeSessionId?: string;
  nativeTurnId?: string;
  kind: 'state' | 'text' | 'reasoning' | 'tool' | 'approval' | 'usage' | 'error' | 'gap';
  durability: EventDurability;
  data: unknown;
  rawRef?: string;
}

export interface TransportOptions { signal?: AbortSignal; uplink?: AsyncIterable<unknown> }
export interface NatsumTransport {
  call(operation: string, request: unknown, options: { signal?: AbortSignal }): Promise<unknown>;
  open?(operation: string, request: unknown, options: TransportOptions): AsyncIterable<unknown>;
}
export interface NatsumClient {
  call(operation: string, request: unknown, options?: { signal?: AbortSignal }): Promise<unknown>;
  open(operation: string, request: unknown, options?: TransportOptions): AsyncIterable<unknown>;
}
export class NatsumProtocolError extends Error {
  constructor(code: string, message: string, details?: object);
  readonly code: string;
  readonly details: object;
}
export function createNatsumClient(transport: NatsumTransport): NatsumClient;

/** The codec supplies the precise translation; no Gloom payload equivalence is assumed. */
export interface GloomFileCodec {
  operation: string;
  request(...args: any[]): unknown;
  response(result: unknown): any;
}
export type GloomFileMethod = 'searchWorkspaceFiles' | 'readdir' | 'stat' | 'checkFilesExist' | 'resolvePath' | 'ensureConversationWorkspace' | 'createDefaultWorkspace' | 'createScratchWorkspace' | 'readTextFile' | 'readMediaPreview' | 'readFileRange' | 'readBinaryPreview' | 'listWorkspaceFilesLength' | 'listWorkspaceFilesRange' | 'readWorkspaceFileSearchIgnore' | 'applyWorkspaceFileSearchIgnoreTransform' | 'writeWorkspaceFileSearchIgnore' | 'readDesignSourceFile' | 'writeDesignSourceFile';
/** Partial: unregistered methods are absent; not a complete IFileService. */
export function createGloomFileAdapter(client: Pick<NatsumClient, 'call'>, codecs: Partial<Record<GloomFileMethod, GloomFileCodec>>): Partial<Record<GloomFileMethod, (...args: any[]) => Promise<any>>>;

export interface DumpsRoute {
  channel: string;
  endpoint: string;
  kind: 'call' | 'stream';
  operation: string;
  request(payload: unknown): unknown;
  response(resultOrItem: unknown): unknown;
}
export type DumpsRpcResult = { ok: true; value: unknown } | { ok: false; error: { code: string; message: string; details: object } };
export interface DumpsConnectionRpc {
  call(channel: string, endpoint: string, payload: unknown, signal?: AbortSignal): Promise<DumpsRpcResult>;
  open(channel: string, endpoint: string, payload: unknown, signal: AbortSignal, uplink?: AsyncIterable<unknown>): AsyncIterable<unknown>;
}
export function createDumpsRpcAdapter(client: NatsumClient, routes?: DumpsRoute[]): DumpsConnectionRpc;
