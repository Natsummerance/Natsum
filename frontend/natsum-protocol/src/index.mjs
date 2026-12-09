/** Explicit, transport-independent boundary. Nothing here opens a connection. */
export class NatsumProtocolError extends Error {
  constructor(code, message, details = {}) {
    super(message);
    this.name = 'NatsumProtocolError';
    this.code = code;
    this.details = details;
  }
}

function requireFunction(value, label) {
  if (typeof value !== 'function') throw new TypeError(`${label} must be a function`);
  return value;
}

function checkSignal(signal) {
  if (signal?.aborted) {
    if (typeof signal.throwIfAborted === 'function') signal.throwIfAborted();
    throw new DOMException('The operation was aborted', 'AbortError');
  }
}

/**
 * The transport owns authorization, framing, persistence, execution, cancellation,
 * event ordering and reconnect behavior. This client does not invent any of them.
 * call(operation, request, {signal}) and open(operation, request, {signal,uplink})
 * are injected explicitly; no URL, fetch, process, or default backend exists.
 */
export function createNatsumClient(transport) {
  if (!transport || typeof transport !== 'object') throw new TypeError('transport is required');
  const call = requireFunction(transport.call, 'transport.call');
  return Object.freeze({
    async call(operation, request, options = {}) {
      if (typeof operation !== 'string' || operation.length === 0) throw new TypeError('operation is required');
      checkSignal(options.signal);
      return call.call(transport, operation, request, { signal: options.signal });
    },
    open(operation, request, options = {}) {
      if (typeof operation !== 'string' || operation.length === 0) throw new TypeError('operation is required');
      checkSignal(options.signal);
      if (typeof transport.open !== 'function') throw new NatsumProtocolError('unsupported', `Stream not available: ${operation}`);
      const stream = transport.open(operation, request, { signal: options.signal, uplink: options.uplink });
      if (!stream || typeof stream[Symbol.asyncIterator] !== 'function') throw new TypeError('transport.open must return an AsyncIterable');
      return stream;
    },
  });
}

function assertCodec(codec, label) {
  if (!codec || typeof codec.operation !== 'string' || codec.operation.length === 0) throw new TypeError(`${label}.operation is required`);
  requireFunction(codec.request, `${label}.request`);
  requireFunction(codec.response, `${label}.response`);
  return codec;
}

/**
 * A deliberately partial IFileService facade. Registered methods correspond to
 * real Gloom names; codecs must preserve each upstream method's semantics and
 * response shape. Unregistered methods are absent, never fake successes.
 */
export function createGloomFileAdapter(client, codecs) {
  const names = new Set(['searchWorkspaceFiles', 'readdir', 'stat', 'checkFilesExist', 'resolvePath', 'ensureConversationWorkspace', 'createDefaultWorkspace', 'createScratchWorkspace', 'readTextFile', 'readMediaPreview', 'readFileRange', 'readBinaryPreview', 'listWorkspaceFilesLength', 'listWorkspaceFilesRange', 'readWorkspaceFileSearchIgnore', 'applyWorkspaceFileSearchIgnoreTransform', 'writeWorkspaceFileSearchIgnore', 'readDesignSourceFile', 'writeDesignSourceFile']);
  if (!client || typeof client.call !== 'function') throw new TypeError('client.call is required');
  const service = Object.create(null);
  for (const [name, value] of Object.entries(codecs ?? {})) {
    if (!names.has(name)) throw new TypeError(`Unknown Gloom IFileService method: ${name}`);
    const codec = assertCodec(value, name);
    service[name] = async (...args) => {
      const request = codec.request(...args);
      const result = await client.call(codec.operation, request);
      return codec.response(result);
    };
  }
  return Object.freeze(service);
}

function rpcFailure(error) {
  if (error instanceof NatsumProtocolError) {
    return { ok: false, error: { code: error.code, message: error.message, details: error.details } };
  }
  throw error;
}

function routeKey(channel, endpoint) { return `${channel}\u0000${endpoint}`; }

/**
 * A Dumps ClientConnectionRpc-shaped object. Codecs are explicit because a
 * Dumps gateway payload/result is not automatically a Natsum request/result.
 * Unary failures use Dumps' ConnectionRpcResult envelope; stream failures throw.
 */
export function createDumpsRpcAdapter(client, routes = []) {
  if (!client || typeof client.call !== 'function' || typeof client.open !== 'function') throw new TypeError('client.call and client.open are required');
  const table = new Map();
  for (const route of routes) {
    if (typeof route.channel !== 'string' || !route.channel.startsWith('/') || typeof route.endpoint !== 'string' || !route.endpoint) throw new TypeError('route requires channel and endpoint');
    if (route.kind !== 'call' && route.kind !== 'stream') throw new TypeError('route.kind must be call or stream');
    assertCodec(route, `${route.channel}/${route.endpoint}`);
    const key = routeKey(route.channel, route.endpoint);
    if (table.has(key)) throw new TypeError(`Duplicate route: ${route.channel}/${route.endpoint}`);
    table.set(key, route);
  }
  function getRoute(channel, endpoint, kind) {
    const route = table.get(routeKey(channel, endpoint));
    if (!route || route.kind !== kind) throw new NatsumProtocolError('unsupported', `No ${kind} mapping for ${channel}/${endpoint}`);
    return route;
  }
  return Object.freeze({
    async call(channel, endpoint, payload, signal) {
      try {
        checkSignal(signal);
        const route = getRoute(channel, endpoint, 'call');
        const value = await client.call(route.operation, route.request(payload), { signal });
        checkSignal(signal);
        return { ok: true, value: route.response(value) };
      } catch (error) {
        return rpcFailure(error);
      }
    },
    open(channel, endpoint, payload, signal, uplink) {
      const route = getRoute(channel, endpoint, 'stream');
      const source = client.open(route.operation, route.request(payload), { signal, uplink });
      return (async function* () {
        for await (const item of source) {
          checkSignal(signal);
          yield route.response(item);
        }
      })();
    },
  });
}
