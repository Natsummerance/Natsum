import { requestLocal, serviceError } from "../natsum-workspace.js";
import type { KnowledgeScope } from "./contract.js";

export interface Book {
  id: string;
  name: string;
  sources: number;
  chars: number;
  segments: number;
}
export interface Selection {
  book: string;
  name: string;
  sources: string[];
  start?: number;
  end?: number;
}
export interface Source {
  id: string;
  title: string;
  kind: string;
  origin: string;
  added: number;
  chars: number;
  sections: number;
  segments: number;
  indexed: number;
  sharded?: boolean;
  representativePending?: boolean;
  representativeVectors?: number;
  skippedShards?: number;
  shards?: number;
  bytes?: number;
}
export interface QuoteSpan {
  text: string;
  parts: { cid: string; ref: string; seq: number; start: number; end: number }[];
}
export interface Passage {
  related?: boolean;
  quoteSpan?: QuoteSpan;
  match?: [number, number];
  cid: string;
  book: string;
  seq: number;
  section: number;
  title: string;
  source: string;
  body: string;
  origin: string;
  location: string;
  heading: string;
  ref: string;
  page: number;
}
export interface Job {
  id: string;
  state: string;
  total: number;
  done: number;
  detail: {
    items: { title: string; duplicate?: boolean }[];
    errors: string[];
    progress?: { bytes: number; totalBytes: number; phase?: "checking" | "indexing" };
    directories?: WebItem[];
  };
}
export interface Shelf {
  book?: string;
  books: Book[];
  sources: Source[];
  jobs: Job[];
  selection?: Selection | null;
  indexStatus: string;
  encoder: string | null;
}
export interface WebItem {
  title: string;
  url: string;
  snippet?: string;
}
export interface SearchState {
  draft?: string;
  editing?: boolean;
  range?: boolean;
  rangeEditing?: boolean;
  start?: string;
  end?: string;
  expanded?: Record<string, boolean>;
  scroll?: number;
  focus?: number;
  sourcePosition?: { id: string; visible: number; scroll: number };
  previous?: { query: string; mode: string; results: Matches; search: SearchState };
}
export interface Excerpt {
  related?: boolean;
  ref: string;
  title: string;
  location: string;
  start: number;
  end: number;
  excerpt: string;
  feature?: string;
}
export interface StyleMetrics {
  unit: string;
  medianSentence: number | null;
  medianClause: number | null;
  quotedShare: number | null;
  lexicalDiversity: number | null;
  window: number | null;
}
interface StyleEvidence {
  observations: string[];
  examples: Excerpt[];
  draft?: string[];
}
interface Craft {
  sampledPassages: number;
  stats: StyleMetrics;
  draftStats?: StyleMetrics;
  dimensions: (StyleEvidence & { key: string; label: string })[];
  sequences?: StyleEvidence;
  guidance: string[];
  continuity?: {
    term: string;
    anchors: { sentence: number; start: number; end: number }[];
  }[];
  overlap?: {
    checked: boolean;
    checkedPassages: number;
    matches: (Excerpt & {
      draftStart: number;
      draftEnd: number;
      sourceStart: number;
      sourceEnd: number;
      endEvidence?: Excerpt;
    })[];
  };
}
export interface FollowUp {
  query: string;
  mode: "quote" | "connections";
  kind: "check" | "bridge" | "expand";
  cids: string[];
}
interface Synthesis {
  evidence: (Pick<Passage, "cid" | "ref" | "title" | "location" | "body" | "related"> & {
    start: number;
    end: number;
  })[];
  relations: { kind: string; terms: string[]; cids: string[] }[];
  comparisons: {
    aspect: string;
    cids: string[];
    cells: { cid: string; start: number; end: number; text: string; value?: string }[];
  }[];
  gaps: { kind: string; question: string; cids: string[] }[];
  followUps: FollowUp[];
}
export interface Matches {
  partial?: boolean;
  corpus?: { missing?: boolean; busy?: boolean };
  style?: {
    sampledPassages: number;
    medianSentenceChars: number;
    quotedCharShare: number;
  };
  craft?: Craft;
  synthesis?: Synthesis;
  items: Passage[];
  methods: string[];
  degraded: boolean;
  mode: string;
}
export interface Page {
  items: Passage[];
  focus: number;
}
export interface Chapter {
  cid: string;
  heading: string;
  seq: number;
  page: number;
  segments: number;
}
export type Engine = "auto" | "qwen" | "e5" | "lexical";
export interface Engines {
  platform: string;
  cores: number;
  memory: number;
  disk: number;
  qwen: boolean;
  installed: boolean;
  supported: boolean;
  choice: Engine;
  recommended: Engine;
  stage: string;
  downloaded: number;
  size: number;
  error?: string;
  selected: string | null;
}
export interface TorStatus {
  version: string;
  stage: string;
  error?: string;
  progress: number;
  size: number;
  downloaded: number;
  installed: boolean;
  supported: boolean;
}
interface Replies {
  browser: { enabled: boolean };
  browserImport: Source;
  tor: TorStatus;
  installTor: TorStatus;
  startTor: TorStatus;
  stopTor: TorStatus;
  removeTor: TorStatus;
  onionSearch: { title: string; url: string; body: string; items: WebItem[] };
  list: Shelf;
  create: Book;
  rename: Book;
  selection: Selection | null;
  bind: Selection | null;
  note: Source;
  removeBook: unknown;
  removeSource: unknown;
  search: Matches;
  read: Page;
  outline: Chapter[];
  discover: { items: WebItem[] };
  collect: { job: string };
  refresh: { job: string };
  dismiss: unknown;
  job: Job;
  cancel: Job;
  beginUpload: { upload: string };
  appendUpload: { offset: number };
  endUpload: { job: string; waiting?: false } | { waiting: true };
  abortUpload: unknown;
  engines: Engines;
  setEngine: Engines;
  installEngine: Engines;
  stopInstall: Engines;
  removeEngine: Engines;
}
export type Client = <T extends keyof Replies>(
  op: T,
  args?: object,
  signal?: AbortSignal,
) => Promise<Replies[T]>;

