// Generated only from vendored source by full-host-plugins/build.mjs. See SOURCE.json and LICENSE.upstream.
var __create = Object.create;
var __defProp = Object.defineProperty;
var __getOwnPropDesc = Object.getOwnPropertyDescriptor;
var __knownSymbol = (name2, symbol) => (symbol = Symbol[name2]) ? symbol : Symbol.for("Symbol." + name2);
var __typeError = (msg) => {
  throw TypeError(msg);
};
var __defNormalProp = (obj, key, value) => key in obj ? __defProp(obj, key, { enumerable: true, configurable: true, writable: true, value }) : obj[key] = value;
var __name = (target, value) => __defProp(target, "name", { value, configurable: true });
var __decoratorStart = (base) => [, , , __create(base?.[__knownSymbol("metadata")] ?? null)];
var __decoratorStrings = ["class", "method", "getter", "setter", "accessor", "field", "value", "get", "set"];
var __expectFn = (fn) => fn !== void 0 && typeof fn !== "function" ? __typeError("Function expected") : fn;
var __decoratorContext = (kind, name2, done, metadata, fns) => ({ kind: __decoratorStrings[kind], name: name2, metadata, addInitializer: (fn) => done._ ? __typeError("Already initialized") : fns.push(__expectFn(fn || null)) });
var __decoratorMetadata = (array, target) => __defNormalProp(target, __knownSymbol("metadata"), array[3]);
var __runInitializers = (array, flags, self, value) => {
  for (var i = 0, fns = array[flags >> 1], n = fns && fns.length; i < n; i++) flags & 1 ? fns[i].call(self) : value = fns[i].call(self, value);
  return value;
};
var __decorateElement = (array, flags, name2, decorators, target, extra) => {
  var fn, it, done, ctx, access, k = flags & 7, s = !!(flags & 8), p = !!(flags & 16);
  var j = k > 3 ? array.length + 1 : k ? s ? 1 : 2 : 0, key = __decoratorStrings[k + 5];
  var initializers = k > 3 && (array[j - 1] = []), extraInitializers = array[j] || (array[j] = []);
  var desc = k && (!p && !s && (target = target.prototype), k < 5 && (k > 3 || !p) && __getOwnPropDesc(k < 4 ? target : { get [name2]() {
    return __privateGet(this, extra);
  }, set [name2](x) {
    return __privateSet(this, extra, x);
  } }, name2));
  k ? p && k < 4 && __name(extra, (k > 2 ? "set " : k > 1 ? "get " : "") + name2) : __name(target, name2);
  for (var i = decorators.length - 1; i >= 0; i--) {
    ctx = __decoratorContext(k, name2, done = {}, array[3], extraInitializers);
    if (k) {
      ctx.static = s, ctx.private = p, access = ctx.access = { has: p ? (x) => __privateIn(target, x) : (x) => name2 in x };
      if (k ^ 3) access.get = p ? (x) => (k ^ 1 ? __privateGet : __privateMethod)(x, target, k ^ 4 ? extra : desc.get) : (x) => x[name2];
      if (k > 2) access.set = p ? (x, y) => __privateSet(x, target, y, k ^ 4 ? extra : desc.set) : (x, y) => x[name2] = y;
    }
    it = (0, decorators[i])(k ? k < 4 ? p ? extra : desc[key] : k > 4 ? void 0 : { get: desc.get, set: desc.set } : target, ctx), done._ = 1;
    if (k ^ 4 || it === void 0) __expectFn(it) && (k > 4 ? initializers.unshift(it) : k ? p ? extra = it : desc[key] = it : target = it);
    else if (typeof it !== "object" || it === null) __typeError("Object expected");
    else __expectFn(fn = it.get) && (desc.get = fn), __expectFn(fn = it.set) && (desc.set = fn), __expectFn(fn = it.init) && initializers.unshift(fn);
  }
  return k || __decoratorMetadata(array, target), desc && __defProp(target, name2, desc), p ? k ^ 4 ? extra : desc : target;
};
var __publicField = (obj, key, value) => __defNormalProp(obj, typeof key !== "symbol" ? key + "" : key, value);
var __accessCheck = (obj, member, msg) => member.has(obj) || __typeError("Cannot " + msg);
var __privateIn = (member, obj) => Object(obj) !== obj ? __typeError('Cannot use the "in" operator on this value') : member.has(obj);
var __privateGet = (obj, member, getter) => (__accessCheck(obj, member, "read from private field"), getter ? getter.call(obj) : member.get(obj));
var __privateSet = (obj, member, value, setter) => (__accessCheck(obj, member, "write to private field"), setter ? setter.call(obj, value) : member.set(obj, value), value);
var __privateMethod = (obj, member, method) => (__accessCheck(obj, member, "access private method"), method);

// backend/natsum-dsh/full-host-plugins/dumps-chat-import/src/index.ts
import { randomUUID } from "node:crypto";
import Schema from "../../../runtime/deps/dsh/node_modules/@deepseek-ai/schemastery/lib/index.cjs";
import { principalOf, Remote, RemoteError, TypertRemoteService } from "../../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh-typert-protocol/lib/index.js";

// backend/natsum-dsh/full-host-plugins/dumps-chat-import/src/importer.ts
import { stat } from "node:fs/promises";
import { extname } from "node:path";
import { brandString as brandString2 } from "../../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh-brand/lib/index.js";
import { SESSION_FORMAT_VERSION } from "../../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh-session/lib/index.js";
import { validateSessionLog } from "../../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh-session-store/lib/index.js";

// backend/natsum-dsh/full-host-plugins/dumps-chat-import/src/conversation.ts
import { createHash } from "node:crypto";
import { brandNumber, brandString } from "../../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh-brand/lib/index.js";
import { normalizeSessionTitle } from "../../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh-session-title/lib/index.js";
import { formatFetchOutput, formatSearchOutput, fetchMetaFromValue, searchMetaFromValue } from "../../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh-tool-web/lib/index.js";

