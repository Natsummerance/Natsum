// ../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh-brand/lib/index.js
function brandString(value) {
  return value;
}

// ../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh-client-connection/src/client/random-uuid.ts
function randomUuid() {
  const bytes = globalThis.crypto.getRandomValues(new Uint8Array(16));
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  view.setUint8(6, view.getUint8(6) & 15 | 64);
  view.setUint8(8, view.getUint8(8) & 63 | 128);
  const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

// ../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh-client-connection/src/client/rpc.ts
var CHANNEL_PATTERN = /^\/[A-Za-z0-9._~-]+$/;
var ENDPOINT_SEGMENT_PATTERN = /^[A-Za-z0-9_$.-]+$/;
function createWebConnectionRpc(doFetch, openStream) {
  const send = doFetch ?? ((input, init) => globalThis.fetch(input, init));
  return {
    async call(channel, endpoint, payload, signal) {
      assertTarget(channel, endpoint);
      const rpcId = brandString(randomUuid());
      const message = {
        type: "client-request",
        rpcId,
        method: endpoint,
        payload
      };
      const route = `${channel}/${endpoint}`.slice(1);
      const response = await send(
        route,
        {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify(message),
          ...signal === void 0 ? {} : { signal }
        }
      );
      if (!response.ok) {
        throw new Error(`transport failure for ${channel}/${endpoint}: HTTP ${response.status}`);
      }
      const mediaType = response.headers.get("content-type")?.split(";", 1)[0]?.trim().toLowerCase();
      const full = mediaType === "multipart/form-data" ? await parseBinaryResponse(response) : parseConnectionResponse(await response.json());
      signal?.throwIfAborted();
      if (full.rpcId !== rpcId) {
        throw new Error(`rpcId mismatch for ${endpoint}: sent ${rpcId}, got ${full.rpcId}`);
      }
      return full.result;
    },
    ...openStream === void 0 ? {} : {
      open(channel, endpoint, payload, signal, uplink) {
        assertTarget(channel, endpoint);
        if (channel !== "/api") {
          throw new Error(`connection: worker-local streams require the /api channel, got ${JSON.stringify(channel)}`);
        }
        return openStream(endpoint, payload, signal, uplink);
      }
    }
  };
}
async function parseBinaryResponse(response) {
  const body = await response.formData();
  const fields = /* @__PURE__ */ new Map();
  for (const [name, value] of body) {
    if (fields.has(name)) throw new TypeError("connection: invalid binary response fields");
    fields.set(name, value);
  }
  const metadata = fields.get("metadata");
  fields.delete("metadata");
  if (typeof metadata !== "string") {
    throw new TypeError("connection: invalid binary response fields");
  }
  const envelope = JSON.parse(metadata);
  const full = parseConnectionResponse(envelope);
  if (!full.result.ok || !isRecord(envelope) || !Array.isArray(envelope.attachments) || envelope.attachments.length === 0) {
    throw new TypeError("connection: invalid binary response result");
  }
  const root = { value: full.result.value };
  for (const attachment of envelope.attachments) {
    if (!isRecord(attachment) || attachment.codec !== "bytes" || typeof attachment.part !== "string" || !Array.isArray(attachment.path)) {
      throw new TypeError("connection: invalid binary response attachment");
    }
    const data = fields.get(attachment.part);
    fields.delete(attachment.part);
    if (!(data instanceof Blob)) {
      throw new TypeError("connection: invalid binary response fields");
    }
    let parent = root;
    let key = "value";
    for (const segment of attachment.path) {
      const value = Reflect.get(parent, key);
      if (typeof value !== "object" || value === null) {
        throw new TypeError("connection: invalid binary response path");
      }
      if (Array.isArray(value)) {
        if (typeof segment !== "number" || !Number.isSafeInteger(segment) || segment < 0 || segment >= value.length) {
          throw new TypeError("connection: invalid binary response path");
        }
      } else if (typeof segment !== "string") {
        throw new TypeError("connection: invalid binary response path");
      }
      if (!Object.hasOwn(value, segment)) throw new TypeError("connection: invalid binary response path");
      parent = value;
      key = segment;
    }
    if (Reflect.get(parent, key) !== null) throw new TypeError("connection: invalid binary response placeholder");
    Object.defineProperty(parent, key, {
      value: new Uint8Array(await data.arrayBuffer()),
      enumerable: true,
      writable: true,
      configurable: true
    });
  }
  if (fields.size !== 0) throw new TypeError("connection: invalid binary response fields");
  return {
    rpcId: full.rpcId,
    result: { ok: true, value: root.value }
  };
}
function parseConnectionResponse(value) {
  if (!isRecord(value) || value.type !== "server-response" || typeof value.rpcId !== "string") {
    throw new TypeError("connection: invalid server-response envelope");
  }
  const result = value.result;
  if (!isRecord(result)) throw new TypeError("connection: invalid server-response result");
  if (result.ok === true) {
    return {
      rpcId: brandString(value.rpcId),
      result: { ok: true, value: result.value }
    };
  }
  if (result.ok !== false || !isRecord(result.error)) {
    throw new TypeError("connection: invalid server-response result");
  }
  const error = result.error;
  if (typeof error.code !== "string" || typeof error.message !== "string" || !isRecord(error.details)) {
    throw new TypeError("connection: invalid server-response failure");
  }
  return {
    rpcId: brandString(value.rpcId),
    result: {
      ok: false,
      error: { code: error.code, message: error.message, details: error.details }
    }
  };
}
function isRecord(value) {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
function assertTarget(channel, endpoint) {
  const segments = endpoint.split("/");
  if (!CHANNEL_PATTERN.test(channel) || segments.some((segment) => segment === "" || segment === "." || segment === ".." || !ENDPOINT_SEGMENT_PATTERN.test(segment))) {
    throw new Error(`connection: invalid RPC target ${JSON.stringify(`${channel}/${endpoint}`)}`);
  }
}

// ../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh-client-connection/src/http-bridge.ts
import { Readable } from "node:stream";
var DEFAULT_MAX_REQUEST_BODY_BYTES = 300 * 1024 * 1024;
async function bridge(req, res, apiHandler, peer, maxRequestBodyBytes = DEFAULT_MAX_REQUEST_BODY_BYTES) {
  const abort = new AbortController();
  res.on("close", () => {
    if (!res.writableEnded) abort.abort();
  });
  const url = new URL(req.url ?? "/", "http://dsh.internal");
  const method = req.method ?? "GET";
  const headers = Object.fromEntries(
    Object.entries(req.headers).filter(([, value]) => typeof value === "string")
  );
  const bodyMode = apiHandler.requestBodyMode({ method, url });
  const upperMethod = method.toUpperCase();
  const streamingBody = bodyMode === "streaming" && upperMethod !== "GET" && upperMethod !== "HEAD";
  let request;
  if (bodyMode === "buffered") {
    const declaredLength = req.headers["content-length"];
    if (declaredLength !== void 0 && Number(declaredLength) > maxRequestBodyBytes) {
      res.writeHead(413, { connection: "close" });
      res.end();
      req.destroy();
      return;
    }
    const chunks = [];
    let received = 0;
    for await (const chunk of req) {
      const buffer = chunk;
      received += buffer.byteLength;
      if (received > maxRequestBodyBytes) {
        res.writeHead(413, { connection: "close" });
        res.end();
        req.destroy();
        return;
      }
      chunks.push(buffer);
    }
    request = new Request(url, {
      method,
      headers,
      ...chunks.length > 0 ? { body: Buffer.concat(chunks) } : {},
      signal: abort.signal
    });
  } else if (streamingBody) {
    request = new Request(url, {
      method,
      headers,
      body: Readable.toWeb(req),
      signal: abort.signal,
      duplex: "half"
    });
  } else {
    request = new Request(url, {
      method,
      headers,
      signal: abort.signal
    });
  }
  const response = await apiHandler.fetch(request, peer);
  const requestUnread = streamingBody && !req.readableEnded;
  const responseHeaders = Object.fromEntries(response.headers.entries());
  res.writeHead(response.status, requestUnread ? { ...responseHeaders, connection: "close" } : responseHeaders);
  if (response.body === null) {
    res.end();
    if (requestUnread) req.destroy();
    return;
  }
  for await (const chunk of response.body) {
    if (abort.signal.aborted) continue;
    if (!res.write(chunk) && !res.destroyed) {
      await new Promise((resolve) => {
        const done = () => {
          res.off("drain", done);
          res.off("close", done);
          resolve();
        };
        res.once("drain", done);
        res.once("close", done);
      });
    }
  }
  res.end();
  if (requestUnread) req.destroy();
}
export {
  bridge as bridgeNativeFetch,
  createWebConnectionRpc
};
