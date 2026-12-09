import {
  ProviderConfigService,
  type ProviderConfigLayerSnapshot,
  type ProviderConfigLayerUpdate,
} from "@gloom/provider";
import { NodeGloomBuiltinProviderConfigSource } from "./gloom-builtin-provider-config-source.js";
import {
  EndpointScopedGloomBuiltinSource,
  type EndpointScopedGloomBuiltinSourceOptions,
} from "./endpoint-scoped-gloom-builtin-source.js";
import {
  GloomBuiltinRemoteSynchronizer,
  type GloomBuiltinRemoteSynchronizerOptions,
  type GloomBuiltinRefreshResult,
} from "./gloom-builtin-remote-synchronizer.js";
import {
  NodePersonalProviderConfigRepository,
  type PersonalProviderConfigRecoveryEvent,
} from "./personal-provider-config-repository.js";

export interface NodeProviderConfigRuntimeOptions {
  readonly gloomBuiltinFilePath: string;
  readonly gloomBuiltinActiveFilePath?: string;
  readonly gloomBuiltinRemote?: Omit<GloomBuiltinRemoteSynchronizerOptions, "source">;
  readonly gloomBuiltinEnvironment?: Omit<
    EndpointScopedGloomBuiltinSourceOptions,
    "bundledFilePath"
  >;
  readonly onGloomBuiltinRefreshError?: (error: unknown) => void;
  readonly onPersonalConfigRecovery?: (event: PersonalProviderConfigRecoveryEvent) => void;
  readonly onPersonalConfigPollingError?: (error: unknown) => void;
  readonly personalFilePath: string;
  readonly personalPollingIntervalMs?: number | false;
  readonly importLegacy?: (
    gloomBuiltin: ProviderConfigLayerSnapshot,
  ) => Promise<ProviderConfigLayerUpdate | null>;
  readonly watch?: boolean;
}

/** 组装一个 Node.js 进程内共享的 Gloom Built-in/Personal Config 运行边界。 */
export class NodeProviderConfigRuntime {
  readonly configService: ProviderConfigService;
  readonly #gloomBuiltinSource:
    | NodeGloomBuiltinProviderConfigSource
    | EndpointScopedGloomBuiltinSource;
  readonly #personalRepository: NodePersonalProviderConfigRepository;
  readonly #remoteSynchronizer?: GloomBuiltinRemoteSynchronizer;
  readonly #onRemoteRefreshError?: (error: unknown) => void;
  #startPromise: Promise<void> | null = null;
  #disposed = false;
  readonly #checkListeners = new Set<() => Promise<void>>();
  #checkTimer: ReturnType<typeof setInterval> | null = null;
  #checkInFlight: Promise<void> | null = null;

  constructor(options: NodeProviderConfigRuntimeOptions) {
    this.#gloomBuiltinSource = options.gloomBuiltinEnvironment
      ? new EndpointScopedGloomBuiltinSource({
          bundledFilePath: options.gloomBuiltinFilePath,
          ...options.gloomBuiltinEnvironment,
        })
      : new NodeGloomBuiltinProviderConfigSource({
          bundledFilePath: options.gloomBuiltinFilePath,
          activeFilePath: options.gloomBuiltinActiveFilePath,
          watch: options.watch,
        });
    this.#remoteSynchronizer =
      options.gloomBuiltinRemote &&
      this.#gloomBuiltinSource instanceof NodeGloomBuiltinProviderConfigSource
        ? new GloomBuiltinRemoteSynchronizer({
            source: this.#gloomBuiltinSource,
            ...options.gloomBuiltinRemote,
          })
        : undefined;
    this.#onRemoteRefreshError = options.onGloomBuiltinRefreshError;
    this.#personalRepository = new NodePersonalProviderConfigRepository({
      filePath: options.personalFilePath,
      onRecovery: options.onPersonalConfigRecovery,
      onPollingError: options.onPersonalConfigPollingError,
      pollingIntervalMs: options.personalPollingIntervalMs,
      ...(options.importLegacy
        ? {
            importLegacy: async () => options.importLegacy!(await this.#gloomBuiltinSource.read()),
          }
        : {}),
    });
    this.configService = new ProviderConfigService({
      gloomBuiltinSource: this.#gloomBuiltinSource,
      personalRepository: this.#personalRepository,
    });
  }

  resolveGloomBuiltinActiveFilePath(): Promise<string> {
    return this.#gloomBuiltinSource instanceof NodeGloomBuiltinProviderConfigSource
      ? Promise.resolve(this.#gloomBuiltinSource.activeFilePath)
      : this.#gloomBuiltinSource.resolveActiveFilePath();
  }

  get personalRepository(): import("@gloom/provider").PersonalProviderConfigRepository {
    return this.#personalRepository;
  }

  /** Environment 同一周期检查中恢复未对齐依赖，不被下载 TTL 或失败挡住。 */
  onDidCheckGloomBuiltin(listener: () => Promise<void>): () => void {
    this.#checkListeners.add(listener);
    return () => this.#checkListeners.delete(listener);
  }

  start(): Promise<void> {
    if (this.#disposed) throw new Error("NodeProviderConfigRuntime 已 dispose");
    if (this.#startPromise) return this.#startPromise;
    const startPromise = this.configService.read().then(() => {
      if (this.#disposed) return;
      void this.#checkBackground();
      // Managed Worker 无下载配置也无恢复 owner，不建立周期任务。
      if (
        this.#remoteSynchronizer ||
        this.#gloomBuiltinSource instanceof EndpointScopedGloomBuiltinSource ||
        this.#checkListeners.size > 0
      ) {
        this.#checkTimer = setInterval(() => {
          void this.#checkBackground();
        }, 60_000);
        this.#checkTimer.unref?.();
      }
    });
    this.#startPromise = startPromise;
    void startPromise.catch(() => {
      if (this.#startPromise === startPromise) this.#startPromise = null;
    });
    return startPromise;
  }

  refreshGloomBuiltin(options?: { readonly force?: boolean }): Promise<GloomBuiltinRefreshResult> {
    if (this.#disposed) return Promise.resolve("disposed");
    if (this.#gloomBuiltinSource instanceof EndpointScopedGloomBuiltinSource) {
      return this.#gloomBuiltinSource.refresh(options);
    }
    return this.#remoteSynchronizer?.refresh(options) ?? Promise.resolve("skipped");
  }

  #checkBackground(): Promise<void> {
    if (this.#disposed) return Promise.resolve();
    if (this.#checkInFlight) return this.#checkInFlight;
    const check = Promise.allSettled([
      this.refreshGloomBuiltin(),
      ...[...this.#checkListeners].map((listener) => Promise.resolve().then(listener)),
    ])
      .then((results) => {
        if (this.#disposed) return;
        for (const result of results)
          if (result.status === "rejected") this.#onRemoteRefreshError?.(result.reason);
      })
      .finally(() => {
        if (this.#checkInFlight === check) this.#checkInFlight = null;
      });
    this.#checkInFlight = check;
    return check;
  }

  dispose(): void {
    if (this.#disposed) return;
    this.#disposed = true;
    if (this.#checkTimer) clearInterval(this.#checkTimer);
    this.#checkTimer = null;
    this.#checkListeners.clear();
    this.#remoteSynchronizer?.dispose();
    this.configService.dispose();
    this.#personalRepository.dispose();
    this.#gloomBuiltinSource.dispose();
  }
}

export function createNodeProviderConfigRuntime(
  options: NodeProviderConfigRuntimeOptions,
): NodeProviderConfigRuntime {
  return new NodeProviderConfigRuntime(options);
}