// backend/natsum-dsh/full-host-plugins/dumps-chat-import/src/format.ts
import { z } from "../../../runtime/deps/dsh/node_modules/zod/index.js";
var SUPPORTED_EXPORT_FORMAT_VERSION = 3;
var exportManifest = z.object({ export_format_version: z.number() });
var exportTime = z.string().transform((value, ctx) => {
  const time = parseExportTime(value);
  if (time === void 0) {
    ctx.addIssue({ code: "custom", message: "invalid timestamp" });
    return z.NEVER;
  }
  return time;
});
var exportSessionIndex = z.array(z.object({
  id: z.string().min(1),
  inserted_at: exportTime,
  updated_at: exportTime
}));
var fragmentEnvelope = z.looseObject({ type: z.string() });
var exportMessage = z.object({
  id: z.number().int().nonnegative(),
  parent_id: z.number().int().nonnegative().nullable(),
  role: z.enum(["USER", "ASSISTANT"]),
  status: z.string(),
  inserted_at: z.string(),
  fragments: z.array(fragmentEnvelope)
});
var exportSessionFile = z.object({
  id: z.string().min(1),
  title: z.string().nullable(),
  current_message_id: z.number().int().nonnegative().nullable().optional(),
  inserted_at: z.string(),
  messages: z.array(exportMessage)
});
var optionalText = z.string().nullable().optional();
var optionalStage = z.number().int().nullable().optional();
var searchResult = z.object({
  url: z.string(),
  title: optionalText,
  snippet: optionalText,
  published_at: optionalText
});
var readLinkResult = z.object({
  url: optionalText,
  title: optionalText
});
var fileEntry = z.object({
  id: z.string(),
  file_name: z.string(),
  /** Declared byte size, shown on the synthetic file card; an archive without it reports 0 bytes. */
  file_size: z.number().int().nonnegative().optional().default(0),
  is_image: z.boolean(),
  export_path: z.string().nullable()
});
var knownFragment = z.discriminatedUnion("type", [
  z.object({ type: z.literal("REQUEST"), content: z.string() }),
  z.object({ type: z.literal("RESPONSE"), content: z.string() }),
  z.object({ type: z.literal("THINK"), content: z.string(), elapsed_secs: z.number().nonnegative().nullable().optional() }),
  z.object({ type: z.literal("TEMPLATE_RESPONSE"), content: z.string() }),
  z.object({
    type: z.literal("TOOL_SEARCH"),
    queries: z.array(z.string()),
    results: z.array(searchResult),
    status: z.string().optional(),
    stage_id: optionalStage
  }),
  z.object({
    type: z.literal("TOOL_OPEN"),
    status: z.string(),
    url: z.string().nullable(),
    title: optionalText,
    stage_id: optionalStage
  }),
  z.object({ type: z.literal("TOOL_FIND"), status: z.string(), pattern: z.string().optional(), stage_id: optionalStage }),
  z.object({ type: z.literal("READ_LINK"), results: z.array(readLinkResult) }),
  z.object({ type: z.literal("TOOL_IMAGE_SEARCH"), status: z.string(), results: z.array(z.unknown()), stage_id: optionalStage }),
  z.object({ type: z.literal("PARTIAL_FILE_READ"), ratio: z.number() }),
  z.object({ type: z.literal("TIP"), content: z.string() }),
  z.object({ type: z.literal("FILE"), files: z.array(fileEntry) })
]);
var KNOWN_FRAGMENT_TYPES = new Set(knownFragment.options.map((option) => option.shape.type.value));
function parseKnownFragment(fragment) {
  return KNOWN_FRAGMENT_TYPES.has(fragment.type) ? knownFragment.parse(fragment) : void 0;
}
function parseExportTime(value) {
  const time = Date.parse(value);
  return Number.isSafeInteger(time) && time >= 0 ? time : void 0;
}

