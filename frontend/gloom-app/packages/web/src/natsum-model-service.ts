import type { Root } from "@gloom/ui";
type RootServices = Parameters<typeof Root>[0]["services"];
type IModelSelectionService = RootServices["modelSelectionService"];

type ModelSelectionView = Awaited<ReturnType<IModelSelectionService["getView"]>>;

type ModelSelection = NonNullable<NonNullable<Parameters<IModelSelectionService["getView"]>[0]>["selection"]>;

/** `/v1/natsum/models` 的真实目录项；不得把失败请求映射为空目录。 */
export interface NatsumModel {
  id: string;
  name: string;
  provider: string;
  providerName?: string;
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
  const preferenceListeners = new Set<Listener<NatsumSelection>>();
  const externalListeners = new Set<Listener<ModelSelection>>();
  const modelListeners = new Set<Listener<ModelSelectionView>>();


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
      providerId, providerName: models.find((model) => model.provider === providerId)?.providerName || providerId,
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
  function publish(value: ModelSelection | null) {
    const next = convert(value);
    if (JSON.stringify(next) === JSON.stringify(selection)) return;
    selection = next;
    for (const listener of selectionListeners) listener(selection && { ...selection });
  }
  function remember(value:ModelSelection) {
    const valid=convert(value);
    if(valid && find(valid.provider,valid.id)?.loaded)
      for(const listener of preferenceListeners)listener({...valid});
  }
  function updateModels(input: readonly NatsumModel[], openedSelection?: ModelSelection) {
    models = validate(input);
    revision += 1;
    if (selection && !convert({ providerId: selection.provider, modelId: selection.id,
      ...(selection.effort ? { options: { reasoningLevel: selection.effort } } : {}) })) publish(null);
    // 首份目录可能晚于会话快照。先校验并恢复该会话的选择，再向输入框发布首选项。
    if (revision===1 && !selection && openedSelection) modelSelectionService.applyNatsumSelection(openedSelection);
    const next = view();
    for (const listener of modelListeners) listener(next);


  }
  models = validate(initialModels);
  const modelSelectionService: IModelSelectionService & {
    readonly natsumModelBridge: true;
    publishNatsumSelection(value: ModelSelection | null): void;
    rememberNatsumSelection(value: ModelSelection): void;
    applyNatsumSelection(value: ModelSelection, rememberChoice?:boolean): boolean;
    onNatsumSelection(listener: Listener<ModelSelection>): () => void;
    getNatsumDefaultEffort(provider: string, id: string): string | undefined;
  } = {
    natsumModelBridge: true,
    getView: async (input) => view(input),
    onDidChange: (listener) => { modelListeners.add(listener); return { dispose: () => { modelListeners.delete(listener); } }; },
    publishNatsumSelection: publish,
    rememberNatsumSelection: remember,
    applyNatsumSelection(value, rememberChoice=false) {
      const next = convert(value);
      if (!next || !find(next.provider,next.id)?.loaded) return false;
      if(rememberChoice)remember(value);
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
  return {
    modelSelectionService, updateModels,
    canSend: () => !!selection && find(selection.provider, selection.id)?.loaded === true,
    getSelection: () => selection && { ...selection },
    // 离开聊天页时原生输入框会释放草稿。中枢只使用仍可用的选项或模型服务的首选项。
    getWorkflowSelection: () => selection ? { ...selection } : convert(preferred() ?? null),
    onPreference: (listener:Listener<NatsumSelection>) => {preferenceListeners.add(listener);return ()=>{preferenceListeners.delete(listener);};},
    subscribeSelection: (listener: Listener<NatsumSelection | null>) => { selectionListeners.add(listener); return () => { selectionListeners.delete(listener); }; },
  };
}
