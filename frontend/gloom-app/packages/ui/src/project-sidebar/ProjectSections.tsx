import { useContext, type ReactNode } from "react";
import { ProjectTaskListContext } from "@/project-sidebar/ProjectTaskListContext.js";
import { SortableProjects } from "@/project-sidebar/SortableProjects.js";
import type {
  ProjectSidebarProps,
  ProjectTree,
  RemoteProjectDirectory,
  VirtualProject,
} from "@/project-sidebar/contract.js";
import { selectProjectRows } from "@/project-sidebar/view.js";
import { ProjectTaskRows } from "@/project-sidebar/ProjectTaskRows.js";
import { PurposeSections } from "@/project-sidebar/PurposeSections.js";
export function ProjectSections({
  recentSessions,
  tree,
  projects,
  directory,
  renderProject,
  onSelect,
  refresh,
  onCreate,
  onAddProject,
  hasExpandedProjects,
  canToggleProjects,
  onToggleProjects,
  onReorder,
  loading,
}: {
  recentSessions: boolean;
  tree: ProjectTree;
  projects: VirtualProject[];
  directory: RemoteProjectDirectory;
  renderProject(project: VirtualProject): ReactNode;
  onSelect: ProjectSidebarProps["onSelectTask"];
  refresh(): Promise<void>;
  onCreate(): void;
  onAddProject(): void;
  hasExpandedProjects: boolean;
  canToggleProjects: boolean;
  onToggleProjects(): void;
  onReorder(active: string, over: string): void;
  loading: boolean;
}) {
  const foreignHosts = new Set(directory.hosts.map((host) => host.id));
  const reveal = useContext(ProjectTaskListContext).revealTask;
  const revealSection =
    reveal && !reveal.pinned
      ? reveal.projectId
        ? projects.some(
            (project) =>
              project.id === reveal.projectId &&
              project.hostId === reveal.hostId &&
              !project.pinned,
          )
          ? "projects"
          : undefined
        : "conversations"
      : undefined;
  // 原“任务”只取未分配项目的会话，导致已关联项目的本机历史全部缺席。
  const localTasks = selectProjectRows(
    tree,
    recentSessions ? { kind: "recent" } : { kind: "project", projectId: null },
  ).filter(
    (task) => task.hostId === "local" && !foreignHosts.has(task.hostId),
  );
  return (
    <PurposeSections
      recentSessions={recentSessions}
      revealSection={revealSection}
      onAdd={onAddProject}
      hasExpandedProjects={hasExpandedProjects}
      canToggleProjects={canToggleProjects}
      onToggleProjects={onToggleProjects}
      onCreate={onCreate}
      projects={
        <SortableProjects
          projects={projects.filter((project) => !project.pinned)}
          renderProject={renderProject}
          onReorder={onReorder}
        />
      }
      tasks={
        // 原因：任务分区遗漏项目内列表的左侧留白，导致整行背景和文字贴左；统一内缩 8px。
        <div className={recentSessions ? "px-2" : "pl-2"}>
          <ProjectTaskRows
            kind={recentSessions ? "recent" : "project"}
            tasks={localTasks}
            onSelect={onSelect}
            refresh={refresh}
            showEmptyState={!loading}
          />
        </div>
      }
    />
  );
}
