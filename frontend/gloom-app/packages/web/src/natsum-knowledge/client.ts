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
}
export interface Passage {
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
export interface Matches {
  style?: {
    sampledPassages: number;
    medianSentenceChars: number;
    quotedCharShare: number;
  };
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
  cancel: Job;
  beginUpload: { upload: string };
  appendUpload: { offset: number };
  endUpload: { job: string };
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
  ".txt,.md,.markdown,.mdx,.rst,.text,.log,.csv,.tsv,.json,.jsonl,.html,.htm,.xhtml,.epub,.docx,.pdf,.srt,.vtt,.tex,.org,.xml,.odt,.pptx";
export const busyJob = (j: Job) => j.state === "waiting" || j.state === "running";

function encoded(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",")[1] ?? "");
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(blob);
  });
}

export async function uploadFile(
  call: Client,
  book: string,
  file: File,
  signal: AbortSignal,
  replace?: string,
) {
  signal.throwIfAborted();
  const { upload } = await call("beginUpload", { book, name: file.name, size: file.size });
  try {
    let offset = 0;
    while (offset < file.size) {
      signal.throwIfAborted();
      const data = await encoded(file.slice(offset, offset + 768 * 1024));
      const reply = await call("appendUpload", { upload, offset, data }, signal);
      if (reply.offset <= offset) throw new Error("未能继续导入");
      offset = reply.offset;
    }
    signal.throwIfAborted();
    return await call("endUpload", { upload, replace });
  } catch (error) {
    await call("abortUpload", { upload }).catch(() => undefined);
    throw error;
  }
}