export function client({ workspace, sessionId }: KnowledgeScope): Client {
  return async <T extends keyof Replies>(op: T, args: object = {}, signal?: AbortSignal) => {
    const clock = AbortSignal.timeout(120000);
    const response = await requestLocal(
      "knowledge",
      { ...args, op, sessionId },
      signal ? AbortSignal.any([signal, clock]) : clock,
      workspace,
    );
    const data = await response.json();
    if (!response.ok || !data || !("value" in data))
      throw serviceError(response.status, data?.error);
    return data.value as Replies[T];
  };
}
export function message(error: unknown) {
  return error instanceof Error ? error.message : "暂时无法访问资料";
}
export const accept =
  ".txt,.md,.markdown,.mdx,.rst,.text,.log,.csv,.tsv,.json,.jsonl,.ndjson,.html,.htm,.xhtml,.epub,.docx,.pdf,.srt,.vtt,.tex,.org,.xml,.odt,.pptx";
export const indexing = (s: Source) =>
  s.sharded ? s.representativePending === true : s.segments !== s.indexed;
export const busyJob = (j: Job) => j.state === "waiting" || j.state === "running";

function encoded(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",")[1] ?? "");
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(blob);
  });
}

function pauseImport(signal: AbortSignal, ms: number) {
  signal.throwIfAborted();
  return new Promise<void>((resolve, reject) => {
    const abort = () => {
      window.clearTimeout(timer);
      reject(signal.reason);
    };
    const timer = window.setTimeout(() => {
      signal.removeEventListener("abort", abort);
      resolve();
    }, ms);
    signal.addEventListener("abort", abort, { once: true });
  });
}

export async function uploadFile(
  call: Client,
  book: string,
  file: File,
  signal: AbortSignal,
  replace?: string,
  progress?: (percent: number) => void,
) {
  signal.throwIfAborted();
  const { upload } = await call("beginUpload", { book, name: file.name, size: file.size });
  try {
    let offset = 0;
    let percent = 0;
    while (offset < file.size) {
      signal.throwIfAborted();
      const data = await encoded(file.slice(offset, offset + 768 * 1024));
      const reply = await call("appendUpload", { upload, offset, data }, signal);
      if (reply.offset <= offset) throw new Error("未能继续导入");
      offset = reply.offset;
      const next = Math.floor((100 * offset) / file.size);
      if (next !== percent) progress?.((percent = next));
    }
    // The host keeps the completed file while the shared intake queue is full.
    // Once a handoff starts, await its receipt even if the chooser closes.
    for (let delay = 200; ; delay = Math.min(800, delay * 2)) {
      signal.throwIfAborted();
      const result = await call("endUpload", { upload, replace, waitForSlot: true });
      if (!result.waiting) return result;
      await pauseImport(signal, delay);
    }
  } catch (error) {
    await call("abortUpload", { upload }).catch(() => undefined);
    throw error;
  }
}

