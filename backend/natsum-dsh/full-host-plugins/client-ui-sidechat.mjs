// Generated only from vendored source by full-host-plugins/build.mjs. See SOURCE.json and LICENSE.upstream.
var __create = Object.create;
var __defProp = Object.defineProperty;
var __getOwnPropDesc = Object.getOwnPropertyDescriptor;
var __getOwnPropNames = Object.getOwnPropertyNames;
var __hasOwnProp = Object.prototype.hasOwnProperty;
var __knownSymbol = (name2, symbol) => (symbol = Symbol[name2]) ? symbol : Symbol.for("Symbol." + name2);
var __typeError = (msg) => {
  throw TypeError(msg);
};
var __defNormalProp = (obj, key, value) => key in obj ? __defProp(obj, key, { enumerable: true, configurable: true, writable: true, value }) : obj[key] = value;
var __name = (target, value) => __defProp(target, "name", { value, configurable: true });
var __export = (target, all) => {
  for (var name2 in all)
    __defProp(target, name2, { get: all[name2], enumerable: true });
};
var __copyProps = (to, from, except, desc) => {
  if (from && typeof from === "object" || typeof from === "function") {
    for (let key of __getOwnPropNames(from))
      if (!__hasOwnProp.call(to, key) && key !== except)
        __defProp(to, key, { get: () => from[key], enumerable: !(desc = __getOwnPropDesc(from, key)) || desc.enumerable });
  }
  return to;
};
var __reExport = (target, mod, secondTarget) => (__copyProps(target, mod, "default"), secondTarget && __copyProps(secondTarget, mod, "default"));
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
var __using = (stack, value, async) => {
  if (value != null) {
    if (typeof value !== "object" && typeof value !== "function") __typeError("Object expected");
    var dispose, inner;
    if (async) dispose = value[__knownSymbol("asyncDispose")];
    if (dispose === void 0) {
      dispose = value[__knownSymbol("dispose")];
      if (async) inner = dispose;
    }
    if (typeof dispose !== "function") __typeError("Object not disposable");
    if (inner) dispose = function() {
      try {
        inner.call(this);
      } catch (e) {
        return Promise.reject(e);
      }
    };
    stack.push([async, dispose, value]);
  } else if (async) {
    stack.push([async]);
  }
  return value;
};
var __callDispose = (stack, error, hasError) => {
  var E = typeof SuppressedError === "function" ? SuppressedError : function(e, s, m, _) {
    return _ = Error(m), _.name = "SuppressedError", _.error = e, _.suppressed = s, _;
  };
  var fail = (e) => error = hasError ? new E(e, error, "An error was suppressed during disposal") : (hasError = true, e);
  var next = (it) => {
    while (it = stack.pop()) {
      try {
        var result = it[1] && it[1].call(it[2]);
        if (it[0]) return Promise.resolve(result).then(next, (e) => (fail(e), next()));
      } catch (e) {
        fail(e);
      }
    }
    if (hasError) throw error;
  };
  return next();
};

// cordis-const-enum:@dumps/cordis
var cordis_exports = {};
__export(cordis_exports, {
  FiberState: () => FiberState
});
__reExport(cordis_exports, natsum_cordis_runtime_star);
import * as natsum_cordis_runtime_star from "../../../runtime/deps/dsh/node_modules/@deepseek-ai/cordis/lib/index.js";
var FiberState = Object.freeze({ "PENDING": 0, "LOADING": 1, "ACTIVE": 2, "FAILED": 3, "DISPOSED": 4, "UNLOADING": 5 });

// backend/natsum-dsh/full-host-plugins/client-ui-sidechat/src/index.ts
import { Remote, TypertRemoteService } from "../../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh-typert-protocol/lib/index.js";