// backend/natsum-dsh/full-host-plugins/dumps-chat-import/src/conversation.ts
var IMPORTED_MODEL_SOURCE = { provider: "dumps-chat-export", model: "dumps-chat-export" };
var FETCH_OUTPUT_CHARS = 4e3;
var SYNTHETIC_FILE_ID_PREFIX = "dumps-chat-export:";
var UNFINISHED_STATUS_CODES = /* @__PURE__ */ new Map([
  ["FAILED", "DUMPS_EXPORT_FAILED"],
  ["TIMEOUT", "DUMPS_EXPORT_TIMEOUT"],
  ["CONTEXT_LENGTH_EXCEEDED", "DUMPS_EXPORT_CONTEXT_LENGTH_EXCEEDED"],
  ["INCOMPLETE", "DUMPS_EXPORT_INCOMPLETE"],
  ["WIP", "DUMPS_EXPORT_WIP"]
]);
var ExportConversationError = class extends Error {
  name = "ExportConversationError";
};
function selectBranch(file) {
  const byId = /* @__PURE__ */ new Map();
  let newest;
  for (const message of file.messages) {
    if (byId.has(message.id)) throw new ExportConversationError(`duplicate message id ${message.id}`);
    byId.set(message.id, message);
    if (newest === void 0 || message.id > newest.id) newest = message;
  }
  if (newest === void 0) throw new ExportConversationError("conversation has no messages");
  const current = file.current_message_id;
  const selected = current === null || current === void 0 ? void 0 : byId.get(current);
  const chain = [];
  for (let message = selected ?? newest; ; ) {
    if (chain.length === byId.size) throw new ExportConversationError(`message ${message.id} is part of a parent cycle`);
    chain.push(message);
    if (message.parent_id === null) return chain.reverse();
    const parent = byId.get(message.parent_id);
    if (parent === void 0) throw new ExportConversationError(`message parent ${message.parent_id} does not exist`);
    message = parent;
  }
}
function messageTime(message) {
  const time = parseExportTime(message.inserted_at);
  if (time === void 0) throw new ExportConversationError(`message ${message.id} has an invalid inserted_at`);
  return time;
}
function convertConversation(file, options) {
  const chain = selectBranch(file);
  const log = new LogBuilder(options);
  const normalized = file.title === null ? "" : normalizeSessionTitle(file.title, options.maxTitleBytes);
  const title = normalized.length === 0 ? null : normalized;
  let turn = 0;
  let withdrawn = 0;
  for (let index = 0; index < chain.length; index++) {
    const user = chain[index];
    if (user.role !== "USER") continue;
    const next = chain[index + 1];
    const reply = next?.role === "ASSISTANT" ? next : void 0;
    if (reply !== void 0) index++;
    if (reply?.status === "CONTENT_FILTER") {
      withdrawn++;
      continue;
    }
    turn++;
    log.turn(turn, user, reply);
    if (turn === 1 && title !== null) {
      log.add({ type: "session/title", data: { title, messageSeqs: [], source: { kind: "user" } } });
    }
  }
  if (turn === 0) {
    throw new ExportConversationError(withdrawn === 0 ? "conversation has no user message" : "every question of the conversation was withdrawn by content filtering");
  }
  return { title, createdAt: log.events[0].time, events: log.events };
}
var LogBuilder = class {
  constructor(options) {
    this.options = options;
  }
  events = [];
  time = 0;
  add(event) {
    const seq = brandNumber(this.events.length);
    this.events.push({ ...event, seq, time: this.time });
    return seq;
  }
  turn(turn, user, reply) {
    this.at(messageTime(user));
    this.add({ type: "turn/start", data: { turn } });
    let step = 1;
    this.add({ type: "step/start", data: { turn, step } });
    if (turn === 1) {
      const head = { id: brandString(this.id()), role: "system", content: [], source: { kind: "system-prompt" } };
      this.add({ type: "system/message", data: { turn, step, message: head }, surfaceOp: "append" });
    }
    this.add({ type: "user/message", data: this.userMessage(user), surfaceOp: "append" });
    if (reply === void 0) {
      this.closeTurn(turn, step, failure("DUMPS_EXPORT_NO_REPLY", "The export contains no reply to this message."));
      return;
    }
    this.at(messageTime(reply));
    const { steps, template } = this.replySteps(reply);
    const excluded = excludedReply(reply, template, steps.length);
    if (excluded !== void 0) {
      this.closeTurn(turn, step, { kind: "error", error: excluded });
      return;
    }
    for (const [position, { content, calls, elapsedMs }] of steps.entries()) {
      if (position > 0) {
        step++;
        this.add({ type: "step/start", data: { turn, step } });
      }
      this.time += elapsedMs;
      this.add({ type: "assistant/message", data: { turn, step, message: assistantMessage(this.id(), [...content, ...calls.map((call) => call.block)]), stream: [] }, surfaceOp: "append" });
      const callSeqs = calls.map(({ block }) => this.add({
        type: "tool/call",
        data: { turn, step, callId: block.id, name: block.name, arguments: block.arguments }
      }));
      for (const [callIndex, call] of calls.entries()) {
        this.add({
          type: "tool/result",
          data: { turn, step, message: toolResult(this.id(), call), ...call.meta === void 0 ? {} : { meta: call.meta } },
          surfaceOp: "append",
          // oxlint-disable-next-line typescript/no-non-null-assertion -- one call seq per call
          sourceEventSeqs: [callSeqs[callIndex]]
        });
      }
      if (position < steps.length - 1) this.add({ type: "step/end", data: { turn, step } });
    }
    this.closeTurn(turn, step, { kind: "completed" });
  }
  closeTurn(turn, step, reason) {
    this.add({ type: "step/end", data: { turn, step } });
    this.add({ type: "turn/end", data: { turn, reason } });
  }
  at(time) {
    this.time = Math.max(this.time, time);
  }
  id() {
    return this.options.createId();
  }
  userMessage(message) {
    const attachments = [];
    const lines = [];
    for (const fragment of fragmentsOf(message)) {
      if (fragment.type === "REQUEST") {
        lines.push(fragment.content);
      } else if (fragment.type === "FILE") {
        for (const file of fragment.files) {
          const image = file.is_image ? this.options.images?.get(file.id) : void 0;
          attachments.push(image === void 0 ? { type: "file", attachment: syntheticFileRef(file) } : { type: "image", attachment: image });
        }
      }
    }
    const text = lines.join("\n");
    const content = text.trim().length > 0 ? [...attachments, { type: "text", text }] : attachments.length > 0 ? attachments : [{ type: "text", text: "" }];
    return { id: brandString(this.id()), role: "user", content, source: { kind: "user" } };
  }
  /**
   * Split one reply into steps. A tool fragment that carries a `stage_id`
   * starts a new step when it differs from the stage of the open step;
   * a step opened by text adopts the first stage it sees. Text after a tool
   * call starts a new step. Also reports the first server template.
   */
  replySteps(reply) {
    const steps = [];
    let template;
    let current = emptyStep();
    const pushStep = () => {
      if (current.content.length === 0 && current.calls.length === 0) return;
      steps.push(current);
      current = emptyStep();
    };
    const appendContent = (block) => {
      if (current.calls.length > 0) pushStep();
      current.content.push(block);
    };
    const appendCall = (call, stage) => {
      if (stage !== null) {
        if (current.stage !== null && stage !== current.stage) pushStep();
        current.stage = stage;
      }
      current.calls.push(call);
    };
    for (const fragment of fragmentsOf(reply)) {
      switch (fragment.type) {
        case "THINK":
          if (fragment.content.length > 0) appendContent({ type: "reasoning", text: fragment.content });
          current.elapsedMs += Math.round((fragment.elapsed_secs ?? 0) * 1e3);
          break;
        case "RESPONSE":
          if (fragment.content.length > 0) appendContent({ type: "text", text: fragment.content });
          break;
        case "TOOL_SEARCH": {
          if (fragment.status === "WIP") break;
          const call = searchCall(this.id(), fragment);
          if (call !== void 0) appendCall(call, fragment.stage_id ?? null);
          break;
        }
        case "TOOL_OPEN": {
          const url = nonEmpty(fragment.url);
          if (fragment.status === "WIP" || url === void 0) break;
          appendCall(openCall(this.id(), fragment, url), fragment.stage_id ?? null);
          break;
        }
        case "READ_LINK": {
          const text = linkLines(fragment.results);
          if (text !== void 0) appendContent({ type: "text", text });
          break;
        }
        case "TEMPLATE_RESPONSE":
          template ??= fragment.content;
          break;
        // The website shows none of these as reply text: a page find, an image
        // search, a partial-read notice, and a tip leave no trace in the
        // imported reply, and the reasoning already carries what the model
        // took from them.
        case "TOOL_FIND":
        case "TOOL_IMAGE_SEARCH":
        case "PARTIAL_FILE_READ":
        case "TIP":
        case "REQUEST":
        case "FILE":
          break;
      }
    }
    pushStep();
    return { steps, template };
  }
};
function fragmentsOf(message) {
  const fragments = [];
  for (const [index, envelope] of message.fragments.entries()) {
    let fragment;
    try {
      fragment = parseKnownFragment(envelope);
    } catch (error) {
      throw new ExportConversationError(`message ${message.id} fragment ${index} (${envelope.type}) is malformed`, { cause: error });
    }
    if (fragment !== void 0) fragments.push(fragment);
  }
  return fragments;
}
function excludedReply(reply, template, stepCount) {
  if (template !== void 0) return { code: "DUMPS_EXPORT_TEMPLATE_RESPONSE", message: template };
  if (reply.status !== "FINISHED") {
    return {
      code: UNFINISHED_STATUS_CODES.get(reply.status) ?? "DUMPS_EXPORT_UNFINISHED_REPLY",
      message: `The original reply ended with status ${JSON.stringify(reply.status)} and is excluded from the model context.`
    };
  }
  return stepCount === 0 ? { code: "DUMPS_EXPORT_EMPTY_REPLY", message: "The original reply has no importable content." } : void 0;
}
function failure(code, message) {
  return { kind: "error", error: { code, message } };
}
function syntheticFileRef(file) {
  const digest = createHash("sha256").update(`${SYNTHETIC_FILE_ID_PREFIX}${file.id}`).digest("hex");
  return { attachmentId: brandString(`sha256:${digest}`), name: fileDisplayName(file.file_name), bytes: file.file_size };
}
function fileDisplayName(name2) {
  const leaf = name2.slice(Math.max(name2.lastIndexOf("/"), name2.lastIndexOf("\\")) + 1);
  const clean = leaf.replace(/[\u0000-\u001f\u007f]/gu, "").trim();
  return clean.length === 0 ? "file" : clean;
}
function emptyStep() {
  return { content: [], calls: [], elapsedMs: 0, stage: null };
}
function linkLines(results) {
  const lines = [];
  for (const result of results) {
    const url = nonEmpty(result.url);
    const title = nonEmpty(result.title);
    if (url !== void 0) lines.push(`[${title ?? url}](${url})`);
    else if (title !== void 0) lines.push(title);
  }
  return lines.length === 0 ? void 0 : lines.join("\n");
}
function assistantMessage(id, content) {
  return { id: brandString(id), role: "assistant", content, source: { kind: "model", ...IMPORTED_MODEL_SOURCE } };
}
function toolResult(id, call) {
  return {
    id: brandString(id),
    role: "tool",
    content: call.result,
    isError: call.isError,
    source: { kind: "tool", callId: call.block.id },
    toolCallId: call.block.id
  };
}
function searchCall(id, fragment) {
  const queries = fragment.queries.filter((query) => query.trim().length > 0);
  const block = { type: "tool-call", id: brandString(id), name: "web_search", arguments: JSON.stringify({ queries }) };
  if (fragment.status === "FAILED") {
    return { block, result: [{ type: "text", text: "Error: the export records this search as failed." }], isError: true };
  }
  if (queries.length === 0) return void 0;
  const result = {
    sources: fragment.results.map((source) => {
      const title = nonEmpty(source.title);
      const snippet = nonEmpty(source.snippet);
      const publishedAt = nonEmpty(source.published_at);
      return {
        url: source.url,
        ...title === void 0 ? {} : { title },
        ...snippet === void 0 ? {} : { snippet },
        ...publishedAt === void 0 ? {} : { publishedAt }
      };
    }),
    truncated: false
  };
  return {
    block,
    result: [{ type: "text", text: formatSearchOutput(result) }],
    isError: false,
    meta: searchMetaFromValue(result)
  };
}
function openCall(id, fragment, url) {
  const block = { type: "tool-call", id: brandString(id), name: "web_fetch", arguments: JSON.stringify({ url }) };
  if (fragment.status !== "FINISHED") {
    return { block, result: [{ type: "text", text: "Error: the page could not be opened." }], isError: true };
  }
  const title = nonEmpty(fragment.title);
  const notice = "The page content is not included in the Dumps chat export.";
  const value = {
    url,
    statusCode: 200,
    truncated: false,
    body: { kind: "text", content: title === void 0 ? notice : `${title}

${notice}` }
  };
  return {
    block,
    result: [{ type: "text", text: formatFetchOutput(value, FETCH_OUTPUT_CHARS) }],
    isError: false,
    meta: fetchMetaFromValue(value, FETCH_OUTPUT_CHARS)
  };
}
function nonEmpty(value) {
  return value === null || value === void 0 || value.trim().length === 0 ? void 0 : value;
}

