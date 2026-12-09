import type { Root } from "@gloom/ui";
type RootServices = Parameters<typeof Root>[0]["services"];
type IModelSelectionService = RootServices["modelSelectionService"];
type IProviderSettingsService = RootServices["providerSettingsService"];
type ModelSelectionView = Awaited<ReturnType<IModelSelectionService["getView"]>>;
type ProviderSettingsView = Awaited<ReturnType<IProviderSettingsService["getView"]>>;
type ModelSelection = NonNullable<NonNullable<Parameters<IModelSelectionService["getView"]>[0]>["selection"]>;

/** `/v1/natsum/models` 的真实目录项；不得把失败请求映射为空目录。 */
export interface NatsumModel {
  id: string;
  name: string;
  provider: string;
  efforts: string[];
  defaultEffort?: string | null;
  loaded: boolean;
}
export interface NatsumSelection { provider: string; id: string; effort?: string }
type Listener<T> = (value: T) => void;

/** Gloom 仍拥有 Composer 草稿；这里只镜像它最后提交的有效选择，不提供模型推理。 */
export function createNatsumModelService(initialModels: readonly NatsumModel[]) {
  let models: NatsumModel[] = [];
  let revision = 0;
  let selection: NatsumSelection | null = null;
  const selectionListeners = new Set<Listener<NatsumSelection | null>>();
  const externalListeners = new Set<Listener<ModelSelection>>();
  const modelListeners = new Set<Listener<ModelSelectionView>>();
  const settingsListeners = new Set<Listener<ProviderSettingsView>>();

  function validate(input: readonly NatsumModel[]): NatsumModel[] {
    if (!Array.isArray(input)) throw new Error("模型目录格式无效");
    const seen = new Set<string>();
    return input.map((model) => {
      if (!model || typeof model.id !== "string" || !model.id.trim() || model.id.includes("$") ||
          typeof model.name !== "string" || !model.name.trim() || typeof model.provider !== "string" ||
          !model.provider.trim() || model.provider.includes("/") || !Array.isArray(model.efforts) ||
          model.efforts.some((value: unknown) => typeof value !== "string" || !value.trim()) ||
          new Set(model.efforts).size !== model.efforts.length || typeof model.loaded !== "boolean" ||
          (model.defaultEffort != null && !model.efforts.includes(model.defaultEffort))) {
        throw new Error("模型目录项无效，无法安全映射到原模型菜单");
      }
      const key = JSON.stringify([model.provider, model.id]);
      if (seen.has(key)) throw new Error("模型目录含重复的 provider 与 model id");
      seen.add(key);
      return { ...model, efforts: [...model.efforts] };
    });
  }
  function find(provider: string, id: string) { return models.find((model) => model.provider === provider && model.id === id); }
  function convert(value: ModelSelection | null | undefined): NatsumSelection | null {
    if (!value) return null;
    const model = find(value.providerId, value.modelId);
    const effort = value.options?.reasoningLevel;
    if (!model || (model.efforts.length > 0 && (!effort || !model.efforts.includes(effort))) ||
        (model.efforts.length === 0 && effort !== undefined)) return null;
    return { provider: model.provider, id: model.id, ...(effort ? { effort } : {}) };
  }
  function preferred(): ModelSelection | undefined {
    if(selection && find(selection.provider,selection.id)?.loaded)return {providerId:selection.provider,modelId:selection.id,
      ...(selection.effort?{options:{reasoningLevel:selection.effort}}:{})};
    const model = models.find((candidate) => candidate.loaded &&
      (candidate.efforts.length === 0 || candidate.defaultEffort != null));
    if (!model) return undefined;
    return { providerId: model.provider, modelId: model.id,
      ...(model.defaultEffort ? { options: { reasoningLevel: model.defaultEffort } } : {}) };
  }
  function providers() {
    return [...new Set(models.map((model) => model.provider))].map((providerId) => ({
      providerId, providerName: providerId,
      // 这是 Natsum 的 UI 标记，不声明模型实际使用哪种 API 格式。
      config: { api: { type: "natsum" } },
      models: models.filter((model) => model.provider === providerId).map((model) => ({
        modelId: model.id,
        config: { natsumDisplayName: model.name, natsumLoaded: model.loaded,
          optionSpecs: { reasoningLevel: { values: model.efforts } } },
      })),
    }));
  }
  function view(input?: { selection: ModelSelection | null }): ModelSelectionView {
    const initial = preferred();
    const valid = input ? convert(input.selection) : null;
    const effectiveSelection = valid ? { providerId: valid.provider, modelId: valid.id,
      ...(valid.effort ? { options: { reasoningLevel: valid.effort } } : {}) } : null;
    return { revision, providers: providers() as unknown as ModelSelectionView["providers"],
      ...(initial ? { preferredSelection: initial } : {}),
      ...(input ? { effectiveSelection, ...(input.selection && !valid ? { selectionIssue: "reasoning-level-missing" as const } : {}) } : {}) };
  }
  function settingsView(): ProviderSettingsView {
    return { revision, providerTemplates: [], providerOrder: [...new Set(models.map((model) => model.provider))],
      providers: providers().map((p) => ({ providerId: p.providerId, providerName: p.providerName,
        effectiveConfig: {}, models: [] })) as unknown as ProviderSettingsView["providers"] };
  }
  function publish(value: ModelSelection | null) {
    const next = convert(value);
    if (JSON.stringify(next) === JSON.stringify(selection)) return;
    selection = next;
    for (const listener of selectionListeners) listener(selection && { ...selection });
  }
  function updateModels(input: readonly NatsumModel[]) {
    models = validate(input);
    revision += 1;
    if (selection && !convert({ providerId: selection.provider, modelId: selection.id,
      ...(selection.effort ? { options: { reasoningLevel: selection.effort } } : {}) })) publish(null);
    const next = view();
    for (const listener of modelListeners) listener(next);
    const settings = settingsView();
    for (const listener of settingsListeners) listener(settings);
  }
  models = validate(initialModels);
  const modelSelectionService: IModelSelectionService & {
    readonly natsumModelBridge: true;
    publishNatsumSelection(value: ModelSelection | null): void;
    applyNatsumSelection(value: ModelSelection): boolean;
    onNatsumSelection(listener: Listener<ModelSelection>): () => void;
    getNatsumDefaultEffort(provider: string, id: string): string | undefined;
  } = {
    natsumModelBridge: true,
    getView: async (input) => view(input),
    onDidChange: (listener) => { modelListeners.add(listener); return { dispose: () => { modelListeners.delete(listener); } }; },
    publishNatsumSelection: publish,
    applyNatsumSelection(value) {
      const next = convert(value);
      if (!next || !find(next.provider,next.id)?.loaded) return false;
      if (JSON.stringify(selection) === JSON.stringify(next)) return true;
      publish(value);
      for (const listener of externalListeners) listener(value);
      return true;
    },
    onNatsumSelection(listener) {
      externalListeners.add(listener);
      return () => { externalListeners.delete(listener); };
    },
    getNatsumDefaultEffort: (provider, id) => find(provider, id)?.defaultEffort ?? undefined,
  };
  const unsupported = async () => { throw new Error("Natsum 当前只提供模型目录，配置修改尚未接入"); };
  const providerSettingsService = {
    getView: async () => settingsView(), refresh: async () => settingsView(),
    onDidChange: (listener: Listener<ProviderSettingsView>) => { settingsListeners.add(listener); return { dispose: () => { settingsListeners.delete(listener); } }; },
    createPersonalProvider: unsupported, resolveModelConfig: unsupported, savePersonalProviderOverlay: unsupported,
    deletePersonalProvider: unsupported, reorderPersonalProviders: unsupported, reorderPersonalModels: unsupported,
    addPersonalModel: unsupported, renamePersonalModel: unsupported, deletePersonalModel: unsupported,
    savePersonalModelDraft: unsupported, setPersonalModelEnabled: unsupported, testModelConnectivity: unsupported,
  } as unknown as IProviderSettingsService;
  return {
    modelSelectionService, providerSettingsService, updateModels,
    canSend: () => !!selection && find(selection.provider, selection.id)?.loaded === true,
    getSelection: () => selection && { ...selection },
    subscribeSelection: (listener: Listener<NatsumSelection | null>) => { selectionListeners.add(listener); return () => { selectionListeners.delete(listener); }; },
  };
}