// backend/natsum-dsh/full-host-plugins/client-ui-sidechat/src/fork.ts
import { randomUUID } from "node:crypto";
import { installModelSelection } from "../../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh-agent/lib/index.js";
import { brandString } from "../../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh-brand/lib/index.js";
import { buildForkSeed } from "../../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh-session/lib/index.js";
import { SessionLogOffset } from "../../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh-session/lib/index.js";
import { SessionQueryError } from "../../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh-session-query/lib/index.js";
import { RemoteError } from "../../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh-typert-protocol/lib/index.js";
function latestStartedBoundary(events, persistedEventCount) {
  const stored = persistedEventCount === void 0 ? events : events.slice(0, persistedEventCount);
  if (stored.findLast((event) => event.type === "turn/start") === void 0) return void 0;
  return stored.at(-1)?.seq;
}
async function forkWorkspace(ctx, source) {
  const workspaces = ctx.workspaceRegistry.list();
  const direct = workspaces.find((workspace) => workspace.sessionIds.includes(source.id));
  if (direct !== void 0 || source.parentSession === void 0) return direct;
  const lineage = await ctx.sessionQuery.traceSession(source.id);
  for (const ancestor of lineage.ancestors) {
    const workspace = workspaces.find((candidate) => candidate.sessionIds.includes(ancestor.header.id));
    if (workspace !== void 0) return workspace;
  }
  return void 0;
}
async function sideComposition(ctx, source) {
  const presets = ctx.get("agentPresets");
  if (presets === void 0) {
    return { setup: (agentCtx, agent) => {
      agent.inbox.clear();
      installModelSelection(agentCtx);
    } };
  }
  const agentPreset = (await presets.resolve(source.projections?.values.agentPreset ?? void 0)).id;
  return {
    agentPreset,
    setup: async (agentCtx, agent) => {
      agent.inbox.clear();
      installModelSelection(agentCtx);
      await presets.mount(agentCtx, agentPreset);
    }
  };
}
async function forkSideConversation(ctx, sessionId) {
  var _stack = [];
  try {
    let observed;
    try {
      observed = await ctx.sessionQuery.observeSession(sessionId);
    } catch (error) {
      if (error instanceof SessionQueryError && error.code === "SESSION_QUERY_SESSION_NOT_FOUND") {
        throw new RemoteError("session/not-found", `session "${sessionId}" not found`, { sessionId });
      }
      throw new RemoteError("gateway/internal", `fork source unavailable for session "${sessionId}": ${String(error)}`, {});
    }
    const source = __using(_stack, observed);
    if (source.header.origin === "subagent") {
      throw new RemoteError("gateway/bad-request", "a subagent Session cannot be the source of a side conversation", {});
    }
    if (source.header.origin === "side") {
      throw new RemoteError("gateway/bad-request", "a side conversation cannot be the source of another side conversation", {});
    }
    const boundary = latestStartedBoundary(source.events, source.persistedEventCount);
    if (boundary === void 0 || source.events[boundary]?.seq !== boundary) {
      throw new RemoteError("session/fork-unavailable", `session "${sessionId}" has no started turn to fork from`, { sessionId });
    }
    const seed = buildForkSeed(source.events, boundary);
    const endSeq = SessionLogOffset(Math.min(boundary + 1, source.persistedEventCount ?? boundary + 1));
    let workspace;
    try {
      workspace = await forkWorkspace(ctx, source.header);
    } catch (error) {
      throw new RemoteError("gateway/internal", `failed to resolve fork workspace for session "${sessionId}": ${String(error)}`, {});
    }
    const childId = brandString(`session-${randomUUID()}`);
    const composition = await sideComposition(ctx, source);
    try {
      const { provider, model } = ctx.agentDefaultModel.currentSelection();
      await ctx.agents.create({
        sessionId: childId,
        seed,
        parentSource: { sessionId, endSeq },
        inheritedEventCount: SessionLogOffset(boundary + 1),
        meta: {
          ...source.header.cwd === void 0 ? {} : { cwd: source.header.cwd },
          isSeeded: true,
          origin: "side",
          parentSession: sessionId,
          ...composition.agentPreset === void 0 ? {} : { agentPreset: composition.agentPreset }
        },
        agentOptions: { provider, model },
        setup: composition.setup
      });
    } catch (error) {
      throw new RemoteError("gateway/internal", `failed to fork session "${sessionId}": ${String(error)}`, {});
    }
    if (workspace !== void 0) {
      try {
        await workspace.attachSession(childId);
      } catch (error) {
        throw new RemoteError(
          "session/workspace-attach-failed",
          `session "${childId}" was forked but could not attach to workspace "${workspace.id}": ${String(error)}`,
          { sessionId: childId, workspaceId: workspace.id }
        );
      }
    }
    return { sessionId: childId };
  } catch (_) {
    var _error = _, _hasError = true;
  } finally {
    __callDispose(_stack, _error, _hasError);
  }
}

