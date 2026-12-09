import type {Root} from "@gloom/ui";
export type NatsumProjectService = NonNullable<Parameters<typeof Root>[0]["services"]["projectService"]>;
type IProjectService = NatsumProjectService;
type ProjectTree = Awaited<ReturnType<IProjectService["readTree"]>>;

type Call = <T>(action: string, params: object) => Promise<T>;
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