// backend/natsum-dsh/full-host-plugins/dumps-chat-import/src/archive.ts
import { setImmediate as nextTurn } from "node:timers/promises";
import { Unzip, UnzipInflate, unzip } from "../../../runtime/deps/dsh/node_modules/fflate/lib/node.cjs";
var ExportSourceError = class extends Error {
  /**
   * @param reason - failure category shown to the user.
   * @param message - English diagnostic.
   * @param options - underlying cause.
   */
  constructor(reason, message, options) {
    super(message, options);
    this.reason = reason;
  }
  name = "ExportSourceError";
};
var ExportEntryError = class extends Error {
  /**
   * @param message - English diagnostic naming the entry.
   * @param oversized - true when the entry declares or stores more bytes than the per-entry limit, false when it is damaged.
   * @param options - underlying cause.
   */
  constructor(message, oversized, options) {
    super(message, options);
    this.oversized = oversized;
  }
  name = "ExportEntryError";
};
var SLICE_BYTES = 64 * 1024;
async function openExportArchive(archive, maxEntryBytes, signal) {
  const names = [];
  const directory = /* @__PURE__ */ new Map();
  try {
    await unzipAsync(archive, (file) => {
      names.push(file.name);
      directory.set(file.name, { name: file.name, size: file.size, originalSize: file.originalSize, compression: file.compression });
      return false;
    }, signal);
  } catch (error) {
    signal.throwIfAborted();
    throw new ExportSourceError("unreadable-archive", "the uploaded file is not a readable ZIP archive", { cause: error });
  }
  const unique = /* @__PURE__ */ new Set();
  for (const name2 of names) {
    if (unique.has(name2)) throw new ExportSourceError("unreadable-archive", `the archive has more than one entry named ${name2}`);
    unique.add(name2);
  }
  return {
    stream: (handler, streamSignal) => streamEntries(archive, directory, maxEntryBytes, handler, streamSignal),
    read: async (entry, readSignal) => {
      let rejected;
      let files;
      try {
        files = await unzipAsync(archive, (file) => {
          if (file.name !== entry) return false;
          rejected = entrySizeError(file, maxEntryBytes);
          return rejected === void 0;
        }, readSignal);
      } catch (error) {
        readSignal.throwIfAborted();
        throw new ExportEntryError(`${entry} cannot be decompressed`, false, { cause: error });
      }
      if (rejected !== void 0) throw rejected;
      return files[entry];
    }
  };
}
async function streamEntries(archive, directory, maxEntryBytes, handler, signal) {
  const finished = [];
  const finish = (entry) => {
    const failure3 = entry.error ?? sizeFailure(entry, maxEntryBytes);
    finished.push(failure3 === void 0 ? { info: entry.info, data: concat(entry.chunks, entry.received) } : { info: entry.info, error: failure3 });
  };
  const inflate = (file, info) => {
    const entry = { info, chunks: [], received: 0, error: void 0 };
    file.ondata = (dataError, chunk, final) => {
      if (dataError !== null) {
        entry.error ??= new ExportEntryError(`${info.name} cannot be decompressed`, false, { cause: dataError });
      } else if (chunk.length > 0) {
        entry.received += chunk.length;
        if (entry.received <= maxEntryBytes) entry.chunks.push(chunk);
      }
      if (final) finish(entry);
    };
    file.start();
  };
  const reader = new Unzip((file) => {
    const info = directory.get(file.name);
    if (info === void 0) {
      throw new ExportSourceError("unreadable-archive", `the archive contains ${file.name}, which its directory does not list`);
    }
    const error = entrySizeError(info, maxEntryBytes);
    if (error !== void 0) {
      handler.reject(info, error);
      return;
    }
    if (handler.select(info)) inflate(file, info);
  });
  reader.register(UnzipInflate);
  const deliver = async () => {
    for (const item of finished.splice(0)) {
      if ("error" in item) handler.reject(item.info, item.error);
      else await handler.entry(item.info, item.data);
    }
  };
  signal.throwIfAborted();
  for (let offset = 0; offset < archive.length; offset += SLICE_BYTES) {
    const end = Math.min(archive.length, offset + SLICE_BYTES);
    try {
      reader.push(archive.subarray(offset, end), end === archive.length);
    } catch (error) {
      signal.throwIfAborted();
      if (error instanceof ExportSourceError) throw error;
      throw new ExportSourceError("unreadable-archive", "the uploaded file is not a readable ZIP archive", { cause: error });
    }
    await deliver();
    signal.throwIfAborted();
    await nextTurn();
  }
  await deliver();
}
function concat(chunks, size) {
  const data = new Uint8Array(size);
  let offset = 0;
  for (const chunk of chunks) {
    data.set(chunk, offset);
    offset += chunk.length;
  }
  return data;
}
function sizeFailure(entry, maxEntryBytes) {
  if (entry.received > maxEntryBytes) {
    return new ExportEntryError(`${entry.info.name} yields more than the ${maxEntryBytes}-byte entry limit`, true);
  }
  if (entry.received > entry.info.originalSize) {
    return new ExportEntryError(`${entry.info.name} yields more bytes than the ${entry.info.originalSize} bytes it declares`, false);
  }
  return void 0;
}
function entrySizeError(entry, maxEntryBytes) {
  if (entry.originalSize > maxEntryBytes) {
    return new ExportEntryError(
      `${entry.name} declares ${entry.originalSize} uncompressed bytes, more than the ${maxEntryBytes}-byte entry limit`,
      true
    );
  }
  if (entry.size > maxEntryBytes) {
    return new ExportEntryError(`${entry.name} stores ${entry.size} bytes, more than the ${maxEntryBytes}-byte entry limit`, true);
  }
  if (entry.compression === 0 && entry.size !== entry.originalSize) {
    return new ExportEntryError(`${entry.name} declares ${entry.originalSize} uncompressed bytes but stores ${entry.size} bytes`, false);
  }
  return void 0;
}
function unzipAsync(archive, filter, signal) {
  return new Promise((resolve, reject) => {
    signal.throwIfAborted();
    const onAbort = () => {
      terminate();
      reject(signal.reason);
    };
    const terminate = unzip(archive, { filter }, (error, files) => {
      signal.removeEventListener("abort", onAbort);
      if (error === null) resolve(files);
      else reject(error);
    });
    signal.addEventListener("abort", onAbort, { once: true });
  });
}

