import type { IGloomTaskService } from "@gloom/services";

/**
 * onDynamicWorkspaceEvent 合同修复（task-1 根因）。
 *
 * 现象：分叉（forkAssistant）后 onSessionCreated 切换到子会话的瞬间，
 * `services.gloomTaskService.onDynamicWorkspaceEvent(scope)(listener)` 偶发
 * `xxx.onDynamicWorkspaceEvent(...) is not a function` 边界崩溃。
 *
 * 根因：Natsum renderer 的 feature proxy（packages/web/src/natsum-local-features.ts）
 * 把 host `runtime describe` 广告出的成员统一包进 async function（为了 refreshTasks
 * 副作用、__natsumBytes 解码与 unknown-key 重试）。ProxyChannel 的动态事件合同要求
 * `onDynamicXxx(arg)` 同步返回 Event（一个函数）；async 包装使其返回 Promise<Event>，
 * 调用点再 `(listener)` 时就抛出 "xxx.onDynamicWorkspaceEvent(...) is not a function"。
 * 调用点已有的 typeof 守卫只能挡住「方法缺失」，挡不住「方法存在但返回值不是 Event」。
 *
 * 这里在 workspace services 解析层恢复合同：
 * - 健康解析结果（原 ProxyChannel host、断连代理、远端 session services）同步返回
 *   Event，原样透传；
 * - 被 async 包装的解析结果返回 Promise<Event> 时，包一层同步 Event facade：
 *   订阅者立即拿到 disposable，底层 Event 就绪后再接管 listener。底层订阅在
 *   `onDynamicWorkspaceEvent(scope)` 调用时即已在服务端登记，事件队列从订阅时刻
 *   开始缓冲，facade 等待期间不会丢事件。
 *
 * 所有包装都按对象/成员缓存（WeakMap/WeakSet/Map），保证跨渲染引用稳定，
 * 不会拖动 React effect 的依赖数组。
 */

type WorkspaceEvent = { type?: string };
type WorkspaceEventListener = (event: WorkspaceEvent) => void;
type WorkspaceEventSubscription = (listener: WorkspaceEventListener) => { dispose(): void };
type DynamicEventMember = (arg?: unknown) => unknown;

const normalizedProxies = new WeakSet<object>();
const serviceProxies = new WeakMap<object, object>();
const accessorProxies = new WeakMap<object, object>();
const normalizedMembers = new WeakMap<DynamicEventMember, DynamicEventMember>();

function isThenable(value: unknown): value is Promise<unknown> {
  return Boolean(value) && typeof (value as Promise<unknown>).then === "function";
}

/** 与 ProxyChannel 的 isDynamicEvent 命名约定一致：onDynamic + 大写字母。 */
function isDynamicEventMember(name: string): boolean {
  return (
    name.length >= 10 &&
    name.startsWith("onDynamic") &&
    name.charCodeAt(9) >= 65 &&
    name.charCodeAt(9) <= 90
  );
}

function normalizeDynamicEventMember(member: DynamicEventMember): DynamicEventMember {
  const cached = normalizedMembers.get(member);
  if (cached) return cached;
  const normalized: DynamicEventMember = (arg) => {
    const result = member(arg);
    // 健康合同：同步 Event，原样透传。
    if (typeof result === "function") return result;
    // 被 feature proxy 的 async 包装破坏：Promise<Event>。恢复同步 Event 合同。
    if (isThenable(result)) {
      return (listener: WorkspaceEventListener) => {
        let disposed = false;
        let inner: { dispose(): void } | undefined;
        result.then(
          (event) => {
            if (disposed || typeof event !== "function") return;
            inner = (event as WorkspaceEventSubscription)(listener);
          },
          () => {
            // 订阅失败由 bridge 的 onError 上报；这里只避免 unhandled rejection。
          },
        );
        return {
          dispose() {
            disposed = true;
            inner?.dispose();
          },
        };
      };
    }
    // 其余形态（undefined 等）原样返回，由调用点的类型守卫降级为空订阅。
    return result;
  };
  normalizedMembers.set(member, normalized);
  return normalized;
}

/**
 * 让任意 task service 解析结果的 onDynamic* 成员满足 ProxyChannel 动态事件合同。
 * 同一 service 对象重复调用返回同一代理（WeakSet），保证引用稳定。
 */
export function normalizeGloomTaskServiceEvents<T extends object>(service: T): T {
  if (!service || typeof service !== "object") return service;
  if (normalizedProxies.has(service)) return service;
  const cached = serviceProxies.get(service);
  if (cached) return cached as T;
  const facadeByMember = new Map<string, DynamicEventMember>();
  const normalized = new Proxy(service, {
    get(target, prop, receiver) {
      const value = Reflect.get(target, prop, receiver);
      if (typeof prop === "string" && isDynamicEventMember(prop) && typeof value === "function") {
        let facade = facadeByMember.get(prop);
        if (!facade) {
          facade = normalizeDynamicEventMember(value as DynamicEventMember);
          facadeByMember.set(prop, facade);
        }
        return facade;
      }
      return value;
    },
  }) as T;
  normalizedProxies.add(normalized);
  serviceProxies.set(service, normalized);
  return normalized;
}

/**
 * 让任意 workspace services 解析结果的 gloomTaskService 带上合同正确的事件方法，
 * 其余成员原样透传。同一 accessor 重复调用返回同一代理（WeakSet）。
 */
export function withNormalizedWorkspaceTaskService<T extends object>(accessor: T): T {
  if (!accessor || typeof accessor !== "object") return accessor;
  if (normalizedProxies.has(accessor)) return accessor;
  const cached = accessorProxies.get(accessor);
  if (cached) return cached as T;
  const normalized = new Proxy(accessor, {
    get(target, prop, receiver) {
      const value = Reflect.get(target, prop, receiver);
      if (prop === "gloomTaskService" && value && typeof value === "object") {
        return normalizeGloomTaskServiceEvents(value as unknown as IGloomTaskService);
      }
      return value;
    },
  }) as T;
  normalizedProxies.add(normalized);
  accessorProxies.set(accessor, normalized);
  return normalized;
}