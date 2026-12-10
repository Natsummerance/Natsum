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

// cordis-const-enum:@dumps/cordis
var cordis_exports = {};
__export(cordis_exports, {
  FiberState: () => FiberState
});
__reExport(cordis_exports, natsum_cordis_runtime_star);
import * as natsum_cordis_runtime_star from "../../../runtime/deps/dsh/node_modules/@deepseek-ai/cordis/lib/index.js";
var FiberState = Object.freeze({ "PENDING": 0, "LOADING": 1, "ACTIVE": 2, "FAILED": 3, "DISPOSED": 4, "UNLOADING": 5 });

// backend/natsum-dsh/full-host-plugins/claude-code-mods/src/index.ts
import z2 from "../../../runtime/deps/dsh/node_modules/@deepseek-ai/schemastery/lib/index.cjs";
import { Remote, TypertRemoteService } from "../../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh-typert-protocol/lib/index.js";
import { extractTextContent as extractTextContent2 } from "../../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh-llm/lib/types/message.js";
import { brandString as brandString2 } from "../../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh-brand/lib/index.js";
import { validateJsonSchemaValue } from "../../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh-tools/lib/index.js";

// backend/natsum-dsh/full-host-plugins/claude-code-mods/src/chain.ts
import { deepFreeze } from "../../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh-util-values/lib/index.js";

// backend/natsum-dsh/full-host-plugins/claude-code-mods/src/values.ts
function messageOf(error) {
  return error instanceof Error ? error.message : String(error);
}
function record(input) {
  return typeof input === "object" && input !== null ? input : {};
}
function requireString(value, what) {
  if (typeof value !== "string") throw new TypeError(`${what} must be a string`);
  return value;
}
function stringify(value) {
  const encoded = JSON.stringify(value);
  return encoded;
}

// backend/natsum-dsh/full-host-plugins/claude-code-mods/src/matcher.ts
var ENGINE_EVENTS = /* @__PURE__ */ new Set([
  "tool.call",
  "tool.check",
  "tool.describe",
  "prompt.submit",
  "prompt.fill",
  "prompt.suggest",
  "prompt.edit",
  "prompt.compose",
  "prompt.section",
  "prompt.context",
  "prompt.attachment",
  "skill.prompt",
  "attribution.text",
  "command.run",
  "command.describe",
  "config.set",
  "config.describe",
  "turn.start",
  "turn.step",
  "turn.complete",
  "session.start",
  "session.end",
  "session.compact",
  "session.receive",
  "session.send",
  "session.append",
  "session.attach",
  "session.detach",
  "session.measure",
  "agent.offer",
  "agent.spawn",
  "ui.render",
  "ui.resolve",
  "ui.press",
  "ui.input",
  "ui.select",
  "ui.focus",
  "ui.scroll",
  "ui.close",
  "ui.message",
  "plugin.register",
  "engine.create",
  "telemetry.log",
  "telemetry.mark"
]);
var KNOWN_EVENTS = /* @__PURE__ */ new Set([
  ...ENGINE_EVENTS,
  // mods API calls
  "ui.log",
  "ui.toast",
  "ui.status",
  "ui.notice",
  "ui.invalidate",
  "ui.open",
  "ui.panes",
  "ui.blit",
  "ui.ask",
  "ui.copy",
  "command.register",
  "command.list",
  "tool.register",
  "tool.list",
  "agent.register",
  "agent.list",
  "model.complete",
  "model.fork",
  "model.classify",
  "prompt.read",
  "turn.abort",
  "session.messages",
  "session.cwd",
  "session.root",
  "session.model",
  "session.turns",
  "session.id",
  "session.repo",
  "session.surface",
  "session.surfaces",
  "session.usage",
  "session.version",
  "session.authorize",
  "config.list",
  "settings.read",
  "env.get",
  "env.set",
  "fs.read",
  "fs.write",
  "fs.list",
  "fs.exists",
  "fs.stat",
  "fs.ancestors",
  "store.get",
  "store.set",
  "store.delete",
  "store.keys",
  "state.get",
  "state.set",
  "clock.now",
  "clock.sleep",
  "clock.after",
  "clock.every",
  "http.fetch",
  "process.run",
  "process.spawn",
  "mcp.call",
  "mcp.connect",
  "audio.play",
  "audio.speak"
]);
function isEventPattern(pattern) {
  if (pattern === "*") return true;
  if (pattern.endsWith(".*")) {
    const namespace = pattern.slice(0, -2);
    return namespace.length > 0 && [...KNOWN_EVENTS].some((event) => event.startsWith(`${namespace}.`));
  }
  return KNOWN_EVENTS.has(pattern);
}
function eventMatches(pattern, event) {
  if (pattern === event) return true;
  if (pattern === "*") return !event.startsWith("telemetry.");
  return pattern.endsWith(".*") && event.startsWith(pattern.slice(0, -1));
}
function valueMatches(expected, actual) {
  if (expected instanceof RegExp) {
    expected.lastIndex = 0;
    return (typeof actual === "string" || typeof actual === "number") && expected.test(String(actual));
  }
  if (Array.isArray(expected)) return expected.some((candidate) => candidate === actual);
  return expected === actual;
}
function matcherMatches(matcher, input) {
  if (typeof input !== "object" || input === null) return false;
  const record2 = input;
  return Object.entries(matcher).every(([field, expected]) => valueMatches(expected, record2[field]));
}
function describeMatcher(matcher) {
  if (matcher === void 0) return "";
  const fields = Object.entries(matcher).map(([field, value]) => {
    const rendered = value instanceof RegExp ? String(value) : Array.isArray(value) ? value.join("|") : String(value);
    return `${field}=${rendered}`;
  });
  return `{${fields.join(",")}}`;
}

// backend/natsum-dsh/full-host-plugins/claude-code-mods/src/chain.ts
var HookTimeoutError = class extends Error {
  constructor(budgetMs) {
    super(`ran past its ${budgetMs} ms limit`);
    this.name = "HookTimeoutError";
  }
};
var BudgetClock = class {
  /**
   * @param ms - the running-time limit in milliseconds.
   * @param now - monotonic clock in milliseconds.
   */
  constructor(ms, now = () => performance.now()) {
    this.ms = ms;
    this.now = now;
    this.deadline.promise.catch(() => {
    });
  }
  spent = 0;
  busySince;
  pauses = 0;
  stopped = false;
  timer;
  deadline = Promise.withResolvers();
  /** Rejects with {@link HookTimeoutError} when the busy time reaches the limit. */
  get expired() {
    return this.deadline.promise;
  }
  /** Milliseconds left before the deadline fires. */
  get remainingMs() {
    const busy = this.busySince === void 0 ? 0 : this.now() - this.busySince;
    return Math.max(0, this.ms - this.spent - busy);
  }
  /** Start counting; the hook is busy from now on. */
  start() {
    if (this.stopped) return;
    this.busySince = this.now();
    this.arm();
  }
  /** Stop counting while the hook awaits `next` or a mods API call. Nested pauses are counted. */
  pause() {
    if (this.stopped) return;
    this.pauses += 1;
    if (this.busySince !== void 0) {
      this.spent += this.now() - this.busySince;
      this.busySince = void 0;
    }
    this.disarm();
  }
  /** Resume counting after the awaited call settled. */
  resume() {
    if (this.stopped || this.pauses === 0) return;
    this.pauses -= 1;
    if (this.pauses === 0) {
      this.busySince = this.now();
      this.arm();
    }
  }
  /** The hook settled: no deadline can fire from now on. */
  stop() {
    if (this.busySince !== void 0) this.spent += this.now() - this.busySince;
    this.stopped = true;
    this.busySince = void 0;
    this.disarm();
  }
  arm() {
    this.disarm();
    const remaining = this.remainingMs;
    this.timer = setTimeout(() => {
      this.stopped = true;
      this.busySince = void 0;
      this.spent = this.ms;
      this.deadline.reject(new HookTimeoutError(this.ms));
    }, remaining);
    this.timer.unref();
  }
  disarm() {
    if (this.timer !== void 0) clearTimeout(this.timer);
    this.timer = void 0;
  }
};
var RewriteRefusedError = class extends Error {
  constructor(message) {
    super(message);
    this.name = "RewriteRefusedError";
  }
};
var ENGINE_ORIGIN = Object.freeze({ plugin: "engine", tier: "core" });
var NoResultError = class extends Error {
  constructor() {
    super("returned no result");
    this.name = "NoResultError";
  }
};
function failureOf(error) {
  if (error instanceof HookTimeoutError) return { kind: "timeout", message: error.message, line: `timeout, ${error.message}` };
  if (error instanceof NoResultError || error instanceof RewriteRefusedError) return { kind: "throw", message: error.message, line: error.message };
  const message = error instanceof Error ? `${error.name}: ${error.message}` : messageOf(error);
  return { kind: "throw", message, line: `threw ${message}` };
}
function freezeInput(input) {
  return typeof input === "object" && input !== null ? deepFreeze(input) : input;
}
async function dispatch(request) {
  const { hooks } = request;
  async function runFrom(index, input) {
    for (let i = index; i < hooks.length; i += 1) {
      const hook = hooks[i];
      if (hook.matcher !== void 0 && !matcherMatches(hook.matcher, input)) continue;
      return runHook(hook, i, input);
    }
    return request.core(input);
  }
  async function runHook(hook, index, input) {
    const frozen = freezeInput(input);
    const clock = new BudgetClock(request.budgetMs);
    const state = { abandoned: false, called: false, beneath: void 0, beneathError: void 0, refused: void 0 };
    const next = Object.assign(
      (e) => {
        state.called = true;
        if (state.beneath !== void 0) return state.beneath;
        if (state.abandoned) return Promise.resolve(void 0);
        if (request.validateNext !== void 0) {
          try {
            request.validateNext(e, hook);
          } catch (error) {
            const refused = error instanceof Error ? error : new Error(messageOf(error));
            state.refused = { error: refused };
            return Promise.reject(refused);
          }
        }
        clock.pause();
        state.beneath = runFrom(index + 1, e).catch((error) => {
          state.beneathError = { error };
          throw error;
        }).finally(() => {
          clock.resume();
        });
        return state.beneath;
      },
      {
        signal: request.signal,
        origin: request.origin,
        budget: { ms: request.budgetMs, get remainingMs() {
          return clock.remainingMs;
        } },
        to() {
          return Promise.reject(new Error("next.to is only available to mods in managed prependPlugins or appendPlugins"));
        }
      }
    );
    const api = request.api(hook, clock);
    clock.start();
    try {
      const running = Promise.resolve().then(() => hook.hook(api, frozen, next));
      running.catch(() => {
      });
      const result = await Promise.race([running, clock.expired]);
      if (typeof result !== "object") throw new NoResultError();
      clock.stop();
      if (state.beneath !== void 0) {
        await state.beneath.catch((error) => {
          request.report(`${hook.mod.name}: ${request.event}: the chain beneath failed after the hook answered: ${messageOf(error)}`);
        });
      }
      return result;
    } catch (error) {
      state.abandoned = true;
      if (state.beneathError !== void 0 && error === state.beneathError.error) throw error;
      const failure = failureOf(state.refused !== void 0 && error === state.refused.error ? state.refused.error : error);
      if (!hook.reported.has(failure.kind)) {
        hook.reported.add(failure.kind);
        request.report(`${hook.mod.name}: ${request.event} hook skipped: ${failure.line}`);
      }
      if (hook.catchHandler !== void 0) {
        const answered = await runCatch(hook, index, frozen, { kind: failure.kind, message: failure.message }, state);
        if (answered !== void 0) return answered;
      }
      if (state.beneath !== void 0) return await state.beneath;
      return await runFrom(index + 1, input);
    } finally {
      clock.stop();
    }
  }
  async function runCatch(hook, index, input, failure, state) {
    const clock = new BudgetClock(request.catchBudgetMs);
    let handlerAbandoned = false;
    const next = Object.assign(
      (e) => {
        if (state.beneath !== void 0) return state.beneath;
        if (handlerAbandoned) return Promise.resolve(void 0);
        if (request.validateNext !== void 0) {
          try {
            request.validateNext(e, hook);
          } catch (error) {
            return Promise.reject(error instanceof Error ? error : new Error(messageOf(error)));
          }
        }
        clock.pause();
        state.beneath = runFrom(index + 1, e).finally(() => {
          clock.resume();
        });
        return state.beneath;
      },
      {
        signal: request.signal,
        origin: request.origin,
        budget: { ms: request.catchBudgetMs, get remainingMs() {
          return clock.remainingMs;
        } },
        to() {
          return Promise.reject(new Error("next.to is not available in a .catch handler"));
        },
        error: failure,
        called: state.called
      }
    );
    const api = request.api(hook, clock);
    clock.start();
    try {
      const handler = hook.catchHandler;
      const running = Promise.resolve().then(() => handler(api, input, next));
      running.catch(() => {
      });
      const result = await Promise.race([running, clock.expired]);
      if (typeof result === "object") return result;
    } catch (error) {
      request.report(`${hook.mod.name}: ${request.event} .catch handler skipped: ${failureOf(error).line}`);
    } finally {
      handlerAbandoned = true;
      clock.stop();
    }
    return void 0;
  }
  return runFrom(0, request.input);
}

