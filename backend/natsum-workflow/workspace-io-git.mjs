// Gloom workflow-git-world-read.ts. Original status/log parsers, selected by esbuild.
// original:workflow-git-world-read.ts
import { WorkflowError } from "./vendor/dynamic-workflow/dist/index.js";
function nulSegments(stdout) {
  return stdout.split("\0").filter((segment) => segment.length > 0);
}
function stripWorkspacePrefix(prefix, path) {
  if (prefix.length === 0) return path;
  if (path.startsWith(prefix)) return path.slice(prefix.length);
  throw new WorkflowError(
    "DriverError",
    `git reported path '${path}' outside the workspace prefix '${prefix}'. The pathspec should have scoped the read to the workspace, so the scoping is broken; report this as a bug.`
  );
}
function parseGitStatusPorcelainV2(stdout, prefix = "") {
  const staged = [];
  const unstaged = [];
  const untracked = [];
  let branch;
  const segments = nulSegments(stdout);
  for (let index = 0; index < segments.length; index += 1) {
    const segment = segments[index];
    if (segment.startsWith("# branch.head ")) {
      const head = segment.slice("# branch.head ".length);
      if (head !== "(detached)") branch = head;
      continue;
    }
    if (segment.startsWith("#")) continue;
    const kind = segment[0];
    if (kind === "1" || kind === "2") {
      const xy = segment.split(" ")[1] ?? "..";
      const path = fieldTail(segment, kind === "1" ? 8 : 9);
      if (kind === "2") index += 1;
      if (path.length === 0) continue;
      const relative = stripWorkspacePrefix(prefix, path);
      if (xy[0] !== void 0 && xy[0] !== ".") staged.push(relative);
      if (xy[1] !== void 0 && xy[1] !== ".") unstaged.push(relative);
      continue;
    }
    if (kind === "u") {
      const path = fieldTail(segment, 10);
      if (path.length > 0) unstaged.push(stripWorkspacePrefix(prefix, path));
      continue;
    }
    if (kind === "?") {
      const path = fieldTail(segment, 1);
      if (path.length > 0) untracked.push(stripWorkspacePrefix(prefix, path));
    }
  }
  const clean = staged.length === 0 && unstaged.length === 0 && untracked.length === 0;
  return {
    ...branch === void 0 ? {} : { branch },
    clean,
    staged: sortedUnique(staged),
    unstaged: sortedUnique(unstaged),
    untracked: sortedUnique(untracked)
  };
}
function parseGitLog(stdout) {
  const commits = [];
  for (const raw of stdout.split("\n")) {
    const record = raw.endsWith("\r") ? raw.slice(0, -1) : raw;
    if (record.length === 0) continue;
    const fields = record.split("\0");
    if (fields.length !== 4) {
      throw new WorkflowError(
        "DriverError",
        `world-read git-log: cannot parse the output; a record should have 4 NUL-separated fields, got ${fields.length}. Retry, and report this as a bug if it persists.`
      );
    }
    commits.push({
      hash: fields[0],
      subject: fields[1],
      author: fields[2],
      date: fields[3]
    });
  }
  return commits;
}
function fieldTail(line, index) {
  let at = 0;
  for (let i = 0; i < index; i += 1) {
    const next = line.indexOf(" ", at);
    if (next === -1) return "";
    at = next + 1;
  }
  return line.slice(at);
}
function sortedUnique(values) {
  return [...new Set(values)].sort((a, b) => a < b ? -1 : a > b ? 1 : 0);
}
export {
  parseGitLog,
  parseGitStatusPorcelainV2
};