// backend/natsum-dsh/full-host-plugins/client-ui-sidechat/src/projection.ts
import { z } from "../../../runtime/deps/dsh/node_modules/zod/index.js";
import { brandString as brandString2 } from "../../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh-brand/lib/index.js";
import { appendPluginRecord, pluginRecordOf } from "../../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh-session-store/lib/index.js";
var FORKED_RECORD = "plugin:client-ui-sidechat/forked";
var sessionIdSchema = z.string().min(1).transform((value) => brandString2(value));
var recordSchema = z.object({
  sourceId: sessionIdSchema,
  childId: sessionIdSchema,
  childCreatedAt: z.number()
}).strict();
var stateSchema = z.object({
  self: sessionIdSchema,
  ids: z.array(sessionIdSchema)
}).strict();
var sideConversationsProjection = {
  key: "sideConversations",
  stateVersion: 1,
  stateSchema,
  init: (header) => ({ self: header.id, ids: [] }),
  apply: (state, event) => {
    const record = pluginRecordOf(event);
    if (record?.type !== FORKED_RECORD) return state;
    const parsed = recordSchema.safeParse(record.data);
    if (!parsed.success || parsed.data.sourceId !== state.self || state.ids.includes(parsed.data.childId)) return state;
    return { ...state, ids: [...state.ids, parsed.data.childId] };
  },
  wire: { viewSchema: z.array(sessionIdSchema), view: (state) => [...state.ids] }
};
function recordSideConversation(source, child) {
  appendPluginRecord(source, FORKED_RECORD, { sourceId: source.id, childId: child.id, childCreatedAt: child.createdAt });
}

// backend/natsum-dsh/full-host-plugins/client-ui-sidechat/src/index.ts
var _fork_dec, _init, _a;
var SidechatController = class extends (_a = TypertRemoteService) {
  /** @param ctx - Host context. */
  constructor(ctx) {
    super(ctx, "sidechat");
    __runInitializers(_init, 5, this);
  }
  fork(request) {
    return forkSideConversation(this.ctx, request.sessionId);
  }
  async [(_fork_dec = [Remote("fork")], cordis_exports.Service.init)]() {
    const ctx = this.ctx;
    const projection = await ctx.sessionProjections.register(sideConversationsProjection);
    ctx.fiber.assertActive();
    const pending = /* @__PURE__ */ new Set();
    ctx.on("agent/created", ({ agent, source: start }) => {
      const { header } = agent.session;
      if (start !== "startup" || header.origin !== "side" || header.parentSession === void 0) return;
      const source = header.parentSession;
      const task = (async () => {
        await Promise.resolve();
        let resident = ctx.sessions.get(source);
        if (resident === void 0) {
          const resolved = await ctx.sessionController.resolveAgent(source);
          if ("error" in resolved) throw resolved.error;
          resident = resolved.agent.session;
        }
        if (projection.stateOf(resident).ids.includes(header.id)) return;
        recordSideConversation(resident, header);
      })().catch((error) => {
        ctx.logger.warn(`sidechat: recording side conversation "${header.id}" on "${source}" failed: ${String(error)}`);
      });
      pending.add(task);
      void task.finally(() => {
        pending.delete(task);
      });
    });
    ctx.effect(() => async () => {
      await Promise.allSettled(pending);
    }, "sidechat: pending side conversation records");
  }
};
_init = __decoratorStart(_a);
__decorateElement(_init, 1, "fork", _fork_dec, SidechatController);
__decoratorMetadata(_init, SidechatController);
__publicField(SidechatController, "inject", [
  "agents",
  "sessions",
  "sessionProjections",
  "sessionController",
  "sessionQuery",
  "agentDefaultModel",
  "workspaceRegistry"
]);