// backend/natsum-dsh/full-host-plugins/claude-code-mods/src/elements.ts
function scalarProps(props) {
  const scalars = {};
  for (const [name2, value] of Object.entries(props)) {
    if (name2 === "children" || name2 === "onPress") continue;
    if (typeof value === "string" || typeof value === "number" || typeof value === "boolean") scalars[name2] = value;
  }
  return scalars;
}
var elementBrand = Symbol("claude-code-mods.element");
function element(type, props) {
  return Object.freeze({ type, props: Object.freeze({ ...props }), [elementBrand]: true });
}
function isUiElement(value) {
  return typeof value === "object" && value !== null && value[elementBrand] === true;
}
function uiElements() {
  return Object.freeze({
    Box: (props) => element("Box", props),
    Text: (props) => element("Text", props),
    Button: (props) => element("Button", props)
  });
}
function childrenOf(node) {
  if (node === null || node === void 0 || node === false) return [];
  if (typeof node === "string") return node.length === 0 ? [] : [node];
  if (typeof node === "number") return [String(node)];
  if (isUiElement(node)) return [node];
  if (Array.isArray(node)) return node.flatMap(childrenOf);
  throw new TypeError(`a tree node is ${typeof node}, not an element, text, or a list of them`);
}
function treeProblem(node) {
  try {
    for (const child of childrenOf(node)) {
      if (typeof child === "string") continue;
      if (child.type === "Button") {
        if (typeof child.props["label"] !== "string") return "a Button needs a string label";
        if (child.props["onPress"] !== void 0 && typeof child.props["onPress"] !== "function") return "a Button onPress must be a function";
        continue;
      }
      const nested = treeProblem(child.props["children"]);
      if (nested !== void 0) return nested;
    }
    return void 0;
  } catch (error) {
    return error instanceof Error ? error.message : String(error);
  }
}
function serializeTree(node, holdAction) {
  return childrenOf(node).map((child) => {
    if (typeof child === "string") return child;
    if (child.type === "Button") {
      const onPress = child.props["onPress"];
      return {
        type: "Button",
        props: scalarProps(child.props),
        children: [],
        ...typeof onPress === "function" ? { actionId: holdAction(onPress) } : {}
      };
    }
    return { type: child.type, props: scalarProps(child.props), children: serializeTree(child.props["children"], holdAction) };
  });
}

// backend/natsum-dsh/full-host-plugins/claude-code-mods/src/api.ts
function createModsApi(binding) {
  const { mod, clock, timers } = binding;
  async function call(op, input) {
    clock?.pause();
    try {
      return await binding.invoke(op, input);
    } finally {
      clock?.resume();
    }
  }
  function fire(op, input) {
    call(op, input).catch((error) => {
      binding.report(`${mod.name}: $.${op} failed: ${messageOf(error)}`);
    });
  }
  const served = {
    plugin: Object.freeze({ name: mod.name, root: mod.root }),
    ui: Object.freeze({
      log(text, options) {
        fire("ui.log", { text, to: options?.to ?? "transcript" });
      },
      toast(text, options) {
        fire("ui.toast", { text, ...options?.timeoutMs === void 0 ? {} : { timeoutMs: options.timeoutMs } });
      },
      status(text) {
        fire("ui.status", { text });
      },
      invalidate(event) {
        fire("ui.invalidate", { event });
      },
      open(pane) {
        return call("ui.open", pane);
      },
      close(pane) {
        return call("ui.close", { id: pane.id, origin: "plugin" });
      },
      panes() {
        return call("ui.panes", {});
      },
      ask(question, options) {
        const normalized = Array.isArray(options) ? { options } : options ?? {};
        return call("ui.ask", { question, ...normalized });
      },
      resolve: () => uiElements()
    }),
    command: Object.freeze({
      register(command) {
        return call("command.register", command);
      },
      run(input) {
        return call("command.run", { command: input.command, args: input.args ?? "" });
      },
      list() {
        return call("command.list", {});
      }
    }),
    tool: Object.freeze({
      register(tool) {
        return call("tool.register", tool);
      },
      call(input) {
        return call("tool.call", input);
      },
      list() {
        return call("tool.list", {});
      }
    }),
    prompt: Object.freeze({
      submit(input) {
        return call("prompt.submit", { text: input.text, asUser: input.asUser === true });
      }
    }),
    session: Object.freeze({
      id: () => call("session.id", {}),
      cwd: () => call("session.cwd", {}),
      root: () => call("session.root", {}),
      model: () => call("session.model", {}),
      turns: () => call("session.turns", {}),
      messages: () => call("session.messages", {}),
      usage: () => call("session.usage", {}),
      version: () => call("session.version", {})
    }),
    state: Object.freeze({
      get(ref) {
        return call("state.get", { plugin: ref.plugin, key: ref.key });
      },
      set(ref, value) {
        return call("state.set", { plugin: ref.plugin, key: ref.key, value });
      }
    }),
    store: Object.freeze({
      get: (key) => call("store.get", { key }),
      set: (key, value) => call("store.set", { key, value }),
      delete: (key) => call("store.delete", { key }),
      keys: () => call("store.keys", {})
    }),
    clock: Object.freeze({
      now: () => call("clock.now", {}),
      // Counted as the hook's own time, so the clock is not paused.
      sleep: (ms) => binding.invoke("clock.sleep", { ms }),
      after: (ms, fn) => timers.after(ms, fn),
      every: (ms, fn) => timers.every(ms, fn)
    }),
    fs: Object.freeze({
      read: (path) => call("fs.read", { path, as: "text" }),
      write: (path, text) => call("fs.write", { path, text }),
      list: (path) => call("fs.list", { path: path ?? "." }),
      exists: (path) => call("fs.exists", { path }),
      stat: (path) => call("fs.stat", { path, resolve: true })
    }),
    process: Object.freeze({
      run(argv, init) {
        return call("process.run", { argv, ...init === void 0 ? {} : { init } });
      }
    }),
    http: Object.freeze({
      fetch(url, init) {
        return call("http.fetch", { url, ...init === void 0 ? {} : { init } });
      }
    }),
    env: Object.freeze({
      get: (name2) => call("env.get", { name: name2 }),
      set: (name2, value) => call("env.set", { name: name2, ...value === void 0 ? {} : { value } })
    })
  };
  return withUnservedMembers(served, mod.name);
}
var METHOD_NAMESPACES = /* @__PURE__ */ new Set([
  "ui",
  "command",
  "tool",
  "prompt",
  "session",
  "state",
  "store",
  "clock",
  "fs",
  "process",
  "http",
  "env",
  "model",
  "agent",
  "config",
  "settings",
  "mcp",
  "audio",
  "telemetry",
  "turn"
]);
function withUnservedMembers(served, modName) {
  const namespaces = /* @__PURE__ */ new Map();
  const namespaceOf = (name2, base) => {
    let wrapped = namespaces.get(name2);
    if (wrapped === void 0) {
      wrapped = new Proxy(base, {
        get(target, member, receiver) {
          const own = Reflect.get(target, member, receiver);
          if (own !== void 0 || typeof member !== "string" || member === "then") return own;
          return () => Promise.reject(new Error(`${modName}: no implementation for ${name2}.${member}`));
        }
      });
      namespaces.set(name2, wrapped);
    }
    return wrapped;
  };
  return new Proxy(served, {
    get(target, namespace, receiver) {
      const own = Reflect.get(target, namespace, receiver);
      if (typeof namespace !== "string" || !METHOD_NAMESPACES.has(namespace)) return own;
      return namespaceOf(namespace, typeof own === "object" && own !== null ? own : Object.freeze({}));
    },
    // `$` is read-only, as the frozen object was.
    set: () => false,
    defineProperty: () => false,
    deleteProperty: () => false
  });
}

