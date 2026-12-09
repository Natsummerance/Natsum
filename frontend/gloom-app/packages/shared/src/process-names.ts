const GLOOM_PROCESS_PREFIX = "gloom";
const MAX_PROCESS_NAME_SEGMENT_LENGTH = 24;

function sanitizeProcessNameSegment(value: string | null | undefined): string | null {
  if (!value) {
    return null;
  }

  const normalized = value
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
  if (!normalized) {
    return null;
  }

  return normalized.slice(0, MAX_PROCESS_NAME_SEGMENT_LENGTH);
}

function joinGloomProcessName(...segments: Array<string | null | undefined>): string {
  const sanitizedSegments = segments
    .map((segment) => sanitizeProcessNameSegment(segment))
    .filter((segment): segment is string => Boolean(segment));
  return [GLOOM_PROCESS_PREFIX, ...sanitizedSegments].join("-");
}

function pickWorkspaceTag(workspacePath: string | null | undefined): string | undefined {
  const trimmedPath = workspacePath?.trim();
  if (!trimmedPath) {
    return undefined;
  }

  const parts = trimmedPath.split(/[\\/]+/).filter(Boolean);
  return parts.at(-1) ?? trimmedPath;
}

export function formatGloomMainProcessName(): string {
  return joinGloomProcessName("main");
}

export function formatGloomGpuProcessName(): string {
  return joinGloomProcessName("gpu");
}

export function formatGloomHostProcessName(label?: string): string {
  return joinGloomProcessName("host", label);
}

export function formatGloomRendererProcessName(windowTitle?: string): string {
  const normalizedTitle = windowTitle?.trim();
  if (!normalizedTitle || normalizedTitle === "Gloom") {
    return joinGloomProcessName("renderer", "main");
  }

  if (normalizedTitle === "Resource Manager") {
    return joinGloomProcessName("renderer", "resource-manager");
  }

  const remoteWindowPrefix = "Gloom - ";
  if (normalizedTitle.startsWith(remoteWindowPrefix)) {
    return joinGloomProcessName(
      "renderer",
      "remote",
      normalizedTitle.slice(remoteWindowPrefix.length),
    );
  }

  return joinGloomProcessName("renderer", normalizedTitle);
}

export function formatGloomAgentProcessName(provider: string, workspacePath?: string): string {
  return joinGloomProcessName("agent", provider, pickWorkspaceTag(workspacePath));
}

export function formatGloomUtilityProcessName(name?: string, type = "utility"): string {
  return joinGloomProcessName(type, name);
}
