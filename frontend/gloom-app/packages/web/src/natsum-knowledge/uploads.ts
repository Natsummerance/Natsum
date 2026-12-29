import { cancelUpload, message, uploadBatch, type Client, type UploadIssue } from "./client.js";

export interface Transfer {
  book: string;
  label: string;
  jobs: Set<string>;
  stop: () => void;
}

// A file picker grants access to File objects in this renderer. Keep them
// across dialog closes, never persist handles or resend them on an app restart.
const active = new Map<string, Transfer>();
type Failure = string | UploadIssue;
const errors = new Map<string, Failure>();
type Listener = (transfer: Transfer | undefined, finished: boolean, error?: Failure) => void;
const observers = new Map<string, Set<Listener>>();

export function watchUploads(book: string, notify: Listener) {
  const watchers = observers.get(book) ?? new Set<Listener>();
  observers.set(book, watchers);
  watchers.add(notify);
  notify(active.get(book), false, errors.get(book));
  errors.delete(book);
  return () => {
    watchers.delete(notify);
    if (!watchers.size) observers.delete(book);
  };
}

export function startUpload(call: Client, book: string, files: File[], replace?: string) {
  if (active.has(book)) throw new Error("正在导入");
  const controller = new AbortController();
  const jobs = new Set<string>();
  const stop = () => controller.abort(cancelUpload);
  function report(label: string) {
    const transfer = { book, label, jobs, stop };
    active.set(book, transfer);
    observers.get(book)?.forEach((listener) => listener(transfer, false));
  }
  function complete(error?: Failure) {
    active.delete(book);
    const watchers = observers.get(book);
    if (!watchers?.size && error) {
      errors.set(book, error);
      if (errors.size > 20) errors.delete(errors.keys().next().value!);
    }
    watchers?.forEach((listener) => listener(undefined, true, error));
  }
  void uploadBatch(call, book, files, controller.signal, report, replace, jobs)
    .catch(message)
    .then(complete);
}