// backend/natsum-dsh/full-host-plugins/dumps-chat-import/src/importer.ts
var MANIFEST_ENTRY = "manifest.json";
var INDEX_ENTRY = "chat_session_index.json";
var CONVERSATION_ENTRY = /^chat_sessions\/([^/]+)\.json$/u;
var IMAGE_ENTRY = /^chat_sessions\/([^/]+)_files\/[^/]+$/u;
var IMAGE_MEDIA_TYPES = /* @__PURE__ */ new Map([
  [".png", "image/png"],
  [".jpg", "image/jpeg"],
  [".jpeg", "image/jpeg"],
  [".webp", "image/webp"],
  [".gif", "image/gif"]
]);
async function importDumpsChatExport(deps, request, signal) {
  const { limits, workspace } = request;
  const archive = await openExportArchive(request.archive, limits.maxEntryBytes, signal);
  const skipped = [];
  const report = (item) => {
    skipped.push(item);
    deps.warn(`dumps-chat-import: conversation ${item.conversationId} was not imported: ${item.reason}`);
  };
  const manifest = await readMetadata(archive, MANIFEST_ENTRY, { missing: "missing-manifest", damaged: "unreadable-archive" }, signal);
  const version = exportManifest.safeParse(parseJson(manifest));
  if (!version.success || version.data.export_format_version !== SUPPORTED_EXPORT_FORMAT_VERSION) {
    throw new ExportSourceError("unsupported-version", `manifest.json must declare export_format_version ${SUPPORTED_EXPORT_FORMAT_VERSION}`);
  }
  const index = await readMetadata(archive, INDEX_ENTRY, { missing: "missing-index", damaged: "missing-index" }, signal);
  const ranked = parseIndex(index);
  const total = Math.min(limits.maxSessions, ranked.length);
  const chosen = new Map(ranked.slice(0, total).map((row, rank) => [row.id, rank]));
  request.onProgress(0, total);
  const options = { createId: deps.createId, maxTitleBytes: limits.maxTitleBytes };
  const imported = [];
  const handled = /* @__PURE__ */ new Set();
  let outstanding = 0;
  let next = total;
  const assertWorkspace = async () => {
    if (!deps.workspaceRegistered(workspace.id) || !await isDirectory(workspace.path)) {
      throw new ExportSourceError("workspace-not-found", `workspace ${workspace.id} was removed during the import`);
    }
  };
  await assertWorkspace();
  const storedImages = await storeImages(deps, archive, new Set(chosen.keys()), signal);
  signal.throwIfAborted();
  const write = async (conversion, rank, conversationId, title) => {
    let id;
    try {
      id = await writeSession(deps, conversion, workspace.path, signal);
      await attachSession(workspace, id);
    } catch (error) {
      signal.throwIfAborted();
      report({ conversationId, title, reason: errorText(error) });
      return false;
    }
    imported.push({ id, rank });
    request.onProgress(imported.length, total);
    return true;
  };
  const importConversation = async (conversationId, data) => {
    await assertWorkspace();
    const rank = chosen.get(conversationId);
    handled.add(conversationId);
    let file;
    let conversion;
    try {
      file = parseConversation(data);
      conversion = convertWithStoredImages(deps, file, storedImages, options);
    } catch (error) {
      signal.throwIfAborted();
      outstanding += 1;
      report({ conversationId, title: file?.title ?? null, reason: errorText(error) });
      return;
    }
    if (!await write(conversion, rank, conversationId, file.title)) outstanding += 1;
  };
  const handler = {
    select: (entry) => {
      const conversation = conversationIdOf(entry.name);
      return conversation !== void 0 && chosen.has(conversation);
    },
    reject: (entry, error) => {
      const conversation = conversationIdOf(entry.name);
      if (conversation === void 0) return;
      const rank = chosen.get(conversation);
      if (rank === void 0) return;
      handled.add(conversation);
      outstanding += 1;
      report({ conversationId: conversation, title: null, reason: error.message });
    },
    entry: async (entry, data) => {
      await importConversation(conversationIdOf(entry.name), data);
    }
  };
  await archive.stream(handler, signal);
  signal.throwIfAborted();
  for (const [conversationId] of chosen) {
    if (handled.has(conversationId)) continue;
    outstanding += 1;
    report({ conversationId, title: null, reason: "the export has no file for this conversation" });
  }
  while (outstanding > 0 && next < ranked.length) {
    const row = ranked[next];
    next += 1;
    if (await attemptRow(row, next - 1)) outstanding -= 1;
  }
  imported.sort((left, right) => left.rank - right.rank);
  return {
    workspaceId: workspace.id,
    workspacePath: workspace.path,
    sessionIds: imported.map((item) => item.id),
    conversationCount: ranked.length,
    omittedByLimit: ranked.length - next,
    skipped
  };
  async function attemptRow(row, rank) {
    await assertWorkspace();
    const entry = conversationEntry(row.id);
    let file;
    let conversion;
    try {
      const data = await archive.read(entry, signal);
      if (data === void 0) throw new ExportEntryError(`${entry} is not in the export`, false);
      file = parseConversation(data);
      const images = imagePlan(file).size === 0 ? /* @__PURE__ */ new Map() : await storeImages(deps, archive, /* @__PURE__ */ new Set([row.id]), signal);
      conversion = convertWithStoredImages(deps, file, images, options);
    } catch (error) {
      signal.throwIfAborted();
      report({ conversationId: row.id, title: file?.title ?? null, reason: errorText(error) });
      return false;
    }
    return write(conversion, rank, row.id, file.title);
  }
}
async function storeImages(deps, archive, conversations, signal) {
  const stored = /* @__PURE__ */ new Map();
  const attachments = deps.attachments;
  if (attachments === void 0) return stored;
  const handler = {
    select: (entry) => {
      const conversation = imageConversationIdOf(entry.name);
      if (conversation === void 0 || !conversations.has(conversation)) return false;
      if (imageMediaTypeOf(entry.name) !== void 0) return true;
      stored.set(entry.name, { stored: false, reason: "unsupported image type" });
      return false;
    },
    reject: (entry, error) => {
      const conversation = imageConversationIdOf(entry.name);
      if (conversation === void 0 || !conversations.has(conversation)) return;
      stored.set(entry.name, { stored: false, reason: error.message });
    },
    entry: async (entry, data) => {
      const mediaType = imageMediaTypeOf(entry.name);
      try {
        const ref = await attachments.saveImage({ data, mediaType, name: imageNameOf(entry.name) });
        stored.set(entry.name, { stored: true, ref });
      } catch (error) {
        signal.throwIfAborted();
        stored.set(entry.name, { stored: false, reason: errorText(error) });
      }
    }
  };
  await archive.stream(handler, signal);
  return stored;
}
function convertWithStoredImages(deps, file, stored, options) {
  if (deps.attachments === void 0) return convertConversation(file, options);
  const images = referencedImages(deps.warn, imagePlan(file), stored);
  return convertConversation(file, images.size === 0 ? options : { ...options, images });
}
async function readMetadata(archive, name2, reasons, signal) {
  let bytes;
  try {
    bytes = await archive.read(name2, signal);
  } catch (error) {
    signal.throwIfAborted();
    const entryError = error;
    throw new ExportSourceError(entryError.oversized ? "too-large" : reasons.damaged, entryError.message, { cause: error });
  }
  if (bytes === void 0) throw new ExportSourceError(reasons.missing, `the archive has no ${name2}`);
  return bytes;
}
function parseIndex(bytes) {
  const parsed = exportSessionIndex.safeParse(parseJson(bytes));
  if (!parsed.success) throw new ExportSourceError("missing-index", "the archive has no readable chat_session_index.json");
  const rows = /* @__PURE__ */ new Map();
  for (const row of parsed.data) {
    if (rows.has(row.id)) continue;
    rows.set(row.id, { id: row.id, insertedAt: row.inserted_at, updatedAt: row.updated_at });
  }
  if (rows.size === 0) throw new ExportSourceError("no-conversations", "the export contains no importable conversation");
  return [...rows.values()].sort(compareRanks);
}
function compareRanks(left, right) {
  if (left.updatedAt !== right.updatedAt) return right.updatedAt - left.updatedAt;
  if (left.insertedAt !== right.insertedAt) return right.insertedAt - left.insertedAt;
  return left.id < right.id ? -1 : 1;
}
function conversationIdOf(name2) {
  return CONVERSATION_ENTRY.exec(name2)?.[1];
}
function imageConversationIdOf(name2) {
  return IMAGE_ENTRY.exec(name2)?.[1];
}
function imageMediaTypeOf(name2) {
  return IMAGE_MEDIA_TYPES.get(extname(name2).toLowerCase());
}
var IMAGE_FILE_ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}[_-]/iu;
function imageNameOf(name2) {
  const leaf = name2.slice(name2.lastIndexOf("/") + 1);
  return leaf.replace(IMAGE_FILE_ID, "");
}
function conversationEntry(id) {
  return `chat_sessions/${id}.json`;
}
function parseConversation(data) {
  const json = parseJson(data);
  if (json === void 0) throw new Error("invalid conversation file: not valid JSON");
  const parsed = exportSessionFile.safeParse(json);
  if (!parsed.success) throw new Error(`invalid conversation file: ${parsed.error.issues.map((issue) => issue.message).join("; ")}`);
  return parsed.data;
}
function imagePlan(file) {
  const plan = /* @__PURE__ */ new Map();
  for (const message of selectBranch(file)) {
    if (message.role !== "USER") continue;
    for (const envelope of message.fragments) {
      const fragment = parseKnownFragment(envelope);
      if (fragment?.type !== "FILE") continue;
      for (const entry of fragment.files) {
        if (!entry.is_image || entry.export_path === null) continue;
        plan.set(entry.export_path, { fileId: entry.id });
      }
    }
  }
  return plan;
}
function referencedImages(warn, plan, stored) {
  const images = /* @__PURE__ */ new Map();
  for (const [path, planned] of plan) {
    const outcome = stored.get(path);
    if (outcome === void 0) {
      warn(`dumps-chat-import: image ${path} is not stored: not in the export`);
      continue;
    }
    if (!outcome.stored) {
      warn(`dumps-chat-import: image ${path} is not stored: ${outcome.reason}`);
      continue;
    }
    images.set(planned.fileId, outcome.ref);
  }
  return images;
}
async function attachSession(workspace, id) {
  try {
    await workspace.attachSession(id);
  } catch (error) {
    throw new Error(`stored as Session ${id} but not added to the workspace: ${errorText(error)}`, { cause: error });
  }
}
async function writeSession(deps, conversion, cwd, signal) {
  const id = brandString2(deps.createId());
  const header = { version: SESSION_FORMAT_VERSION, id, createdAt: conversion.createdAt, cwd, isSeeded: false };
  validateSessionLog(header, conversion.events);
  signal.throwIfAborted();
  const data = await deps.sessionData.create(header, { seed: conversion.events, signal });
  const handle = await deps.agents.createFromData(data, { mode: "create", signal });
  await handle.dispose();
  return id;
}
async function isDirectory(path) {
  try {
    return (await stat(path)).isDirectory();
  } catch (_missing) {
    return false;
  }
}
function parseJson(bytes) {
  try {
    return JSON.parse(new TextDecoder().decode(bytes));
  } catch (_invalidJson) {
    return void 0;
  }
}
function errorText(error) {
  return error instanceof Error ? error.message : String(error);
}

