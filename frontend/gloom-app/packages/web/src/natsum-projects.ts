import type {Session, Summary} from "./natsum-conversation/index.js";
import type {Root} from "@gloom/ui";
import type {NatsumTaskList} from "../../ui/src/NatsumIntegration.js";
export type NatsumProjectService = NonNullable<Parameters<typeof Root>[0]["services"]["projectService"]>;
type IProjectService = NatsumProjectService;
type ProjectTree = Awaited<ReturnType<IProjectService["readTree"]>>;

type Call = <T>(action: string, params: object) => Promise<T>;

// 加入已有目录不会打开它，也不会立即建立 Gloom 组织索引。只补同一台设备上
// 已登记项目的历史摘要，不把未授权目录、已移除项目或远端同名会话带回本机。
async function includeLocalProjectHistory(tree: ProjectTree, currentRoot: string, call: Call) {
  const roots = new Map<string, string>();
  for (const project of tree.projects) {
    if (project.hostId !== "local" || project.deleted) continue;
    for (const {rootPath} of project.roots) {
      if (rootPath !== currentRoot) roots.set(rootPath, project.id);
    }
  }
  if (!roots.size) return tree;
  const query: Parameters<NatsumTaskList["listTaskList"]>[0] = {
    workspaceScopes: "host", kind: "timeline", sortBy: "updated",
  };
  type Result = Awaited<ReturnType<NatsumTaskList["listTaskList"]>>;
  const {items} = await call<Result>("gloom", {
    service: "windowController", method: "listTaskList", args: [query],
  });
  const key = (item: {workspacePath: string; taskId: string}) => JSON.stringify([item.workspacePath, item.taskId]);
  const known = new Set([...tree.tasks, ...(tree.deletedTasks ?? [])]
    .filter(item => item.hostId === "local" && !item.workspaceIdentity?.trim()).map(key));
  const tasks = [...tree.tasks];
  for (const item of items) {
    const projectId = roots.get(item.workspacePath);
    if (!projectId || item.workspaceIdentity?.trim() || item.remoteSessionId ||
        item.sourceAvailability === "offline" || known.has(key(item))) continue;
    known.add(key(item));
    // timeline 本身已排除归档；置顶/归档只由组织索引提供，已登记的行在 known 中。
    tasks.push({...item, projectId, hostId: "local", archived: false, pinned: false});
  }
  return {...tree, tasks};
}

export async function projectHistoryTree(
  directory: ProjectTree, root: string, saved: ReadonlyMap<string, Summary>,
  sessions: ReadonlyMap<string, Session>, readHost?: Call,
): Promise<ProjectTree> {
  const tree = readHost ? await includeLocalProjectHistory(directory, root, readHost) : directory;
  const project = tree.projects.find(item =>
    item.hostId === "local" && item.roots.some(dir => dir.rootPath === root));
  const here = (item: {hostId: string; workspacePath: string; workspaceIdentity?: string}) =>
    item.hostId === "local" && item.workspacePath === root && !item.workspaceIdentity?.trim();
  const tasks = new Map(tree.tasks.filter(here).map(item => [item.taskId, item]));
  const deleted = new Set(tree.deletedTasks?.filter(here).map(item => item.taskId));
  for (const id of new Set([...saved.keys(), ...sessions.keys()])) {
    const meta = saved.get(id);
    if (meta?.deleted || deleted.has(id)) {
      tasks.delete(id);
      continue;
    }
    const turns = sessions.get(id)?.turns;
    const first = turns?.[0], last = turns?.at(-1);
    if (!first && !meta) continue;
    // 目录刷新可能先于历史缓存。使用最新的组织事实，避免上一分区的旧副本撤回改名或归档。
    const indexed = tasks.get(id);
    tasks.set(id, {
      taskId: id, traceId: id, hostId: "local", workspacePath: root, projectId: project?.id ?? null,
      title: meta?.title ?? first?.workflowStep?.name ?? first?.text.slice(0, 80) ?? id,
      mode: "default", createdAt: meta?.createdAt ?? first!.started,
      archived: !!meta?.archived, pinned: !!meta?.pinned, unreadAt: meta?.unreadAt,
      ...indexed,
      ...(last ? {model: last.model, thoughtLevel: last.effort} : {}),
      updatedAt: Math.max(indexed?.updatedAt ?? 0, last?.ended ?? last?.started ?? meta!.updatedAt),
    });
  }
  return {...tree, tasks: [...tree.tasks.filter(item => !here(item)), ...tasks.values()]
    .sort((a,b) => b.updatedAt - a.updatedAt)};
}

export function createNatsumProjects(call: Call, changed: () => void): IProjectService {
  const invoke = <T>(method: string, args: unknown[] = []) => call<T>("gloom", {service:"project", method, args});
  const mutate = async <T>(method: string, args: unknown[]): Promise<T> => {
    const value = await invoke<T>(method, args);
    changed();
    return value;
  };
  // 原因：原适配器只实现三个只读方法，完整项目菜单随后调用缺失的 CRUD 方法。
  return {
    readDirectory: params => invoke("readDirectory", params ? [params] : []),
    readProjects: params => invoke("readProjects", params ? [params] : []),
    readTree: params => invoke<ProjectTree>("readTree", params ? [params] : []),
    saveProject: input => mutate("saveProject", [input]),
    deleteProject: (id, hostId) => mutate("deleteProject", [id, hostId]),
    restoreProject: (id, hostId) => mutate("restoreProject", [id, hostId]),
    moveTask: input => mutate("moveTask", [input]),
    reorderProjects: (ids, hostId) => mutate("reorderProjects", [ids, hostId]),
    prepareSession: params => invoke("prepareSession", params ? [params] : []),
    resolveSessionDirectories: (task, hostId) => invoke("resolveSessionDirectories", [task, hostId]),
    measureProjectData: (ids,hostId) => invoke("measureProjectData",[ids,hostId]),
    // 普通移除仍只软删登记；这个独立入口保留原 owner 的软删前提与用户确认。
    deleteProjectData: (id,hostId) => mutate("deleteProjectData",[id,hostId]),
  };
}