// backend/natsum-dsh/full-host-plugins/client-ui-sidechat/metadata/remote.js
import { z as z2 } from "../../../runtime/deps/dsh/node_modules/zod/index.js";
import { createTypertRemoteInfo } from "../../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh-typert-protocol/lib/types/remote-info.js";
var _dumps_dumps_client_ui_sidechat_sidechat_fork_parameter_0$schema$value;
var _dumps_dumps_client_ui_sidechat_sidechat_fork_parameter_0$schema = () => _dumps_dumps_client_ui_sidechat_sidechat_fork_parameter_0$schema$value ??= z2.object({
  "sessionId": z2.string().readonly()
});
var _dumps_dumps_client_ui_sidechat_sidechat_fork_result$schema$value;
var _dumps_dumps_client_ui_sidechat_sidechat_fork_result$schema = () => _dumps_dumps_client_ui_sidechat_sidechat_fork_result$schema$value ??= z2.object({
  "sessionId": z2.string().readonly()
});
var _dumps_dumps_client_ui_sidechat_sidechat_fork_parameter_0_strict$schema$value;
var _dumps_dumps_client_ui_sidechat_sidechat_fork_parameter_0_strict$schema = () => _dumps_dumps_client_ui_sidechat_sidechat_fork_parameter_0_strict$schema$value ??= z2.strictObject({
  "sessionId": z2.string().readonly()
});
var TYPERT_REMOTE = createTypertRemoteInfo({
  package: "@dumps/dumps-client-ui-sidechat",
  methods: {
    "sidechat/fork": {
      service: "sidechat",
      description: "Fork a side conversation from the source's latest stored event, a running turn included, which requires a started turn. The child records the source as its `parentSession` with `origin: 'side'`, joins the source's Workspace, and never runs the input its source had queued: the inherited queue is canceled before the child's setup. A subagent or a side conversation cannot be the source.",
      invocation: { kind: "direct" },
      parameters: [
        {
          name: "request",
          description: "source Session.",
          source: "json",
          codec: {
            mode: "strict",
            typeSymbol: "@dumps/dumps-client-ui-sidechat/types#SidechatForkRequest",
            create: _dumps_dumps_client_ui_sidechat_sidechat_fork_parameter_0$schema,
            jsonSchema: { "type": "object", "properties": { "sessionId": { "type": "string" } }, "required": ["sessionId"], "additionalProperties": true }
          },
          strictCodec: {
            mode: "strict",
            typeSymbol: "@dumps/dumps-client-ui-sidechat/types#SidechatForkRequest",
            create: _dumps_dumps_client_ui_sidechat_sidechat_fork_parameter_0_strict$schema,
            jsonSchema: { "type": "object", "properties": { "sessionId": { "type": "string" } }, "required": ["sessionId"], "additionalProperties": false }
          }
        }
      ],
      result: {
        mode: "strict",
        typeSymbol: "@dumps/dumps-client-ui-sidechat/types#SidechatForkValue",
        create: _dumps_dumps_client_ui_sidechat_sidechat_fork_result$schema,
        description: "the new Session identity.",
        jsonSchema: { "type": "object", "properties": { "sessionId": { "type": "string" } }, "required": ["sessionId"], "additionalProperties": true }
      },
      sourceLocation: { "file": "packages/experimental/client-ui-sidechat/src/index.ts", "line": 52, "column": 3 }
    }
  }
}, z2);
var remote_default = TYPERT_REMOTE;

// <stdin>
var name = "natsum-original-client-ui-sidechat";
var inject = [...SidechatController.inject ?? [], "typert"];
var Config = SidechatController.Config;
function apply(ctx, config) {
  ctx.typert.remotes.register(remote_default);
  ctx.plugin(SidechatController, config);
}
export {
  Config,
  SidechatController as Original,
  apply,
  inject,
  name,
  remote_default as remoteContribution
};