// backend/natsum-dsh/full-host-plugins/dumps-chat-import/src/protocol.ts
var UPLOAD_PATH = "/api/dumps-chat-import/archive";
var UPLOAD_ROUTE = UPLOAD_PATH.slice(1);

// backend/natsum-dsh/full-host-plugins/dumps-chat-import/src/upload.ts
var NDJSON_HEADERS = {
  "content-type": "application/x-ndjson; charset=utf-8",
  // Compression middleware honors no-transform, so progress lines are not held back.
  "cache-control": "no-store, no-transform",
  "x-content-type-options": "nosniff"
};
function createUploadRoute(handler) {
  return async (request) => {
    const mediaType = request.headers.get("content-type")?.split(";", 1)[0]?.trim().toLowerCase();
    if (mediaType !== "application/octet-stream") {
      return new Response("content type must be application/octet-stream", { status: 415 });
    }
    const workspaceId = new URL(request.url).searchParams.get("workspaceId");
    if (workspaceId === null || workspaceId === "") return new Response("workspaceId is required", { status: 400 });
    const claim = handler.claim();
    if (claim === void 0) {
      await request.body?.cancel();
      return failure2("busy", "another import is running");
    }
    let streaming = false;
    try {
      const workspace = handler.workspace(workspaceId);
      if (workspace === void 0) {
        await request.body?.cancel();
        return failure2("workspace-not-found", `workspace ${workspaceId} does not exist`);
      }
      const cancel = new AbortController();
      const signal = AbortSignal.any([claim.signal, request.signal, cancel.signal]);
      const archive = await readBounded(request, handler.maxUploadBytes, signal);
      if (archive === void 0) return failure2("too-large", `the archive exceeds ${handler.maxUploadBytes} bytes`);
      streaming = true;
      return new Response(importStream(handler, archive, workspace, claim, cancel, signal), { status: 200, headers: NDJSON_HEADERS });
    } finally {
      if (!streaming) claim.release();
    }
  };
}
function importStream(handler, archive, workspace, claim, cancel, signal) {
  let open = true;
  return new ReadableStream({
    start: (controller) => {
      const send = (line) => {
        if (open) controller.enqueue(encodeLine(line));
      };
      const end = () => {
        if (open) controller.close();
        open = false;
      };
      handler.import(archive, workspace, (done, total) => {
        send({ type: "progress", done, total });
      }, signal).then(
        (value) => {
          send({ type: "outcome", outcome: { ok: true, value } });
          end();
        },
        (error) => {
          if (signal.aborted) {
            end();
          } else if (error instanceof ExportSourceError) {
            send(outcomeLine(error.reason, error.message));
            end();
          } else {
            handler.failed(error);
            controller.error(error);
            open = false;
          }
        }
      ).finally(() => {
        claim.release();
      });
    },
    cancel: () => {
      open = false;
      cancel.abort();
    }
  });
}
async function readBounded(request, limit, signal) {
  const declared = Number(request.headers.get("content-length") ?? Number.NaN);
  if (declared > limit) {
    await request.body?.cancel();
    return void 0;
  }
  let buffer = new Uint8Array(Number.isSafeInteger(declared) && declared >= 0 ? declared : 0);
  let total = 0;
  if (request.body !== null) {
    const reader = request.body.getReader();
    const stop = () => {
      reader.cancel(signal.reason).catch(() => void 0);
    };
    signal.addEventListener("abort", stop, { once: true });
    try {
      for (let chunk = await reader.read(); !chunk.done; chunk = await reader.read()) {
        const end = total + chunk.value.byteLength;
        if (end > limit) {
          await reader.cancel();
          return void 0;
        }
        if (end > buffer.byteLength) {
          const grown = new Uint8Array(Math.min(limit, Math.max(end, buffer.byteLength * 2)));
          grown.set(buffer.subarray(0, total));
          buffer = grown;
        }
        buffer.set(chunk.value, total);
        total = end;
      }
    } finally {
      signal.removeEventListener("abort", stop);
    }
  }
  signal.throwIfAborted();
  return total === buffer.byteLength ? buffer : buffer.subarray(0, total);
}
function encodeLine(line) {
  return new TextEncoder().encode(`${JSON.stringify(line)}
`);
}
function outcomeLine(reason, message) {
  return { type: "outcome", outcome: { ok: false, error: { reason, message } } };
}
function failure2(reason, message) {
  return new Response(encodeLine(outcomeLine(reason, message)), { status: 200, headers: NDJSON_HEADERS });
}