// backend/natsum-dsh/full-host-plugins/claude-code-mods/src/module.ts
var PLUGIN_NAME = /^[A-Za-z0-9_-]{1,64}$/u;
var HookRegistry = class {
  hooks = [];
  mods = [];
  /**
   * The loaded mods.
   * @returns the mods in load order.
   */
  list() {
    return this.mods;
  }
  /**
   * Add one mod and its registrations; a mod of the same name must be removed first.
   * @param mod - the mod the hooks belong to.
   * @param hooks - its registrations in `on` order.
   */
  add(mod, hooks) {
    if (this.mods.some((loaded) => loaded.name === mod.name)) {
      throw new Error(`hooks module ${mod.name} not loaded: another plugin of that name loads first`);
    }
    this.mods.push(mod);
    this.hooks.push(...hooks);
  }
  /**
   * Drop one mod and its hooks.
   * @param name - the plugin name.
   */
  remove(name2) {
    const index = this.mods.findIndex((mod2) => mod2.name === name2);
    if (index === -1) return;
    const [mod] = this.mods.splice(index, 1);
    for (let i = this.hooks.length - 1; i >= 0; i -= 1) {
      if (this.hooks[i]?.mod === mod) this.hooks.splice(i, 1);
    }
  }
  /**
   * Hooks whose pattern selects `event`, outermost first. A mods API call a mod
   * raised is seen only by the mods loaded before it.
   * @param event - the event name.
   * @param raisedBy - the mod whose `$` call became the event, or undefined for the engine.
   * @returns the ordered hooks; matchers are evaluated at run time.
   */
  select(event, raisedBy) {
    return this.hooks.filter((hook) => (raisedBy === void 0 || hook.mod.order < raisedBy.order) && eventMatches(hook.event, event)).sort((left, right) => left.mod.order - right.mod.order);
  }
  /**
   * The engine events one mod hooks by exact name that the host never raises.
   * @param mod - the loaded mod.
   * @param served - the engine events the host raises.
   * @returns the unserved event names in registration order, each once.
   */
  unserved(mod, served) {
    const names = [];
    for (const hook of this.hooks) {
      if (hook.mod !== mod || !ENGINE_EVENTS.has(hook.event) || served.has(hook.event) || names.includes(hook.event)) continue;
      names.push(hook.event);
    }
    return names;
  }
  /**
   * Event names with matchers, as `claude plugin validate` prints the `hooks:` line.
   * @param mod - the loaded mod.
   * @returns its events with matchers, comma-separated.
   */
  describe(mod) {
    return this.hooks.filter((hook) => hook.mod === mod).map((hook) => `${hook.event}${describeMatcher(hook.matcher)}`).join(", ");
  }
};
function isMatcher(value) {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
function createOn(mod) {
  const hooks = [];
  const unmatched = /* @__PURE__ */ new Set();
  const on = ((event, matcherOrHook, maybeHook) => {
    if (typeof event !== "string") throw new TypeError(`${mod.name}: the event name passed to on() is not a string literal`);
    if (!isEventPattern(event)) throw new Error(`${mod.name}: "${event}" is not an event`);
    const hook = maybeHook ?? matcherOrHook;
    const matcher = maybeHook === void 0 ? void 0 : matcherOrHook;
    if (typeof hook !== "function") throw new TypeError(`${mod.name}: on("${event}") needs a hook function`);
    if (matcher !== void 0 && !isMatcher(matcher)) throw new TypeError(`${mod.name}: on("${event}") matcher must be an object`);
    if (matcher === void 0) {
      if (unmatched.has(event)) throw new Error(`${mod.name}: on("${event}") is registered twice without a matcher`);
      unmatched.add(event);
    }
    const registered = {
      mod,
      event,
      matcher,
      hook,
      catchHandler: void 0,
      reported: /* @__PURE__ */ new Set()
    };
    hooks.push(registered);
    return {
      catch(handler) {
        if (typeof handler !== "function") throw new TypeError(`${mod.name}: on("${event}").catch needs a handler function`);
        registered.catchHandler = handler;
      }
    };
  });
  return { on, hooks };
}
async function registerMod(definition, order) {
  if (!PLUGIN_NAME.test(definition.name)) {
    throw new Error(`mod "${definition.name}" not loaded: a plugin name uses letters, digits, _ and - only`);
  }
  const mod = Object.freeze({
    name: definition.name,
    version: definition.version,
    root: definition.root ?? process.cwd(),
    options: Object.freeze({ ...definition.options }),
    order
  });
  const { on, hooks } = createOn(mod);
  try {
    await definition.register(on, mod.options);
  } catch (error) {
    throw new Error(`${definition.name}: hooks module did not load: register threw ${messageOf(error)}`, { cause: error });
  }
  return { mod, hooks };
}

// backend/natsum-dsh/full-host-plugins/claude-code-mods/src/engine.ts
var OpDenied = class extends Error {
  constructor(reason) {
    super(reason);
    this.reason = reason;
    this.name = "OpDenied";
  }
};
var NEVER_ABORTS = new AbortController().signal;
function sleepUnless(ms, signal) {
  return new Promise((resolve, reject) => {
    if (signal.aborted) {
      reject(abortReasonOf(signal));
      return;
    }
    const timer = setTimeout(() => {
      signal.removeEventListener("abort", onAbort);
      resolve();
    }, ms);
    function onAbort() {
      clearTimeout(timer);
      reject(abortReasonOf(signal));
    }
    signal.addEventListener("abort", onAbort, { once: true });
  });
}
function abortReasonOf(signal) {
  const reason = signal.reason;
  return reason instanceof Error ? reason : new Error(`$.clock.sleep cancelled: ${messageOf(reason)}`);
}
function stateSlot(plugin, key) {
  if (typeof plugin !== "string" || typeof key !== "string") throw new TypeError("$.state needs { plugin, key } strings");
  return `${plugin}\0${key}`;
}
var TimerSet = class {
  constructor(report, owner) {
    this.report = report;
    this.owner = owner;
  }
  active = /* @__PURE__ */ new Set();
  running = /* @__PURE__ */ new Set();
  closed = false;
  after(ms, fn) {
    if (this.closed) return { cancel() {
    } };
    const handle = setTimeout(() => {
      this.active.delete(handle);
      this.run(fn);
    }, ms);
    handle.unref();
    this.active.add(handle);
    return { cancel: () => {
      clearTimeout(handle);
      this.active.delete(handle);
    } };
  }
  every(ms, fn) {
    if (this.closed) return { cancel() {
    } };
    const handle = setInterval(() => {
      this.run(fn);
    }, ms);
    handle.unref();
    this.active.add(handle);
    return { cancel: () => {
      clearInterval(handle);
      this.active.delete(handle);
    } };
  }
  /**
   * Cancel every scheduled timer, refuse new ones, and settle once the
   * callbacks already running have finished.
   */
  async close() {
    this.closed = true;
    for (const handle of this.active) clearTimeout(handle);
    this.active.clear();
    await Promise.all(this.running);
  }
  run(fn) {
    const settled = Promise.resolve().then(fn).then(() => void 0, (error) => {
      this.report(`${this.owner}: timer callback failed: ${messageOf(error)}`);
    });
    this.running.add(settled);
    void settled.finally(() => {
      this.running.delete(settled);
    });
  }
};
var ModsEngine = class {
  constructor(options) {
    this.options = options;
  }
  /** The loaded mods and their registrations. */
  registry = new HookRegistry();
  state = /* @__PURE__ */ new Map();
  /** Timer sets by `<session key>\u0000<plugin>`: a mod's timers belong to the session whose event started them. */
  timers = /* @__PURE__ */ new Map();
  nextOrder = 0;
  /**
   * Run one mod's `register` and add its hooks beneath every mod added before it.
   * @param definition - the mod as its plugin defined it.
   * @returns the loaded mod.
   * @throws Error when the name is taken or invalid, or when `register` throws.
   */
  async add(definition) {
    if (this.registry.list().some((loaded) => loaded.name === definition.name)) {
      throw new Error(`mod "${definition.name}" not loaded: another mod of that name is already loaded`);
    }
    const order = this.nextOrder;
    this.nextOrder += 1;
    const { mod, hooks } = await registerMod(definition, order);
    this.registry.add(mod, hooks);
    return mod;
  }
  /**
   * Raise one engine event through its hooks, outermost first.
   * @param event - the event name.
   * @param input - the event input; frozen before a hook sees it.
   * @param core - the engine behavior beneath every hook.
   * @param options - the binding events of this agent share, and its cancellation.
   * @returns the result as the outermost hook returned it.
   */
  raise(event, input, core, options) {
    return this.raiseWith(event, this.registry.select(event), void 0, input, core, options);
  }
  /**
   * Raise one event through hooks the caller already selected, attributed to
   * the mod that caused it: the engine, or a mod whose `$` call the host turned
   * back into this event.
   * @param event - the event name.
   * @param hooks - the selected hooks, outermost first.
   * @param raisedBy - the mod the event is attributed to, or undefined for the engine.
   * @param input - the event input; frozen before a hook sees it.
   * @param core - the engine behavior beneath every hook.
   * @param options - the binding events of this agent share, and its cancellation.
   * @returns the result as the outermost hook returned it.
   */
  raiseWith(event, hooks, raisedBy, input, core, options) {
    const signal = options.signal ?? NEVER_ABORTS;
    return dispatch({
      event,
      input,
      core,
      origin: raisedBy === void 0 ? ENGINE_ORIGIN : { plugin: raisedBy.name, tier: "user" },
      hooks,
      api: (hook, clock) => this.api(hook.mod, clock, options.binding, signal),
      budgetMs: this.options.budgetMs,
      catchBudgetMs: this.options.catchBudgetMs,
      signal,
      report: this.options.report,
      ...options.validateNext === void 0 ? {} : { validateNext: options.validateNext }
    });
  }
  /**
   * Raise one mods API call as its event through the mods loaded before the
   * caller, then answer it with the engine behavior.
   * @param mod - the calling mod.
   * @param op - the event name, `<namespace>.<method>`.
   * @param input - the call's input.
   * @param binding - the binding of the event the caller is handling.
   * @param signal - cancellation of that event.
   * @returns the value the chain answered with.
   * @throws Error with the reason when a hook or the engine answered `{ deny }`.
   */
  async invoke(mod, op, input, binding, signal) {
    const result = await dispatch({
      event: op,
      input,
      // `tool.call` reaches the earlier mods once the host raises it from the tool pipeline, not here as well.
      hooks: op === "tool.call" ? [] : this.registry.select(op, mod),
      core: async (e) => {
        try {
          return { value: await this.opCore(op, e, { mod, binding, signal, engine: this }) };
        } catch (error) {
          if (error instanceof OpDenied) return { deny: error.reason };
          throw error;
        }
      },
      origin: { plugin: mod.name, tier: "user" },
      api: (hook, clock) => this.api(hook.mod, clock, binding, signal),
      budgetMs: this.options.budgetMs,
      catchBudgetMs: this.options.catchBudgetMs,
      signal,
      report: this.options.report
    });
    const answer = result;
    if (answer === null || !("value" in answer) && !("deny" in answer)) {
      throw new Error(`${op}: a hook returned neither { value } nor { deny }`);
    }
    if (typeof answer.deny === "string") throw new Error(`${op} refused: ${answer.deny}`);
    return answer.value;
  }
  /**
   * Build the `$` for one mod inside one event.
   * @param mod - the mod the instance belongs to.
   * @param clock - the running hook's clock, or undefined outside a hook.
   * @param binding - the event's binding.
   * @param signal - the event's cancellation.
   * @returns the mods API.
   */
  api(mod, clock, binding, signal) {
    return createModsApi({
      mod,
      clock,
      invoke: (op, input) => this.invoke(mod, op, input, binding, signal),
      timers: this.timersOf(mod, this.options.stateKey(binding)),
      report: this.options.report
    });
  }
  /**
   * Forget one session's `$.state` values and close the timers its events started.
   * @param key - the session key the values and timers were kept under.
   * @returns settles once the session's timer callbacks have finished.
   */
  async forgetSession(key) {
    this.state.delete(key);
    const closing = [];
    for (const [timerKey, timers] of this.timers) {
      if (timerKey.startsWith(`${key}\0`)) {
        this.timers.delete(timerKey);
        closing.push(timers.close());
      }
    }
    await Promise.all(closing);
  }
  /**
   * The `claude plugin validate` style `hooks:` line for one mod.
   * @param mod - the loaded mod.
   * @returns its events with matchers, comma-separated.
   */
  describe(mod) {
    return this.registry.describe(mod);
  }
  /**
   * Drop one mod: its hooks stop receiving events, its timers are cancelled,
   * and its running timer callbacks are awaited.
   * @param name - the plugin name.
   * @returns settles once the mod's timer callbacks have finished.
   */
  async unload(name2) {
    this.registry.remove(name2);
    const closing = [];
    for (const [timerKey, timers] of this.timers) {
      if (timerKey.endsWith(`\0${name2}`)) {
        this.timers.delete(timerKey);
        closing.push(timers.close());
      }
    }
    await Promise.all(closing);
  }
  /**
   * Drop every registration and close every mod's timers.
   * @returns settles once every timer callback has finished.
   */
  async dispose() {
    await Promise.all([...this.registry.list()].map((mod) => this.unload(mod.name)));
    this.state.clear();
  }
  timersOf(mod, sessionKey) {
    const timerKey = `${sessionKey}\0${mod.name}`;
    let timers = this.timers.get(timerKey);
    if (timers === void 0) {
      timers = new TimerSet(this.options.report, mod.name);
      this.timers.set(timerKey, timers);
    }
    return timers;
  }
  opCore(op, input, context) {
    const served = this.options.ops(op);
    if (served !== void 0) return served(input, context);
    const fields = record(input);
    switch (op) {
      case "state.get": {
        const slot = stateSlot(fields.plugin, fields.key);
        const key = this.options.stateKey(context.binding);
        this.options.onStateRead?.(key, slot);
        return { value: this.state.get(key)?.get(slot) };
      }
      case "state.set": {
        const slot = stateSlot(fields.plugin, fields.key);
        const key = this.options.stateKey(context.binding);
        let values = this.state.get(key);
        if (values === void 0) {
          values = /* @__PURE__ */ new Map();
          this.state.set(key, values);
        }
        values.set(slot, fields.value);
        this.options.onStateWritten?.(key, slot);
        return void 0;
      }
      case "clock.now":
        return Date.now();
      case "clock.sleep": {
        const ms = fields.ms;
        if (typeof ms !== "number" || !Number.isFinite(ms) || ms < 0) throw new TypeError("$.clock.sleep needs a non-negative number of milliseconds");
        return sleepUnless(ms, context.signal);
      }
      default:
        throw new Error(`no implementation for ${op}`);
    }
  }
};

// backend/natsum-dsh/full-host-plugins/claude-code-mods/src/host-ops.ts
import { brandString } from "../../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh-brand/lib/index.js";
import { HarnessError } from "../../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh-error/lib/index.js";
import { createUserMessage } from "../../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh-llm/lib/index.js";
import { extractTextContent } from "../../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh-llm/lib/types/message.js";
import { scopeOf } from "../../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh-scope/lib/index.js";
import { defineDomain, domainTable } from "../../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh-storage-domain/lib/index.js";
import { assertObjectJsonSchema } from "../../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh-tools/lib/index.js";
import { randomUUID } from "../../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh-util-crypto/lib/index.js";
import { z as zod } from "../../../runtime/deps/dsh/node_modules/zod/index.js";
var MODS_API_VERSION = Object.freeze({ version: "claude-code-mods/0.1", engine: "dumps" });
var FS_MAX_BYTES = 4 * 1024 * 1024;
var STORE_MAX_BYTES = 4 * 1024 * 1024;
var PROCESS_OUTPUT_MAX_BYTES = 1024 * 1024;
var HTTP_MAX_BYTES = 4 * 1024 * 1024;
function modToolName(plugin, tool) {
  return `mcp__${plugin}__${tool}`;
}
var REGISTERED_NAME = /^[A-Za-z0-9_-]{1,64}$/u;
var storeDomainSpec = defineDomain({
  name: "claude_code_mods",
  version: 1,
  tables: { store: domainTable(zod.record(zod.string(), zod.json())) }
});
var ModUnansweredError = class extends HarnessError {
  constructor(message) {
    super(message, "MOD_UNANSWERED");
    this.name = "ModUnansweredError";
  }
};
function requireAgent(context, op) {
  const agent = context.binding.agent;
  if (agent === void 0) throw new Error(`$.${op} needs a session, and this event has none`);
  return agent;
}
function toolCallResultOf(result) {
  return result.isError ? { result: extractTextContent(result.content), isError: true } : { result: extractTextContent(result.content) };
}
function argumentsOf(raw) {
  try {
    return record(JSON.parse(raw));
  } catch {
    return {};
  }
}
function sessionMessages(messages, aliases) {
  const out = [];
  for (const message of messages) {
    if (message.role !== "user" && message.role !== "assistant") continue;
    const toolUses = message.content.filter((block) => block.type === "tool-call").map((block) => ({ tool_use_id: block.id, tool: aliases.toMod(block.name), input: argumentsOf(block.arguments) }));
    out.push({ role: message.role, text: extractTextContent(message.content), toolUses });
  }
  return out;
}
function kindOf(type) {
  return type === "file" ? "file" : type === "directory" ? "dir" : "other";
}
function readOutput(reader) {
  return reader === void 0 ? "" : reader.readFrom(0).text;
}
function sizeOf(info) {
  return info?.size ?? 0;
}
function createHostOps(options) {
  const { ctx, aliases } = options;
  let storeDomain;
  function store() {
    if (storeDomain !== void 0) return storeDomain;
    const domains = ctx.get("storageDomain");
    if (domains === void 0) throw new Error("$.store needs a storage domain service (dumps-storage-domain), which this deployment did not compose");
    const opened = domains.open(storeDomainSpec);
    storeDomain = opened;
    ctx.effect(() => () => opened.then((domain) => domain.close()), "claude-code-mods: close store domain");
    return opened;
  }
  async function target(path, agent, signal) {
    const cwd = await currentDirectory(agent, signal);
    return fs().resolve(path, { ...cwd === void 0 ? {} : { cwd }, signal });
  }
  function directories() {
    const service = ctx.get("workingDirectory");
    if (service === void 0) throw new Error("$.session.cwd and session-owned operations need dumps-working-directory, which this deployment did not compose");
    return service;
  }
  function currentDirectory(agent, signal) {
    return agent === void 0 ? Promise.resolve(void 0) : directories().ensure(agent, signal);
  }
  function fs() {
    const service = ctx.get("fs");
    if (service === void 0) throw new Error("$.fs needs a filesystem service (dumps-fs), which this deployment did not compose");
    return service;
  }
  function track(dispose, agent) {
    const key = agent?.session.id ?? "";
    let owned = options.registrations.get(key);
    if (owned === void 0) {
      owned = /* @__PURE__ */ new Set();
      options.registrations.set(key, owned);
    }
    owned.add(dispose);
  }
  const storeWrites = /* @__PURE__ */ new Map();
  function serializeStore(plugin, write) {
    const previous = storeWrites.get(plugin) ?? Promise.resolve();
    const next = previous.then(write, write);
    storeWrites.set(plugin, next.catch(() => void 0));
    return next;
  }
  function redraw(agent) {
    if (agent !== void 0) options.redraw?.(agent.session.id);
  }
  return {
    // ---- ui: no mod drawing surface exists; log-style calls reach the host log ----
    "ui.log": (input, { mod }) => {
      const { text, to } = record(input);
      const line = `${mod.name}: ${requireString(text, "$.ui.log text")}`;
      if (to === "debug") ctx.logger.debug(line);
      else ctx.logger.info(line);
    },
    "ui.toast": (input, { mod }) => {
      ctx.logger.info(`${mod.name} (toast): ${requireString(record(input).text, "$.ui.toast text")}`);
    },
    "ui.status": (input, { mod }) => {
      const { text } = record(input);
      ctx.logger.info(`${mod.name} (status): ${text === void 0 ? "(cleared)" : requireString(text, "$.ui.status text")}`);
    },
    "ui.invalidate": (_input, { binding }) => {
      redraw(binding.agent);
    },
    // No pane is placed: a mod that degrades to the band (`isPlaced: false`) is drawn there after this call.
    "ui.open": (input, { binding }) => {
      redraw(binding.agent);
      return { id: requireString(record(input).id, "$.ui.open id"), isPlaced: false, reason: "this host places no panes; draw in AbovePrompt" };
    },
    "ui.close": (_input, { binding }) => {
      redraw(binding.agent);
    },
    "ui.panes": () => [],
    "ui.ask": async (input, context) => {
      const agent = requireAgent(context, "ui.ask");
      const questions = ctx.get("userQuestions");
      if (questions === void 0) throw new Error("$.ui.ask needs a user-questions service (dumps-user-questions), which this deployment did not compose");
      const { question, options: labels, header, multiSelect } = record(input);
      const choices = Array.isArray(labels) ? labels.map((label) => ({ label: requireString(label, "$.ui.ask option") })) : void 0;
      const answer = await questions.ask({
        questions: [{
          id: "answer",
          question: requireString(question, "$.ui.ask question"),
          ...typeof header === "string" ? { header } : {},
          ...choices === void 0 ? {} : { options: choices },
          ...multiSelect === true ? { multiSelect: true } : {}
        }],
        agent,
        signal: context.signal
      });
      const item = answer.answers[0];
      if (item === void 0) throw new Error("$.ui.ask: the user dismissed the question");
      return item.custom ?? item.selected.join(", ");
    },
    // ---- commands ----
    "command.register": (input, { mod, binding, engine }) => {
      const spec = record(input);
      const name2 = requireString(spec.name, "$.command.register name");
      if (!REGISTERED_NAME.test(name2)) throw new Error(`"/${name2}" refused: command names are letters, digits, "_" and "-", up to 64 characters`);
      const description = requireString(spec.description, "$.command.register description");
      const registry = (binding.agent?.ctx ?? ctx).get("commands");
      if (registry === void 0) throw new Error("$.command.register needs a command registry (dumps-commands), which this deployment did not compose");
      const lowered = name2.toLowerCase();
      const definition = {
        name: lowered,
        description,
        ...typeof spec.argumentHint === "string" ? { input: { hint: spec.argumentHint } } : {},
        handler: async (invocation) => {
          const run = await engine.raise(
            "command.run",
            { command: lowered, args: invocation.rawInput.trim(), origin: { kind: "composer" } },
            () => ({ text: `${mod.name} registered /${lowered} but no command.run hook answered it; add on('command.run', { command: '${lowered}' }, hook)` }),
            { binding: { agent: invocation.agent }, signal: invocation.signal }
          );
          return { kind: "success", ...run.text === void 0 ? {} : { text: `${mod.name}: ${run.text}` } };
        }
      };
      const dispose = registry.register(definition);
      options.modCommands.add(lowered);
      track(dispose, binding.agent);
    },
    "command.run": async (input, context) => {
      const agent = requireAgent(context, "command.run");
      const registry = ctx.get("commands");
      if (registry === void 0) throw new Error("$.command.run needs a command registry (dumps-commands), which this deployment did not compose");
      const { command, args } = record(input);
      const name2 = requireString(command, "$.command.run command");
      const line = typeof args === "string" && args.length > 0 ? `/${name2} ${args}` : `/${name2}`;
      const execution = await registry.execute(agent, line, [], context.signal);
      if (execution === void 0) throw new Error(`/${name2} is not a command`);
      const { result } = execution;
      if (result.kind === "error") throw new Error(result.text);
      return { ...result.text === void 0 ? {} : { text: result.text } };
    },
    "command.list": (_input, context) => {
      const agent = requireAgent(context, "command.list");
      const registry = ctx.get("commands");
      if (registry === void 0) return [];
      return registry.list(agent).map((descriptor) => ({
        name: descriptor.name,
        description: descriptor.description,
        source: options.modCommands.has(descriptor.name) ? "plugin" : "builtin"
      }));
    },
    // ---- tools ----
    "tool.register": (input, { mod, binding }) => {
      const spec = record(input);
      const name2 = requireString(spec.name, "$.tool.register name");
      if (!REGISTERED_NAME.test(name2)) throw new Error(`tool "${name2}" refused: tool names are letters, digits, "_" and "-", up to 64 characters`);
      const description = requireString(spec.description, "$.tool.register description");
      const inputSchema = spec.inputSchema === void 0 ? { type: "object", properties: {} } : record(spec.inputSchema);
      assertObjectJsonSchema(inputSchema);
      const registry = (binding.agent?.ctx ?? ctx).get("tools");
      if (registry === void 0) throw new Error("$.tool.register needs a tool registry (dumps-tools), which this deployment did not compose");
      const fullName = modToolName(mod.name, name2);
      const definition = {
        name: fullName,
        description,
        parameters: inputSchema,
        output: {
          // The answering hook's result text; the schema admits only a string.
          schema: { type: "string" },
          render: (_args, value) => [{ type: "text", text: value }]
        },
        execute() {
          return Promise.reject(new ModUnansweredError(`${mod.name} registered ${fullName} but no tool.call hook answered it; add on('tool.call', { tool: '${fullName}' }, hook)`));
        }
      };
      track(registry.register(definition), binding.agent);
      options.modTools.add(fullName);
    },
    "tool.call": async (input, context) => {
      const agent = context.binding.agent;
      const registry = ctx.get("tools");
      if (registry === void 0) throw new Error("$.tool.call needs a tool registry (dumps-tools), which this deployment did not compose");
      const { tool, tool_use_id: _ignored, agentId: _agent, ...args } = record(input);
      const callId = brandString(`mod-${randomUUID()}`);
      options.callOrigins.set(callId, context.mod);
      try {
        const batch = await registry.execute({
          calls: [{
            type: "tool-call",
            id: callId,
            name: aliases.toHarness(requireString(tool, "$.tool.call tool")),
            arguments: JSON.stringify(args)
          }],
          ...agent === void 0 ? {} : { agent },
          signal: context.signal
        });
        if (agent !== void 0) for (const context2 of batch.additionalContexts) agent.inject(context2);
        return toolCallResultOf(batch.results[0].result);
      } finally {
        options.callOrigins.delete(callId);
      }
    },
    "tool.list": (_input, context) => {
      const registry = ctx.get("tools");
      if (registry === void 0) return [];
      const agent = context.binding.agent;
      return registry.getAll(agent === void 0 ? void 0 : scopeOf(agent.ctx)).map((tool) => ({ name: aliases.toMod(tool.name), description: tool.description }));
    },
    // ---- prompt ----
    "prompt.submit": (input, context) => {
      const agent = requireAgent(context, "prompt.submit");
      const { text, asUser } = record(input);
      const body = requireString(text, "$.prompt.submit text");
      const framed = asUser === true ? body : `Message from the "${context.mod.name}" mod:
${body}`;
      const message = createUserMessage({ content: [{ type: "text", text: framed }], source: { kind: "user" } });
      options.submitted?.(message.id, context.mod.name);
      agent.followup(message);
      return { text: framed };
    },
    // ---- session facts ----
    "session.id": (_input, context) => requireAgent(context, "session.id").session.id,
    "session.cwd": (_input, context) => {
      const agent = requireAgent(context, "session.cwd");
      return directories().get(agent.session);
    },
    "session.root": (_input, context) => requireAgent(context, "session.root").session.header.cwd ?? process.cwd(),
    "session.model": (_input, context) => {
      const agent = requireAgent(context, "session.model");
      return agent.session.requestHeader()?.config.model ?? agent.options.model ?? "";
    },
    "session.turns": (_input, context) => {
      const agent = requireAgent(context, "session.turns");
      return ctx.agents.turnBoundaryOf(agent.session).lastTurn;
    },
    "session.messages": (_input, context) => sessionMessages(requireAgent(context, "session.messages").session.deriveMessages(), aliases),
    "session.usage": (_input, context) => {
      const agent = requireAgent(context, "session.usage");
      const pressure = ctx.get("tokenMeter")?.contextPressure(agent.session);
      const tokens = pressure?.pressureTokens;
      const window = pressure?.contextWindow ?? 0;
      return {
        startedAt: agent.session.header.createdAt,
        context: {
          ...tokens === void 0 ? {} : { tokens },
          window,
          ...tokens === void 0 || window === 0 ? {} : { percent: Math.round(tokens / window * 100) }
        },
        rateLimits: []
      };
    },
    "session.version": () => MODS_API_VERSION,
    // ---- store: one durable JSON object per plugin ----
    "store.get": async (input, { mod }) => (await store()).table("store").get(mod.name)?.[requireString(record(input).key, "$.store.get key")],
    "store.set": async (input, { mod }) => {
      const { key, value } = record(input);
      const name2 = requireString(key, "$.store.set key");
      await serializeStore(mod.name, async () => {
        const table = (await store()).table("store");
        const next = { ...table.get(mod.name), [name2]: value };
        const encoded = stringify(next);
        if (encoded === void 0 || Buffer.byteLength(encoded, "utf8") > STORE_MAX_BYTES) {
          throw new Error(`$.store.set: ${mod.name}'s store would exceed ${STORE_MAX_BYTES} bytes of JSON`);
        }
        await table.put(mod.name, JSON.parse(encoded));
      });
    },
    "store.delete": async (input, { mod }) => {
      const name2 = requireString(record(input).key, "$.store.delete key");
      await serializeStore(mod.name, async () => {
        const table = (await store()).table("store");
        const current = table.get(mod.name);
        if (current === void 0 || !(name2 in current)) return;
        const { [name2]: _removed, ...rest } = current;
        await table.put(mod.name, rest);
      });
    },
    "store.keys": async (_input, { mod }) => Object.keys((await store()).table("store").get(mod.name) ?? {}),
    // ---- files: through the filesystem seam, relative to the session workspace ----
    "fs.read": async (input, context) => {
      const path = requireString(record(input).path, "$.fs.read path");
      const resolved = await target(path, context.binding.agent, context.signal);
      const info = await fs().stat(resolved, context.signal);
      if (info?.size !== void 0 && info.size > FS_MAX_BYTES) throw new Error(`$.fs.read: ${path} is larger than ${FS_MAX_BYTES} bytes`);
      return fs().readText(resolved, context.signal);
    },
    "fs.write": async (input, context) => {
      const { path, text } = record(input);
      const body = requireString(text, "$.fs.write text");
      if (Buffer.byteLength(body, "utf8") > FS_MAX_BYTES) throw new Error(`$.fs.write: content is larger than ${FS_MAX_BYTES} bytes`);
      const resolved = await target(requireString(path, "$.fs.write path"), context.binding.agent, context.signal);
      await fs().writeText(resolved, body, void 0, context.signal);
    },
    "fs.list": async (input, context) => {
      const resolved = await target(requireString(record(input).path, "$.fs.list path"), context.binding.agent, context.signal);
      const entries = await fs().listDir(resolved, context.signal);
      return entries.map((entry) => ({ name: entry.name, kind: kindOf(entry.type), size: sizeOf(entry), isLink: false }));
    },
    "fs.exists": async (input, context) => {
      const resolved = await target(requireString(record(input).path, "$.fs.exists path"), context.binding.agent, context.signal);
      return await fs().stat(resolved, context.signal) !== void 0;
    },
    "fs.stat": async (input, context) => {
      const path = requireString(record(input).path, "$.fs.stat path");
      const cwd = await currentDirectory(context.binding.agent, context.signal);
      const info = await fs().lstat(path, cwd === void 0 ? {} : { cwd }, context.signal);
      if (info === void 0) throw new Error(`$.fs.stat: ${path} does not exist`);
      if (info.type !== "symlink") return { kind: kindOf(info.type), size: sizeOf(info), mtimeMs: 0, isLink: false };
      const resolved = await fs().resolve(path, { ...cwd === void 0 ? {} : { cwd }, signal: context.signal });
      const followed = await fs().stat(resolved, context.signal);
      return { kind: kindOf(followed?.type ?? "other"), size: sizeOf(followed), mtimeMs: 0, isLink: true };
    },
    // ---- processes: argv, no shell, collected output ----
    "process.run": async (input, context) => {
      const subprocess = ctx.get("subprocess");
      if (subprocess === void 0) throw new Error("$.process.run needs a subprocess service (dumps-subprocess), which this deployment did not compose");
      const { argv, init } = record(input);
      if (!Array.isArray(argv) || argv.length === 0 || !argv.every((item) => typeof item === "string")) {
        throw new TypeError("$.process.run needs a non-empty argv list of strings");
      }
      const settings = record(init);
      const timeoutMs = typeof settings.timeoutMs === "number" ? settings.timeoutMs : options.processTimeoutMs;
      const cwd = typeof settings.cwd === "string" ? settings.cwd : await currentDirectory(context.binding.agent, context.signal) ?? process.cwd();
      const env = typeof settings.env === "object" && settings.env !== null ? settings.env : void 0;
      const deadline = AbortSignal.any([context.signal, AbortSignal.timeout(timeoutMs)]);
      const handle = subprocess.spawn({
        argv,
        cwd,
        stdio: { stdin: "ignore", stdout: { maxBytes: PROCESS_OUTPUT_MAX_BYTES }, stderr: { maxBytes: PROCESS_OUTPUT_MAX_BYTES } },
        graceMs: 1e3,
        signal: deadline,
        ...env === void 0 ? {} : { env }
      });
      const outcome = await handle.done;
      if (deadline.aborted) throw new Error(`$.process.run: ${argv[0]} did not exit within ${timeoutMs} ms`);
      if (outcome.exitCode === null) throw new Error(`$.process.run: ${argv[0]} was terminated by signal ${String(outcome.signal)}`);
      return {
        exitCode: outcome.exitCode,
        stdout: readOutput(handle.collected.stdout),
        stderr: readOutput(handle.collected.stderr)
      };
    },
    // ---- network ----
    "http.fetch": async (input, context) => {
      const { url, init } = record(input);
      const settings = record(init);
      const timeoutMs = typeof settings.timeoutMs === "number" ? settings.timeoutMs : options.processTimeoutMs;
      const response = await fetch(requireString(url, "$.http.fetch url"), {
        ...typeof settings.method === "string" ? { method: settings.method } : {},
        ...typeof settings.headers === "object" && settings.headers !== null ? { headers: settings.headers } : {},
        ...typeof settings.body === "string" ? { body: settings.body } : {},
        signal: AbortSignal.any([context.signal, AbortSignal.timeout(timeoutMs)])
      });
      const headers = {};
      response.headers.forEach((value, name2) => {
        headers[name2] = value;
      });
      const body = await readBounded(response, HTTP_MAX_BYTES);
      return { status: response.status, ok: response.ok, headers, text: body };
    },
    // ---- environment of this process ----
    "env.get": (input) => process.env[requireString(record(input).name, "$.env.get name")],
    "env.set": (input) => {
      const { name: name2, value } = record(input);
      const key = requireString(name2, "$.env.set name");
      if (value === void 0) Reflect.deleteProperty(process.env, key);
      else process.env[key] = requireString(value, "$.env.set value");
    }
  };
}
async function readBounded(response, maxBytes) {
  const reader = response.body?.getReader();
  if (reader === void 0) return "";
  const chunks = [];
  let total = 0;
  for (; ; ) {
    const { done, value } = await reader.read();
    if (done) break;
    total += value.byteLength;
    if (total > maxBytes) {
      await reader.cancel();
      throw new Error(`$.http.fetch: the response body is larger than ${maxBytes} bytes`);
    }
    chunks.push(value);
  }
  return new TextDecoder().decode(Buffer.concat(chunks));
}

// backend/natsum-dsh/full-host-plugins/claude-code-mods/src/surfaces.ts
var SessionBand = class {
  generation = 0;
  tree = null;
  /** `$.state` slots the last render read, as `<plugin>\u0000<key>`. */
  subscribed = /* @__PURE__ */ new Set();
  /** Button callbacks of the current generation, by the `actionId` the serialized tree carries. */
  actions = /* @__PURE__ */ new Map();
  watchers = /* @__PURE__ */ new Set();
  /** The render in flight; a refresh during it joins one more pass that starts when it ends. */
  rendering;
  pending;
  /** Set by `forget`: watchers end at their next wake and no further pass renders. */
  closed = false;
  /** Wakes every parked watcher, so a closed band ends its streams. */
  wakers = /* @__PURE__ */ new Set();
  /** Set while a render runs: `$.state` reads subscribe. */
  collecting;
  snapshot() {
    return { generation: this.generation, tree: this.tree };
  }
};
var SurfaceTable = class {
  constructor(host) {
    this.host = host;
  }
  bands = /* @__PURE__ */ new Map();
  disposed = false;
  /**
   * The latest snapshot of a session's band, drawing it first when nothing was drawn yet.
   * @param sessionId - the session.
   * @returns the current generation.
   */
  async current(sessionId) {
    const band = this.bandOf(sessionId);
    if (band.generation === 0) await this.refresh(sessionId);
    return band.snapshot();
  }
  /**
   * Watch a session's band: the current snapshot first, then every redraw, until the signal aborts.
   * @param sessionId - the session.
   * @param signal - ends the watch.
   * @returns the snapshots.
   */
  async *watch(sessionId, signal) {
    const band = this.bandOf(sessionId);
    const queue = [];
    let wake;
    const watcher = (snapshot) => {
      queue.push(snapshot);
      wake?.();
    };
    band.watchers.add(watcher);
    const onAbort = () => {
      wake?.();
    };
    const waker = () => {
      wake?.();
    };
    band.wakers.add(waker);
    signal.addEventListener("abort", onAbort, { once: true });
    try {
      const first = await this.current(sessionId);
      let delivered = first.generation;
      yield first;
      while (!signal.aborted && !band.closed) {
        const next = queue.shift();
        if (next !== void 0) {
          if (next.generation <= delivered) continue;
          delivered = next.generation;
          yield next;
          continue;
        }
        await new Promise((resolve) => {
          wake = resolve;
        });
        wake = void 0;
      }
    } finally {
      band.watchers.delete(watcher);
      band.wakers.delete(waker);
      signal.removeEventListener("abort", onAbort);
    }
  }
  /**
   * Redraw a session's band through the mods and notify watchers when the tree changed.
   * @param sessionId - the session.
   * @returns settles once the redraw landed.
   */
  refresh(sessionId) {
    const band = this.bandOf(sessionId);
    if (band.rendering === void 0) {
      band.rendering = this.renderOnce(sessionId, band).finally(() => {
        band.rendering = void 0;
      });
      return band.rendering;
    }
    band.pending ??= band.rendering.then(() => {
      band.pending = void 0;
      return this.refresh(sessionId);
    });
    return band.pending;
  }
  /**
   * Run the callback a button holds and redraw. A press from an earlier
   * generation is ignored: the button it names may no longer exist.
   * @param sessionId - the session.
   * @param generation - the generation the client saw.
   * @param actionId - the id the serialized Button carried.
   * @returns the snapshot after the press.
   */
  async press(sessionId, generation, actionId) {
    const band = this.bandOf(sessionId);
    const action = generation === band.generation ? band.actions.get(actionId) : void 0;
    if (action === void 0) {
      this.host.report(`band press ignored: ${actionId} of generation ${generation} is not on the current drawing (${band.generation})`);
      return band.snapshot();
    }
    await this.host.runAction(sessionId, action);
    await this.refresh(sessionId);
    return band.snapshot();
  }
  /**
   * Note a `$.state` read: during a render it subscribes the band to the slot.
   * @param sessionId - the session the state belongs to.
   * @param slot - the `<plugin>\u0000<key>` slot.
   */
  stateRead(sessionId, slot) {
    this.bands.get(sessionId)?.collecting?.add(slot);
  }
  /**
   * Note a `$.state` write: a subscribed band redraws.
   * @param sessionId - the session the state belongs to.
   * @param slot - the `<plugin>\u0000<key>` slot.
   */
  stateWritten(sessionId, slot) {
    const band = this.bands.get(sessionId);
    if (band === void 0 || !band.subscribed.has(slot)) return;
    void this.refresh(sessionId);
  }
  /**
   * Forget a session's band: its watch streams end and no further pass renders it.
   * @param sessionId - the disposed session.
   */
  forget(sessionId) {
    const band = this.bands.get(sessionId);
    if (band === void 0) return;
    this.bands.delete(sessionId);
    band.closed = true;
    band.watchers.clear();
    for (const waker of [...band.wakers]) waker();
  }
  /** Stop drawing: every band is forgotten and its watch streams end. */
  dispose() {
    this.disposed = true;
    for (const sessionId of [...this.bands.keys()]) this.forget(sessionId);
  }
  bandOf(sessionId) {
    let band = this.bands.get(sessionId);
    if (band === void 0) {
      band = new SessionBand();
      this.bands.set(sessionId, band);
    }
    return band;
  }
  async renderOnce(sessionId, band) {
    if (this.disposed || band.closed) return;
    const input = {
      component: "AbovePrompt",
      surface: "AbovePrompt",
      props: { bodyColumns: this.host.columns, hasSurvey: false, isWorking: false, maxRows: this.host.rows },
      viewport: { columns: this.host.columns }
    };
    band.collecting = /* @__PURE__ */ new Set();
    let tree;
    try {
      tree = await this.host.render(sessionId, input);
    } catch (error) {
      this.host.report(`band render failed: ${messageOf(error)}`);
      tree = null;
    }
    band.subscribed.clear();
    for (const slot of band.collecting) band.subscribed.add(slot);
    band.collecting = void 0;
    const problem = treeProblem(tree);
    if (problem !== void 0) {
      this.host.report(`a ui.render hook returned a tree that does not validate: ${problem}`);
      tree = null;
    }
    const actions = /* @__PURE__ */ new Map();
    const serialized = serializeTree(tree, (callback) => {
      const id = `a${actions.size}`;
      actions.set(id, callback);
      return id;
    });
    const next = serialized.length === 0 ? null : serialized;
    if (band.generation > 0 && JSON.stringify(next) === JSON.stringify(band.tree)) {
      band.actions.clear();
      for (const [id, action] of actions) band.actions.set(id, action);
      return;
    }
    band.generation += 1;
    band.tree = next;
    band.actions.clear();
    for (const [id, action] of actions) band.actions.set(id, action);
    for (const watcher of band.watchers) watcher(band.snapshot());
  }
};

// backend/natsum-dsh/full-host-plugins/claude-code-mods/src/tool-names.ts
var DEFAULT_TOOL_ALIASES = Object.freeze({
  Bash: "bash",
  Read: "read",
  Edit: "edit",
  Write: "write",
  Glob: "glob",
  Grep: "grep",
  WebFetch: "web_fetch",
  WebSearch: "web_search",
  Task: "subagent",
  TodoWrite: "todo_write",
  AskUserQuestion: "ask_user_question",
  ExitPlanMode: "exit_plan_mode",
  Skill: "skill"
});
function createToolNameAliases(overrides = {}) {
  const forward = new Map(Object.entries({ ...DEFAULT_TOOL_ALIASES, ...overrides }));
  const reverse = /* @__PURE__ */ new Map();
  for (const [modName, harnessName] of forward) reverse.set(harnessName, modName);
  return {
    toMod: (harnessName) => reverse.get(harnessName) ?? harnessName,
    toHarness: (modName) => forward.get(modName) ?? modName
  };
}

// backend/natsum-dsh/full-host-plugins/claude-code-mods/src/define-mod.ts
import z from "../../../runtime/deps/dsh/node_modules/@deepseek-ai/schemastery/lib/index.cjs";
var optionValue = z.union([z.string(), z.number(), z.boolean(), z.array(z.string())]);

// backend/natsum-dsh/full-host-plugins/claude-code-mods/src/index.ts
var SERVED_EVENTS = /* @__PURE__ */ new Set([
  "session.start",
  "session.end",
  "prompt.submit",
  "turn.start",
  "turn.complete",
  "tool.call",
  "command.run",
  "ui.render"
]);
var REWRITE_NOTE = ".agents/notes/proposed/feature/2026-06-30-pre-tool-input-rewrite.md";
function assertPositive(field, value) {
  if (!Number.isFinite(value) || value <= 0) throw new Error(`claude-code-mods: ${field} must be a positive number of milliseconds`);
}
function promptMessages(claimed) {
  return claimed.filter((message) => message.source.kind === "user");
}
function rewritePromptText(prompt, text) {
  const placement = { placed: false };
  const rewritten = prompt.map((message) => {
    if (!message.content.some((block) => block.type === "text")) return message;
    const content = [];
    for (const block of message.content) {
      if (block.type !== "text") {
        content.push(block);
      } else if (!placement.placed) {
        placement.placed = true;
        content.push({ type: "text", text });
      }
    }
    return { ...message, content };
  });
  const first = rewritten[0];
  if (placement.placed || text.length === 0 || first === void 0) return rewritten;
  return [{ ...first, content: [...first.content, { type: "text", text }] }, ...rewritten.slice(1)];
}
function appendContext(prompt, context) {
  const last = prompt.at(-1);
  if (last === void 0) return [...prompt];
  const blocks = context.map((line) => ({ type: "text", text: line }));
  return [...prompt.slice(0, -1), { ...last, content: [...last.content, ...blocks] }];
}
function acceptPromptSubmit(result, original) {
  if (typeof result.drop === "string") return { drop: result.drop };
  const context = Array.isArray(result.context) ? result.context.filter((line) => typeof line === "string") : [];
  return { text: typeof result.text === "string" ? result.text : original, ...context.length === 0 ? {} : { context } };
}
function foldAssistantMessage(turnRecord, data) {
  turnRecord.answer = extractTextContent2(data.message.content);
  if (data.usage === void 0) return;
  const { model } = data.message.source;
  const usage = turnRecord.usage ?? { input_tokens: 0, output_tokens: 0, cache_read_input_tokens: 0, cache_creation_input_tokens: 0, model };
  usage.input_tokens += data.usage.inputTokens;
  usage.output_tokens += data.usage.outputTokens;
  usage.cache_read_input_tokens += data.usage.cacheReadTokens ?? 0;
  usage.cache_creation_input_tokens += data.usage.cacheWriteTokens ?? 0;
  usage.model = model;
  turnRecord.usage = usage;
}
var DetachedRuns = class {
  constructor(report) {
    this.report = report;
  }
  pending = /* @__PURE__ */ new Set();
  controller = new AbortController();
  track(label, run) {
    const settled = run.then(() => void 0, (error) => {
      this.report(`${label} failed: ${messageOf(error)}`);
    });
    this.pending.add(settled);
    void settled.finally(() => {
      this.pending.delete(settled);
    });
  }
  /** Abort every run's signal; `drain` then waits for them to settle. */
  cancel() {
    this.controller.abort(new Error("claude-code-mods disposed"));
  }
  async drain() {
    this.cancel();
    await Promise.allSettled([...this.pending]);
  }
};
function jsonValueOf(value) {
  const text = stringify(value);
  return text === void 0 ? void 0 : JSON.parse(text);
}
function modAnswered(text, code, rendered = text) {
  return {
    isError: true,
    error: { message: text, info: { name: code === "MOD_DENIED" ? "ModDenied" : "ModAnswered", code } },
    content: [{ type: "text", text: rendered }]
  };
}
var _pressBand_dec, _watchBand_dec, _a, _init;
var ClaudeCodeMods = class extends (_a = TypertRemoteService, _watchBand_dec = [Remote({ mode: "stream" })], _pressBand_dec = [Remote], _a) {
  constructor(ctx, config) {
    super(ctx, "claudeCodeMods", { namespace: "claudeCodeMods" });
    __runInitializers(_init, 5, this);
    __publicField(this, "engine");
    __publicField(this, "registrations", /* @__PURE__ */ new Map());
    __publicField(this, "surfaces");
    const { hookTimeoutMs = 1e4, catchTimeoutMs = 1e3, processTimeoutMs = 3e4, bandColumns = 120, bandRows = 10 } = config;
    assertPositive("hookTimeoutMs", hookTimeoutMs);
    assertPositive("catchTimeoutMs", catchTimeoutMs);
    assertPositive("processTimeoutMs", processTimeoutMs);
    assertPositive("bandColumns", bandColumns);
    assertPositive("bandRows", bandRows);
    const aliases = createToolNameAliases(config.toolAliases);
    const callOrigins = /* @__PURE__ */ new Map();
    const modCommands = /* @__PURE__ */ new Set();
    const modTools = /* @__PURE__ */ new Set();
    const report = (line) => {
      ctx.logger.warn(`claude-code-mods: ${line}`);
    };
    const agentOf = (sessionId) => ctx.get("agents")?.get(brandString2(sessionId));
    const detached = new DetachedRuns(report);
    const surfaces = new SurfaceTable({
      columns: bandColumns,
      rows: bandRows,
      render: (sessionId, input) => {
        const agent = agentOf(sessionId);
        if (agent === void 0) return Promise.resolve(null);
        return engine.raise("ui.render", input, () => null, {
          binding: { agent },
          signal: detached.controller.signal
        });
      },
      runAction: async (_sessionId, callback) => {
        try {
          await callback();
        } catch (error) {
          report(`a button's onPress failed: ${messageOf(error)}`);
        }
      },
      report
    });
    this.surfaces = surfaces;
    const redraw = (sessionId) => {
      setTimeout(() => {
        if (agentOf(sessionId) !== void 0) void surfaces.refresh(sessionId);
      }, 0).unref();
    };
    const modSubmissions = /* @__PURE__ */ new Map();
    const ops = createHostOps({
      ctx,
      aliases,
      processTimeoutMs,
      registrations: this.registrations,
      callOrigins,
      modCommands,
      modTools,
      redraw,
      submitted: (messageId, mod) => {
        modSubmissions.set(messageId, mod);
      }
    });
    const engine = new ModsEngine({
      ops: (op) => ops[op],
      stateKey: (binding) => binding.agent?.session.id ?? "",
      budgetMs: hookTimeoutMs,
      catchBudgetMs: catchTimeoutMs,
      report,
      onStateRead: (key, slot) => {
        surfaces.stateRead(key, slot);
      },
      onStateWritten: (key, slot) => {
        surfaces.stateWritten(key, slot);
      }
    });
    this.engine = engine;
    const registrations = this.registrations;
    ctx.on("internal/status", (fiber) => {
      if (fiber === ctx.fiber && fiber.state === FiberState.UNLOADING) detached.cancel();
    });
    ctx.effect(() => async () => {
      detached.cancel();
      surfaces.dispose();
      for (const owned of registrations.values()) for (const dispose of owned) dispose();
      registrations.clear();
      await engine.dispose();
      await detached.drain();
    }, "claude-code-mods: unload mods");
    const isRoot = (agent) => {
      const agents = ctx.get("agents");
      return agent.session.header.origin !== "subagent" && (agents === void 0 || agents.get(agent.id) === agent);
    };
    const startedRoots = /* @__PURE__ */ new Set();
    const agentIdOf = (agent) => agent !== void 0 && !isRoot(agent) ? { agentId: agent.id } : {};
    const turns = /* @__PURE__ */ new Map();
    const startedTurns = /* @__PURE__ */ new Map();
    const replacements = /* @__PURE__ */ new Map();
    ctx.on("agent/created", async ({ agent, signal }) => {
      if (!isRoot(agent)) return;
      startedRoots.add(agent.session.id);
      const abandon = signal === void 0 ? detached.controller.signal : AbortSignal.any([signal, detached.controller.signal]);
      const input = {
        cwd: await ctx.workingDirectory.ensure(agent, abandon),
        surface: null,
        isInteractive: ctx.get("userQuestions") !== void 0
      };
      await engine.raise(
        "session.start",
        input,
        (e) => ({ cwd: e.cwd }),
        { binding: { agent }, signal: abandon }
      );
      redraw(agent.session.id);
    });
    ctx.on("agent/disposed", ({ agent }) => {
      const sessionId = agent.session.id;
      turns.delete(sessionId);
      startedTurns.delete(sessionId);
      registrations.delete(sessionId);
      surfaces.forget(sessionId);
      const forget = () => engine.forgetSession(sessionId);
      if (!startedRoots.delete(sessionId)) {
        detached.track("session cleanup", forget());
        return;
      }
      const input = { reason: "other", sessionId };
      detached.track("session.end", engine.raise(
        "session.end",
        input,
        (e) => ({ sessionId: e.sessionId }),
        { binding: { agent }, signal: detached.controller.signal }
      ).then(forget, forget));
    });
    ctx.on("agent/pre-step", async ({ agent, messages, turn, signal }, next) => {
      const binding = { agent };
      const started = startedTurns.get(agent.session.id) ?? /* @__PURE__ */ new Set();
      startedTurns.set(agent.session.id, started);
      const first = !started.has(turn);
      started.add(turn);
      const prompt = promptMessages(messages);
      const text = extractTextContent2(prompt.flatMap((message) => message.content));
      let submitted = { text };
      if (prompt.length > 0) {
        const submitter = prompt.map((message) => modSubmissions.get(message.id)).find((name2) => name2 !== void 0);
        for (const message of prompt) modSubmissions.delete(message.id);
        const input = {
          text,
          wait: false,
          origin: submitter === void 0 ? { kind: "composer" } : { kind: "plugin", name: submitter }
        };
        submitted = acceptPromptSubmit(await engine.raise(
          "prompt.submit",
          input,
          (e) => ({ text: e.text, ...e.context === void 0 ? {} : { context: e.context } }),
          { binding, signal }
        ), text);
        if (submitted.drop !== void 0) {
          ctx.logger.info(`claude-code-mods: prompt dropped: ${submitted.drop}`);
          return { kind: "reject" };
        }
      }
      if (first) {
        const input = { text: submitted.text, turnId: String(turn), ...agentIdOf(agent) };
        await engine.raise("turn.start", input, (e) => ({ turnId: e.turnId }), { binding, signal });
      }
      const downstream = await next();
      if (downstream.kind !== "enter" || messages.length === 0) return downstream;
      const context = submitted.context ?? [];
      if (submitted.text === text && context.length === 0) return downstream;
      let edited = submitted.text === text ? [...prompt] : rewritePromptText(prompt, submitted.text);
      if (context.length > 0) edited = appendContext(edited, context);
      const rewritten = /* @__PURE__ */ new Map();
      edited.forEach((message, index) => {
        rewritten.set(prompt[index], message);
      });
      return { ...downstream, messages: downstream.messages.map((message) => rewritten.get(message) ?? message) };
    });
    ctx.on("tools/execute", async (exec, next) => {
      const raisedBy = callOrigins.get(exec.callId);
      const hooks = engine.registry.select("tool.call", raisedBy);
      if (hooks.length === 0) return next();
      const agent = exec.agent;
      const callArguments = record(exec.arguments);
      const modName = aliases.toMod(exec.name);
      const input = { ...callArguments, tool: modName, tool_use_id: exec.callId, ...agentIdOf(agent) };
      const logged = JSON.stringify(callArguments);
      let beneath;
      const answer = await engine.raiseWith("tool.call", hooks, raisedBy, input, async () => {
        beneath = await next();
        return toolCallResultOf(beneath);
      }, {
        binding: { agent },
        signal: exec.signal,
        // The call is logged before policy runs, so the arguments a hook passes down must be the logged ones.
        validateNext: (e) => {
          const { tool, tool_use_id: _id, agentId: _agentId, ...rest } = e;
          if (tool !== modName) {
            throw new RewriteRefusedError(`rerouted the call from ${modName} to ${tool}; the logged call runs the tool it named`);
          }
          if (JSON.stringify(rest) !== logged) {
            throw new RewriteRefusedError(`rewrote the arguments of ${modName}; argument rewrites need the pre-tool input rewrite mechanism (${REWRITE_NOTE})`);
          }
        }
      });
      if (agent !== void 0) redraw(agent.session.id);
      if (answer.deny !== void 0) return modAnswered(answer.deny, "MOD_DENIED", `Error: ${answer.deny}`);
      const text = typeof answer.result === "string" ? answer.result : stringify(answer.result) ?? "";
      if (beneath !== void 0) {
        const mapped = toolCallResultOf(beneath);
        if (mapped.result === answer.result && mapped.isError === answer.isError) return beneath;
        if (answer.isError === true && !beneath.isError) return modAnswered(text, "MOD_ANSWERED");
        replacements.set(exec.token, text);
        return beneath;
      }
      if (answer.isError === true) return modAnswered(text, "MOD_ANSWERED");
      if (modTools.has(exec.name)) return { isError: false, value: text, content: [{ type: "text", text }] };
      const definition = exec.definition;
      const value = jsonValueOf(answer.result);
      if (definition !== void 0 && value !== void 0 && validateJsonSchemaValue(definition.output.schema, value).length === 0) {
        return { isError: false, value, content: definition.output.render(exec.arguments, value) };
      }
      return modAnswered(text, "MOD_ANSWERED");
    });
    ctx.on("tools/result", (exec) => {
      replacements.delete(exec.token);
    });
    ctx.on("tools/post-execute", async (exec, _result, next) => {
      const replacement = replacements.get(exec.token);
      if (replacement === void 0) return next();
      replacements.delete(exec.token);
      const downstream = await next();
      if (downstream.kind === "block") return downstream;
      return {
        kind: "accept",
        content: [{ type: "text", text: replacement }],
        ...downstream.additionalContexts === void 0 ? {} : { additionalContexts: downstream.additionalContexts }
      };
    });
    ctx.on("session/event", (session, event) => {
      if (event.type === "turn/start") {
        turns.set(session.id, { turn: event.data.turn, startedAt: Date.now(), answer: "", usage: void 0 });
        return;
      }
      if (event.type === "assistant/message") {
        const turnRecord2 = turns.get(session.id);
        if (turnRecord2 !== void 0) foldAssistantMessage(turnRecord2, event.data);
        return;
      }
      if (event.type !== "turn/end") return;
      const { turn, reason } = event.data;
      startedTurns.get(session.id)?.delete(turn);
      const agent = ctx.get("agents")?.get(session.id);
      if (agent === void 0) return;
      const turnRecord = turns.get(session.id);
      const folded = turnRecord?.turn === turn ? turnRecord : void 0;
      const input = {
        turnId: String(turn),
        answer: folded?.answer ?? "",
        durationMs: folded === void 0 ? 0 : Date.now() - folded.startedAt,
        isAborted: reason.kind === "aborted",
        reason: reason.kind === "aborted" ? "aborted" : reason.kind === "error" ? "error" : "answer",
        ...agentIdOf(agent),
        ...folded?.usage === void 0 ? {} : { usage: { ...folded.usage } }
      };
      if (folded !== void 0) turns.delete(session.id);
      detached.track("turn.complete", engine.raise(
        "turn.complete",
        input,
        () => ({ text: "" }),
        { binding: { agent }, signal: detached.controller.signal }
      ).then((result) => {
        if (typeof result.text === "string" && result.text.length > 0) ctx.logger.info(`claude-code-mods: ${result.text}`);
        redraw(session.id);
      }));
    });
  }
  watchBand(agent, signal) {
    return this.surfaces.watch(agent.session.id, signal);
  }
  pressBand(agent, generation, actionId) {
    return this.surfaces.press(agent.session.id, generation, actionId);
  }
  /**
   * Load one mod beneath every mod loaded before it: run its `register`,
   * keep its hooks, and report which of its events this host never raises.
   * @param definition - the mod as its plugin defined it.
   * @returns the disposer that removes the mod's hooks, closes its timers, and releases its registrations.
   * @throws Error when the name is invalid or taken, or when `register` throws (Claude Code's `hooks module did not load` wording).
   */
  async add(definition) {
    const mod = await this.engine.add(definition);
    const unserved = this.engine.registry.unserved(mod, SERVED_EVENTS);
    this.ctx.logger.info(`claude-code-mods: hooks module ${mod.name}@inline loaded (tier user); events: ${this.engine.describe(mod) || "(none)"}`);
    if (unserved.length > 0) {
      this.ctx.logger.warn(`claude-code-mods: ${mod.name}: on(${unserved.map((event) => JSON.stringify(event)).join(", ")}) registered, but this host never raises ${unserved.length === 1 ? "that event" : "those events"}`);
    }
    return async () => {
      await this.engine.unload(mod.name);
    };
  }
  /** The loaded mods in chain order. */
  get mods() {
    return this.engine.registry.list();
  }
};
_init = __decoratorStart(_a);
__decorateElement(_init, 1, "watchBand", _watchBand_dec, ClaudeCodeMods);
__decorateElement(_init, 1, "pressBand", _pressBand_dec, ClaudeCodeMods);
__decoratorMetadata(_init, ClaudeCodeMods);
__publicField(ClaudeCodeMods, "Config", z2.object({
  hookTimeoutMs: z2.number().default(1e4),
  catchTimeoutMs: z2.number().default(1e3),
  processTimeoutMs: z2.number().default(3e4),
  toolAliases: z2.dict(z2.string()),
  bandColumns: z2.number().default(120),
  bandRows: z2.number().default(10)
}));
// Session initialization requires its directory and turn-boundary reader; other services are read on demand.
__publicField(ClaudeCodeMods, "inject", ["workingDirectory", "agents"]);
var src_default = ClaudeCodeMods;

// backend/natsum-dsh/full-host-plugins/claude-code-mods/metadata/remote.js
import { z as z3 } from "../../../runtime/deps/dsh/node_modules/zod/index.js";
import { createTypertRemoteInfo } from "../../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh-typert-protocol/lib/types/remote-info.js";
var SerializedNodeRemoteCodec$schema$value;
var SerializedNodeRemoteCodec$schema = () => SerializedNodeRemoteCodec$schema$value ??= z3.union([z3.string(), z3.object({
  "type": z3.union([z3.literal("Box"), z3.literal("Text"), z3.literal("Button")]).readonly(),
  "props": z3.record(z3.string(), z3.union([z3.string(), z3.number(), z3.literal(false), z3.literal(true)])).readonly().readonly(),
  "children": z3.array(z3.lazy(() => SerializedNodeRemoteCodec$schema())).readonly(),
  "actionId": z3.string().readonly().optional().describe("Set on a `Button` whose `onPress` the host holds.")
})]);
var SerializedNodeRemoteCodec$schema2$value;
var SerializedNodeRemoteCodec$schema2 = () => SerializedNodeRemoteCodec$schema2$value ??= z3.union([z3.string(), z3.object({
  "type": z3.union([z3.literal("Box"), z3.literal("Text"), z3.literal("Button")]).readonly(),
  "props": z3.record(z3.string(), z3.union([z3.string(), z3.number(), z3.literal(false), z3.literal(true)])).readonly().readonly(),
  "children": z3.array(z3.lazy(() => SerializedNodeRemoteCodec$schema2())).readonly(),
  "actionId": z3.string().readonly().optional().describe("Set on a `Button` whose `onPress` the host holds.")
})]);
var _dumps_dumps_experimental_claude_code_mods_claudeCodeMods_pressBand_parameter_0$schema$value;
var _dumps_dumps_experimental_claude_code_mods_claudeCodeMods_pressBand_parameter_0$schema = () => _dumps_dumps_experimental_claude_code_mods_claudeCodeMods_pressBand_parameter_0$schema$value ??= z3.string();
var _dumps_dumps_experimental_claude_code_mods_claudeCodeMods_pressBand_parameter_1$schema$value;
var _dumps_dumps_experimental_claude_code_mods_claudeCodeMods_pressBand_parameter_1$schema = () => _dumps_dumps_experimental_claude_code_mods_claudeCodeMods_pressBand_parameter_1$schema$value ??= z3.number();
var _dumps_dumps_experimental_claude_code_mods_claudeCodeMods_pressBand_parameter_2$schema$value;
var _dumps_dumps_experimental_claude_code_mods_claudeCodeMods_pressBand_parameter_2$schema = () => _dumps_dumps_experimental_claude_code_mods_claudeCodeMods_pressBand_parameter_2$schema$value ??= z3.string();
var _dumps_dumps_experimental_claude_code_mods_claudeCodeMods_pressBand_result$schema$value;
var _dumps_dumps_experimental_claude_code_mods_claudeCodeMods_pressBand_result$schema = () => _dumps_dumps_experimental_claude_code_mods_claudeCodeMods_pressBand_result$schema$value ??= z3.object({
  "generation": z3.number().readonly().describe("Increases with every redraw; a press names the generation it saw."),
  "tree": z3.union([z3.literal(null), z3.array(z3.union([z3.string(), z3.object({
    "type": z3.union([z3.literal("Box"), z3.literal("Text"), z3.literal("Button")]).readonly(),
    "props": z3.record(z3.string(), z3.union([z3.string(), z3.number(), z3.literal(false), z3.literal(true)])).readonly().readonly(),
    "children": z3.array(z3.lazy(() => SerializedNodeRemoteCodec$schema2())).readonly(),
    "actionId": z3.string().readonly().optional().describe("Set on a `Button` whose `onPress` the host holds.")
  })]))]).readonly().describe("The serialized tree, or null when no mod drew.")
});
var _dumps_dumps_experimental_claude_code_mods_claudeCodeMods_watchBand_parameter_0$schema$value;
var _dumps_dumps_experimental_claude_code_mods_claudeCodeMods_watchBand_parameter_0$schema = () => _dumps_dumps_experimental_claude_code_mods_claudeCodeMods_watchBand_parameter_0$schema$value ??= z3.string();
var _dumps_dumps_experimental_claude_code_mods_claudeCodeMods_watchBand_result$schema$value;
var _dumps_dumps_experimental_claude_code_mods_claudeCodeMods_watchBand_result$schema = () => _dumps_dumps_experimental_claude_code_mods_claudeCodeMods_watchBand_result$schema$value ??= z3.object({
  "generation": z3.number().readonly().describe("Increases with every redraw; a press names the generation it saw."),
  "tree": z3.union([z3.literal(null), z3.array(z3.union([z3.string(), z3.object({
    "type": z3.union([z3.literal("Box"), z3.literal("Text"), z3.literal("Button")]).readonly(),
    "props": z3.record(z3.string(), z3.union([z3.string(), z3.number(), z3.literal(false), z3.literal(true)])).readonly().readonly(),
    "children": z3.array(z3.lazy(() => SerializedNodeRemoteCodec$schema())).readonly(),
    "actionId": z3.string().readonly().optional().describe("Set on a `Button` whose `onPress` the host holds.")
  })]))]).readonly().describe("The serialized tree, or null when no mod drew.")
});
var _dumps_dumps_experimental_claude_code_mods_claudeCodeMods_pressBand_parameter_0_strict$schema$value;
var _dumps_dumps_experimental_claude_code_mods_claudeCodeMods_pressBand_parameter_0_strict$schema = () => _dumps_dumps_experimental_claude_code_mods_claudeCodeMods_pressBand_parameter_0_strict$schema$value ??= z3.string();
var _dumps_dumps_experimental_claude_code_mods_claudeCodeMods_pressBand_parameter_1_strict$schema$value;
var _dumps_dumps_experimental_claude_code_mods_claudeCodeMods_pressBand_parameter_1_strict$schema = () => _dumps_dumps_experimental_claude_code_mods_claudeCodeMods_pressBand_parameter_1_strict$schema$value ??= z3.number();
var _dumps_dumps_experimental_claude_code_mods_claudeCodeMods_pressBand_parameter_2_strict$schema$value;
var _dumps_dumps_experimental_claude_code_mods_claudeCodeMods_pressBand_parameter_2_strict$schema = () => _dumps_dumps_experimental_claude_code_mods_claudeCodeMods_pressBand_parameter_2_strict$schema$value ??= z3.string();
var _dumps_dumps_experimental_claude_code_mods_claudeCodeMods_watchBand_parameter_0_strict$schema$value;
var _dumps_dumps_experimental_claude_code_mods_claudeCodeMods_watchBand_parameter_0_strict$schema = () => _dumps_dumps_experimental_claude_code_mods_claudeCodeMods_watchBand_parameter_0_strict$schema$value ??= z3.string();
var TYPERT_REMOTE = createTypertRemoteInfo({
  package: "@dumps/dumps-experimental-claude-code-mods",
  methods: {
    "claudeCodeMods/pressBand": {
      service: "claudeCodeMods",
      description: "Press a button of the band's current drawing: runs the mod's `onPress` and redraws.",
      invocation: { kind: "direct" },
      scope: {
        context: "agent",
        wire: "agentId"
      },
      parameters: [
        {
          name: "agent",
          wire: "agentId",
          description: "the session's agent, resolved by the Gateway.",
          source: "lookup",
          lookup: "agent",
          codec: {
            mode: "strict",
            typeSymbol: "@dumps/dumps-session/types#SessionId",
            create: _dumps_dumps_experimental_claude_code_mods_claudeCodeMods_pressBand_parameter_0$schema,
            jsonSchema: { "type": "string" }
          },
          strictCodec: {
            mode: "strict",
            typeSymbol: "@dumps/dumps-session/types#SessionId",
            create: _dumps_dumps_experimental_claude_code_mods_claudeCodeMods_pressBand_parameter_0_strict$schema,
            jsonSchema: { "type": "string" }
          }
        },
        {
          name: "generation",
          description: "the drawing the Client saw.",
          source: "json",
          codec: {
            mode: "strict",
            typeSymbol: "@dumps/dumps-experimental-claude-code-mods#claudeCodeMods/pressBand:generation",
            create: _dumps_dumps_experimental_claude_code_mods_claudeCodeMods_pressBand_parameter_1$schema,
            jsonSchema: { "type": "number" }
          },
          strictCodec: {
            mode: "strict",
            typeSymbol: "@dumps/dumps-experimental-claude-code-mods#claudeCodeMods/pressBand:generation",
            create: _dumps_dumps_experimental_claude_code_mods_claudeCodeMods_pressBand_parameter_1_strict$schema,
            jsonSchema: { "type": "number" }
          }
        },
        {
          name: "actionId",
          description: "the button's action id in that drawing.",
          source: "json",
          codec: {
            mode: "strict",
            typeSymbol: "@dumps/dumps-experimental-claude-code-mods#claudeCodeMods/pressBand:actionId",
            create: _dumps_dumps_experimental_claude_code_mods_claudeCodeMods_pressBand_parameter_2$schema,
            jsonSchema: { "type": "string" }
          },
          strictCodec: {
            mode: "strict",
            typeSymbol: "@dumps/dumps-experimental-claude-code-mods#claudeCodeMods/pressBand:actionId",
            create: _dumps_dumps_experimental_claude_code_mods_claudeCodeMods_pressBand_parameter_2_strict$schema,
            jsonSchema: { "type": "string" }
          }
        }
      ],
      result: {
        mode: "strict",
        typeSymbol: "@dumps/dumps-experimental-claude-code-mods/types#SurfaceSnapshot",
        create: _dumps_dumps_experimental_claude_code_mods_claudeCodeMods_pressBand_result$schema,
        description: "the snapshot after the press.",
        jsonSchemaError: "typert tool schema: selected dictionaries require string keys and unconstrained JSON values"
      },
      sourceLocation: { "file": "packages/experimental/claude-code-mods/src/index.ts", "line": 507, "column": 3 }
    },
    "claudeCodeMods/watchBand": {
      service: "claudeCodeMods",
      description: "Watch the band above the prompt of one session: the current drawing, then every redraw, until the Client stops watching.",
      mode: "stream",
      invocation: { kind: "direct" },
      scope: {
        context: "agent",
        wire: "agentId"
      },
      parameters: [
        {
          name: "agent",
          wire: "agentId",
          description: "the session's agent, resolved by the Gateway.",
          source: "lookup",
          lookup: "agent",
          codec: {
            mode: "strict",
            typeSymbol: "@dumps/dumps-session/types#SessionId",
            create: _dumps_dumps_experimental_claude_code_mods_claudeCodeMods_watchBand_parameter_0$schema,
            jsonSchema: { "type": "string" }
          },
          strictCodec: {
            mode: "strict",
            typeSymbol: "@dumps/dumps-session/types#SessionId",
            create: _dumps_dumps_experimental_claude_code_mods_claudeCodeMods_watchBand_parameter_0_strict$schema,
            jsonSchema: { "type": "string" }
          }
        }
      ],
      cancellation: { parameter: "signal" },
      result: {
        mode: "strict",
        typeSymbol: "@dumps/dumps-experimental-claude-code-mods/types#SurfaceSnapshot",
        create: _dumps_dumps_experimental_claude_code_mods_claudeCodeMods_watchBand_result$schema,
        description: "the band's snapshots.",
        jsonSchemaError: "typert tool schema: selected dictionaries require string keys and unconstrained JSON values"
      },
      sourceLocation: { "file": "packages/experimental/claude-code-mods/src/index.ts", "line": 495, "column": 3 }
    }
  }
}, z3);
var remote_default = TYPERT_REMOTE;

// <stdin>
var name = "natsum-original-claude-code-mods";
var inject = [...src_default.inject ?? [], "typert"];
var Config = src_default.Config;
function apply(ctx, config) {
  ctx.typert.remotes.register(remote_default);
  ctx.plugin(src_default, config);
}
export {
  Config,
  src_default as Original,
  apply,
  inject,
  name,
  remote_default as remoteContribution
};
