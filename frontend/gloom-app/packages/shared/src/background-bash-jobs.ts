import {
  collectVisibleGloomBackgroundTaskControlItems,
  getGloomBackgroundTaskControlItemElapsedMs,
  isActiveGloomBackgroundTaskControlItem,
  parseGloomBackgroundTaskControlItems,
  type GloomBackgroundTaskControlItem,
  type GloomBackgroundTaskControlStatus,
} from "./background-task-controls.js";

export type GloomBackgroundBashJobStatus = GloomBackgroundTaskControlStatus;
export type GloomBackgroundBashJob = GloomBackgroundTaskControlItem & {
  taskKind: "bash";
};

export function parseGloomBackgroundBashJobs(value: unknown): GloomBackgroundBashJob[] {
  return parseGloomBackgroundTaskControlItems(value).filter(isBackgroundBashJob);
}

export function isActiveGloomBackgroundBashJob(job: GloomBackgroundBashJob): boolean {
  return isActiveGloomBackgroundTaskControlItem(job);
}

export function getGloomBackgroundBashJobElapsedMs(
  job: GloomBackgroundBashJob,
  now = Date.now(),
): number {
  return getGloomBackgroundTaskControlItemElapsedMs(job, now);
}

export function collectVisibleGloomBackgroundBashJobs(
  jobs: readonly GloomBackgroundBashJob[],
  now = Date.now(),
  thresholdMs = 30_000,
): Array<GloomBackgroundBashJob & { elapsedMs: number }> {
  return collectVisibleGloomBackgroundTaskControlItems(jobs, now, thresholdMs) as Array<
    GloomBackgroundBashJob & { elapsedMs: number }
  >;
}

function isBackgroundBashJob(job: GloomBackgroundTaskControlItem): job is GloomBackgroundBashJob {
  return job.taskKind === "bash";
}