// backend/natsum-dsh/full-host-plugins/dumps-chat-import/src/index.ts
var _limits_dec, _a, _init;
var DumpsChatImportService = class extends (_a = TypertRemoteService, _limits_dec = [Remote], _a) {
  constructor(ctx, config) {
    super(ctx, "dumpsChatImport", { namespace: "dumpsChatImport" });
    this.config = config;
    __runInitializers(_init, 5, this);
    /** The running import, which owns the single import slot. */
    __publicField(this, "active");
    const route = createUploadRoute({
      maxUploadBytes: config.maxUploadBytes,
      claim: () => this.claim(),
      // The registry lookup validates the wire id; an unknown id answers undefined.
      workspace: (id) => ctx.workspaceRegistry.get(id),
      import: (archive, workspace, onProgress, signal) => importDumpsChatExport({
        sessionData: ctx.sessionData,
        agents: ctx.agents,
        attachments: ctx.get("attachments"),
        workspaceRegistered: (id) => ctx.workspaceRegistry.get(id) !== void 0,
        createId: () => randomUUID(),
        warn: (message) => {
          ctx.logger.warn(message);
        }
      }, {
        archive,
        workspace,
        limits: { maxSessions: config.maxSessions, maxEntryBytes: config.maxEntryBytes, maxTitleBytes: config.maxTitleBytes },
        onProgress
      }, signal),
      failed: (error) => {
        ctx.logger.error("dumps-chat-import: import failed", error);
      }
    });
    ctx.effect(
      () => ctx.connection.fetch.register({ path: UPLOAD_PATH, methods: ["POST"], requestBody: "streaming", fetch: route }),
      "dumps-chat-import: upload route"
    );
    ctx.effect(() => async () => {
      this.active?.controller.abort();
      await this.active?.settled;
    }, "dumps-chat-import: running import");
  }
  limits(signal) {
    signal.throwIfAborted();
    if (principalOf(this.ctx.invocation) !== void 0) {
      throw new RemoteError("dumpsChatImport/owner-only", "only the owner may import Dumps chat exports", {});
    }
    return { maxUploadBytes: this.config.maxUploadBytes };
  }
  claim() {
    if (this.active !== void 0) return void 0;
    const controller = new AbortController();
    const { promise: settled, resolve: settle } = Promise.withResolvers();
    this.active = { controller, settled };
    return {
      signal: controller.signal,
      release: () => {
        this.active = void 0;
        settle();
      }
    };
  }
};
_init = __decoratorStart(_a);
__decorateElement(_init, 1, "limits", _limits_dec, DumpsChatImportService);
__decoratorMetadata(_init, DumpsChatImportService);
__publicField(DumpsChatImportService, "inject", ["typert", "connection", "agents", "sessionData", "sessionPersistence", "workspaceRegistry"]);
__publicField(DumpsChatImportService, "Config", Schema.object({
  maxSessions: Schema.natural().min(1).default(1e3).description("Most Sessions one import writes, choosing the conversations the export index lists as most recently updated."),
  maxUploadBytes: Schema.natural().min(1).default(512 * 1024 * 1024).description("Largest export archive, in bytes, one upload may carry; the whole archive is held in memory while it is imported."),
  maxEntryBytes: Schema.natural().min(1).default(256 * 1024 * 1024).description("Largest declared uncompressed size, in bytes, of one archive entry; larger entries are not decompressed."),
  maxTitleBytes: Schema.natural().min(1).default(80).description("Largest UTF-8 size, in bytes, of an imported title; keep it equal to the session-title maxTitleBytes.")
}));