export const cancelUpload = Symbol("cancelUpload");

export interface UploadIssue {
  book: string;
  total: number;
  first?: string;
  samples: { id?: string; text: string }[];
}

// Completed jobs have their own dismissible rows. Only surface failures
// that no longer have a visible receipt (including an early file in a
// large batch) or that occurred before a job could be created.
export function uploadError(issue: UploadIssue, shelf?: Shelf) {
  if (shelf?.book !== issue.book) return "";
  const visible = new Set(shelf.jobs.filter((j) => j.detail.errors.length).map((j) => j.id));
  const missing = issue.samples.filter((s) => !s.id || !visible.has(s.id));
  const count = issue.total - issue.samples.length + missing.length;
  if (!count) return "";
  const label = issue.total > issue.samples.length ? issue.first : missing[0]?.text;
  return count === 1 && label ? label : count + " 份未导入" + (label ? " · " + label : "");
}

export async function uploadBatch(
  call: Client,
  book: string,
  files: File[],
  signal: AbortSignal,
  report: (label: string) => void,
  replace?: string,
  jobs = new Set<string>(),
) {
  const pending: { job: string; file: File }[] = [];
  const issue: UploadIssue = { book, total: 0, samples: [] };
  let bytes = 0;
  const failed = (file: File, reason: string, id?: string) => {
    issue.total++;
    const text = reason.startsWith(file.name) ? reason : file.name + " · " + reason;
    issue.first ??= text;
    if (issue.samples.length === 40) issue.samples.shift();
    issue.samples.push({ id, text });
  };
  const settle = async () => {
    // Keep the id until a final receipt arrives. A stop click during
    // polling must include this job as well as the rest of the window.
    const current = pending[0];
    if (!current) return;
    const { job, file } = current;
    for (let delay = 120; ; delay = Math.min(800, delay * 2)) {
      signal.throwIfAborted();
      let receipt: Job;
      try {
        receipt = await call("job", { job }, signal);
      } catch (error) {
        signal.throwIfAborted();
        if (!message(error).includes("导入任务不存在")) throw error;
        failed(file, "无法核对导入结果");
        break;
      }
      if (!busyJob(receipt)) {
        if (receipt.state !== "completed" && receipt.state !== "cancelled")
          failed(file, receipt.detail.errors[0] || "导入失败", job);
        break;
      }
      await pauseImport(signal, delay);
    }
    pending.shift();
    jobs.delete(job);
    bytes -= file.size;
  };
  try {
    for (const [i, file] of files.entries()) {
      while (pending.length && (pending.length >= 8 || bytes + file.size > 64 * 1024 * 1024))
        await settle();
      const label = files.length > 1 ? i + 1 + " / " + files.length : file.name;
      report(label);
      try {
        const { job } = await uploadFile(call, book, file, signal, replace, (percent) => {
          if (file.size >= 8 * 1024 * 1024) report(label + " · " + percent + "%");
        });
        if (files.length > 1 || signal.aborted) {
          pending.push({ job, file });
          jobs.add(job);
          bytes += file.size;
        }
        signal.throwIfAborted();
      } catch (error) {
        signal.throwIfAborted();
        failed(file, message(error));
      }
    }
    while (pending.length) await settle();
  } catch (error) {
    if (!signal.aborted) throw error;
    // Closing the dialog lets submitted work finish. An explicit stop
    // affects only this batch. A finished import is never rolled back.
    if (signal.reason === cancelUpload) {
      await Promise.all(
        pending.map(async ({ job, file }) => {
          try {
            await call("cancel", { job });
          } catch {
            failed(file, "未能取消");
          }
        }),
      );
    }
  }
  return issue.total ? issue : undefined;
}