// backend/natsum-dsh/full-host-plugins/dumps-chat-import/metadata/remote.js
import { z as z2 } from "../../../runtime/deps/dsh/node_modules/zod/index.js";
import { createTypertRemoteInfo } from "../../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh-typert-protocol/lib/types/remote-info.js";
var _dumps_dumps_dumps_chat_import_dumpsChatImport_limits_result$schema$value;
var _dumps_dumps_dumps_chat_import_dumpsChatImport_limits_result$schema = () => _dumps_dumps_dumps_chat_import_dumpsChatImport_limits_result$schema$value ??= z2.object({
  "maxUploadBytes": z2.number().describe("Largest export archive, in bytes, one upload may carry.")
});
var TYPERT_REMOTE = createTypertRemoteInfo({
  package: "@dumps/dumps-dumps-chat-import",
  methods: {
    "dumpsChatImport/limits": {
      service: "dumpsChatImport",
      description: "Report the limits the browser checks before uploading. Only the owner may import, so every other principal is refused.",
      invocation: { kind: "direct" },
      parameters: [],
      cancellation: { parameter: "signal" },
      result: {
        mode: "strict",
        typeSymbol: "@dumps/dumps-dumps-chat-import/types#DumpsChatImportLimits",
        create: _dumps_dumps_dumps_chat_import_dumpsChatImport_limits_result$schema,
        description: "the largest accepted archive size.",
        jsonSchema: { "type": "object", "properties": { "maxUploadBytes": { "type": "number", "description": "Largest export archive, in bytes, one upload may carry." } }, "required": ["maxUploadBytes"], "additionalProperties": true }
      },
      sourceLocation: { "file": "packages/experimental/dumps-chat-import/src/index.ts", "line": 113, "column": 3 }
    }
  }
}, z2);
var remote_default = TYPERT_REMOTE;

// <stdin>
var name = "natsum-original-dumps-chat-import";
var inject = [...DumpsChatImportService.inject ?? [], "typert"];
var Config = DumpsChatImportService.Config;
function apply(ctx, config) {
  ctx.typert.remotes.register(remote_default);
  ctx.plugin(DumpsChatImportService, config);
}
export {
  Config,
  DumpsChatImportService as Original,
  apply,
  inject,
  name,
  remote_default as remoteContribution
};
