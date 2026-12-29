import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowLeft,
  Check,
  ChevronDown,
  Ellipsis,
  FilePlus2,
  FolderPlus,
  Globe,
  LoaderCircle,
  NotebookPen,
  Pencil,
  Plus,
  Settings2,
  Trash2,
  X,
} from "lucide-react";
import { Button } from "../../../ui/src/components/ui/button.js";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "../../../ui/src/components/ui/dialog.js";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "../../../ui/src/components/ui/dropdown-menu.js";
import { TooltipProvider } from "../../../ui/src/components/ui/tooltip.js";
import { Input } from "../../../ui/src/components/ui/input.js";
import { Textarea } from "../../../ui/src/components/ui/textarea.js";
import type { KnowledgeScope } from "./contract.js";
import { startUpload, watchUploads, type Transfer } from "./uploads.js";
import {
  accept,
  busyJob,
  indexing,
  client,
  message,
  type Matches,
  uploadError,
  type UploadIssue,
  type SearchState,
  type Shelf,
  type Source,
} from "./client.js";
import { ErrorLine, IconButton } from "./controls.js";
import { EngineSettings } from "./Engines.js";
import { OnionReader, Reader, type Location } from "./Reader.js";
import { Research } from "./Research.js";
import { chapter, Sources, Tasks } from "./Sources.js";

type View =
  | { page: "library" | "engines" | "create" | "rename" | "note" }
  | { page: "reader"; at: Location }
  | { page: "onion"; url: string }
  | { page: "web"; url?: string }
  | { page: "remove"; source?: Source };
const labels = {
  onion: "Tor",
  library: "知识库",
  engines: "检索设置",
  create: "新建知识库",
  rename: "重命名",
  note: "笔记",
  reader: "原文",
  web: "联网收集",
  remove: "移除来源",
};
const blank = { query: "", mode: "auto" };
type Draft = typeof blank & { results?: Matches; search?: SearchState };

// Keep edits in memory when this book changes. Discard all references into
// the old source revision, including cached follow-up results.
function refreshDraft({ query, mode, search }: Draft): Draft {
  return {
    query,
    mode,
    search: search && {
      draft: search.draft,
      editing: search.editing,
      range: search.range,
      rangeEditing: search.rangeEditing,
      start: search.start,
      end: search.end,
      sourcePosition: search.sourcePosition,
    },
  };
}

function changedSources(before: Shelf, next: Shelf) {
  if (
    before.sources.length !== next.sources.length ||
    before.sources.some(
      (s, i) => s.id !== next.sources[i]?.id || s.added !== next.sources[i]?.added,
    )
  )
    return true;
  const bound = (s: Shelf) => (s.selection?.book === s.book ? s.selection?.sources : undefined);
  const previous = bound(before) ?? [];
  const current = bound(next) ?? [];
  return previous.length !== current.length || previous.some((id, i) => id !== current[i]);
}

interface Props {
  scope: KnowledgeScope;
  initialCid?: string;
  onion?: string;
  close: () => void;
  onSelect: (selected: boolean) => void;
}

export function KnowledgeDesk({ scope, initialCid, close, onion, onSelect }: Props) {
  const { workspace, sessionId } = scope;
  const call = useMemo(() => client({ workspace, sessionId }), [workspace, sessionId]);
  const [view, show] = useState<View>(
    onion
      ? { page: "onion", url: onion }
      : initialCid
        ? { page: "reader", at: { cid: initialCid } }
        : { page: "library" },
  );
  const [shelf, setShelf] = useState<Shelf>();
  const [selected, setSelected] = useState<{
    book: string;
    ids: string[] | null;
  }>();
  const [draft, setDraft] = useState<Draft>(blank);
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [issue, fail] = useState<string | UploadIssue>("");
  const problem = typeof issue === "string" ? issue : uploadError(issue, shelf);
  const [saving, save] = useState(false);
  const [transfer, report] = useState<Transfer>();
  const request = useRef<AbortController | null>(null);
  const activeSearch = useRef<AbortController | null>(null);
  const observedCollection = useRef(scope.collectionRevision);
  const loaded = useRef<Shelf | null>(null);
  const replacement = useRef<string | undefined>(undefined);
  const files = useRef<HTMLInputElement>(null);
  const folder = useRef<HTMLInputElement>(null);
  const book = shelf?.book;
  const progress = transfer?.book === book ? transfer : undefined;
  const current = shelf?.books.find((which) => which.id === book);
  const sourceIds = shelf?.sources.map((s) => s.id) ?? [];
  const bound = !!book && shelf?.selection?.book === book;
  const saved = bound && shelf?.selection?.sources.length ? shelf.selection.sources : null;
  const selection = (selected?.book === book && selected ? selected.ids : saved) ?? sourceIds;
  // An explicit removal in the editor must survive background shelf refreshes.
  const preset = bound ? shelf?.selection : undefined;
  const search =
    draft.search ??
    (preset && (preset.start != null || preset.end != null)
      ? {
          range: true,
          rangeEditing: false,
          start: preset.start?.toString(),
          end: preset.end?.toString(),
        }
      : undefined);
  const available = new Set(sourceIds);
  const ids = selection.filter((id) => available.has(id));

  // A search can resolve after a background import. Invalidate it before
  // clearing results so it cannot restore old citations or follow-up history.
  const invalidate = useCallback(() => {
    activeSearch.current?.abort();
    setDraft(refreshDraft);
  }, []);
  const load = useCallback(
    async (id?: string) => {
      request.current?.abort();
      const token = new AbortController();
      request.current = token;
      try {
        const next = await call("list", { book: id }, token.signal);
        if (token.signal.aborted) return;
        const before = loaded.current;
        if (before?.book !== next.book) {
          activeSearch.current?.abort();
          setSelected(undefined);
          setDraft(blank);
        } else if (before && changedSources(before, next)) {
          invalidate();
        }
        loaded.current = next;
        setShelf(next);
      } catch (e) {
        if (!token.signal.aborted) fail(message(e));
      }
    },
    [call, invalidate],
  );
  useEffect(() => {
    void load();
    return () => {
      request.current?.abort();
    };
  }, [load]);
  useEffect(() => {
    if (!book) return;
    return watchUploads(book, (next, finished, error) => {
      report(next);
      if (error) fail(error);
      if (finished) {
        invalidate();
        void load(book);
      }
    });
  }, [book, load, invalidate]);
  useEffect(() => {
    const revision = scope.collectionRevision;
    if (!revision || revision === observedCollection.current || saving || view.page !== "library")
      return;
    observedCollection.current = revision;
    // Keep an explicitly browsed book open and refresh the session selection.
    void load(book && !bound ? book : undefined);
  }, [scope.collectionRevision, saving, view.page, load, book, bound]);
  useEffect(() => {
    if (!shelf?.book || view.page !== "library" || saving || progress) return;
    const working = shelf.jobs.some(busyJob);
    const needsIndex = shelf.encoder && shelf.sources.some(indexing);
    if (!working && !needsIndex) return;
    const interval = working ? 800 : shelf.indexStatus === "deferred" ? 12000 : 2400;
    const timer = window.setTimeout(() => void load(shelf.book), interval);
    return () => window.clearTimeout(timer);
  }, [shelf, view.page, saving, progress, load]);

  const back = () => {
    show({ page: "library" });
    setTitle("");
    setBody("");
    fail("");
  };
  const choose = (id?: string) => {
    back();
    void load(id);
  };
  const act = async (task: () => Promise<void>) => {
    if (saving) return;
    save(true);
    fail("");
    try {
      await task();
    } catch (e) {
      fail(message(e));
    } finally {
      save(false);
    }
  };
  const commit = async () => {
    if (view.page === "create" || view.page === "rename") {
      const result = await call(view.page, { book, name: title.trim() });
      choose(result.id);
    } else if (view.page === "note") {
      await call("note", { book, name: title.trim(), text: body });
      invalidate();
      back();
      await load(book);
    } else if (view.page === "remove") {
      if (view.source) {
        await call("removeSource", { book, source: view.source.id });
        if (bound && saved?.length === 1 && saved[0] === view.source.id) onSelect(false);
        choose(book);
      } else {
        await call("removeBook", { book });
        if (bound) onSelect(false);
        choose();
      }
    }
  };
  const bind = async (unset = false) => {
    if (!unset && ids.length !== sourceIds.length && ids.length > 4096)
      throw new Error("请全选或缩减到 4096 份以内");
    const start = unset ? undefined : chapter(search?.start);
    const end = unset ? undefined : chapter(search?.end);
    if (start != null && end != null && start > end) throw new Error("起始章不能晚于结束章");
    const selection = await call(
      "bind",
      unset
        ? {}
        : {
            book,
            sources: ids.length === sourceIds.length ? [] : ids,
            start,
            end,
          },
    );
    onSelect(!!selection);
    close();
  };
  const importFiles = async (input: HTMLInputElement) => {
    if (!book) return;
    const replace = replacement.current;
    replacement.current = undefined;
    const picked = Array.from(input.files ?? []);
    input.value = "";
    const allowed = accept.split(",");
    const batch = picked.filter(
      (item) =>
        allowed.some((ext) => item.name.toLowerCase().endsWith(ext)) &&
        !item.webkitRelativePath
          .split("/")
          .some((part) => /^(?:\.|(?:node_modules|appdata|library|__pycache__)$)/i.test(part)),
    );
    if (!batch.length || (replace && batch.length !== 1)) throw new Error("请选择可导入的文档");
    startUpload(call, book, batch, replace);
  };
  const replace = (source: Source) => {
    if (/^https?:\/\//.test(source.origin)) {
      void act(async () => {
        await call(source.kind === "browser" ? "browserImport" : "refresh", {
          book,
          source: source.id,
        });
        invalidate();
        await load(book);
      });
    } else {
      replacement.current = source.id;
      files.current?.click();
    }
  };
  const toggle = (id?: string) => {
    if (!book) return;
    const values = id
      ? ids.includes(id)
        ? ids.filter((item) => item !== id)
        : [...ids, id]
      : ids.length === sourceIds.length
        ? []
        : sourceIds;
    setSelected({
      book,
      ids: values.length === sourceIds.length ? null : values,
    });
  };
  const home = view.page === "library";
  const editor = view.page === "create" || view.page === "rename" || view.page === "note";
  const dialog = useRef<HTMLDivElement>(null);
  const wide = (home && book) || ["reader", "note", "web", "onion"].includes(view.page);
  const addSources = (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          variant="secondary"
          data-testid="knowledge-add"
          aria-label="添加来源"
          disabled={saving || !!progress}
        >
          <Plus />
          <span className={sourceIds.length ? "max-[440px]:sr-only" : undefined}>添加来源</span>
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="min-w-40">
        <DropdownMenuItem
          onSelect={() => {
            replacement.current = undefined;
            files.current?.click();
          }}
        >
          <FilePlus2 />
          导入文件
        </DropdownMenuItem>
        <DropdownMenuItem
          onSelect={() => {
            replacement.current = undefined;
            folder.current?.click();
          }}
        >
          <FolderPlus />
          导入文件夹
        </DropdownMenuItem>
        <DropdownMenuItem onSelect={() => show({ page: "web" })}>
          <Globe />
          联网收集
        </DropdownMenuItem>
        <DropdownMenuItem onSelect={() => show({ page: "note" })}>
          <NotebookPen />
          新建笔记
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
  return (
    <TooltipProvider>
      <Dialog
        open
        onOpenChange={(next) => {
          if (!next && !saving) close();
        }}
      >
        <DialogContent
          ref={dialog}
          tabIndex={-1}
          onOpenAutoFocus={(e) => {
            e.preventDefault();
            dialog.current?.focus();
          }}
          data-testid="knowledge-dialog"
          className={
            "flex w-[calc(100vw-2rem)] max-h-[min(46rem,calc(100dvh-2rem))] flex-col gap-4 overflow-hidden sm:gap-5 sm:p-6 sm:[&>[data-slot=dialog-close]]:right-6 sm:[&>[data-slot=dialog-close]]:top-7 [@media(max-height:470px)]:gap-2 [@media(max-height:470px)]:py-3 [@media(max-height:470px)]:[&>[data-slot=dialog-close]]:top-4 [&>[role=alert]]:max-h-[12dvh] [&>[role=alert]]:overflow-y-auto " +
            (wide ? "max-w-[44rem]" : "max-w-lg")
          }
        >
          <div className="flex min-h-7 shrink-0 items-center gap-1 pr-8">
            {!home && (
              <IconButton
                label="返回"
                testId="back"
                disabled={saving}
                act={() => {
                  back();
                  if (view.page === "engines") void load(book);
                }}
              >
                <ArrowLeft />
              </IconButton>
            )}
            <DialogTitle
              className={home && book ? "sr-only" : "min-w-0 flex-1 truncate font-medium"}
            >
              {view.page === "remove" && !view.source ? "删除知识库" : labels[view.page]}
            </DialogTitle>
            <DialogDescription className="sr-only">本机知识库</DialogDescription>
            {home && current && (
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <Button
                    size="lg"
                    variant="ghost"
                    className="-ml-1 min-w-0 max-w-full shrink px-1 text-ui-lg"
                    title={current.name}
                    disabled={saving}
                  >
                    <span className="truncate font-medium">{current.name}</span>
                    <ChevronDown className="size-3.5 text-foreground-subtle" />
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="start" className="max-h-64 overflow-y-auto">
                  {shelf?.books.map((b) => (
                    <DropdownMenuItem key={b.id} onSelect={() => choose(b.id)}>
                      <span className="max-w-52 flex-1 truncate">{b.name}</span>
                      {b.id === book && <Check />}
                    </DropdownMenuItem>
                  ))}
                  <DropdownMenuSeparator />
                  <DropdownMenuItem
                    data-testid="knowledge-create"
                    onSelect={() => show({ page: "create" })}
                  >
                    <Plus />
                    新建知识库
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>
            )}
            {home && (
              <div className="ml-auto flex shrink-0 items-center gap-1">
                {book && !!sourceIds.length && !search?.editing && addSources}
                <IconButton
                  label="检索设置"
                  testId="settings"
                  disabled={saving}
                  act={() => show({ page: "engines" })}
                >
                  <Settings2 />
                </IconButton>
                {book && (
                  <DropdownMenu>
                    <DropdownMenuTrigger asChild>
                      <Button
                        variant="ghost"
                        size="icon"
                        aria-label="管理知识库"
                        className="text-foreground-subtle"
                      >
                        <Ellipsis />
                      </Button>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="end">
                      <DropdownMenuItem
                        onSelect={() => {
                          setTitle(current?.name ?? "");
                          show({ page: "rename" });
                        }}
                      >
                        <Pencil />
                        重命名
                      </DropdownMenuItem>
                      <DropdownMenuItem onSelect={() => show({ page: "remove" })}>
                        <Trash2 />
                        删除知识库
                      </DropdownMenuItem>
                    </DropdownMenuContent>
                  </DropdownMenu>
                )}
              </div>
            )}
          </div>
          <ErrorLine text={problem} />
          {editor && (
            <form
              className="flex min-h-0 flex-col gap-3"
              onSubmit={(e) => {
                e.preventDefault();
                void act(commit);
              }}
            >
              <Input
                autoFocus
                maxLength={200}
                className="shrink-0"
                value={title}
                data-testid="knowledge-title"
                aria-label="名称"
                placeholder={view.page === "note" ? "标题" : "知识库名称"}
                onFocus={(event) => event.target.select()}
                onChange={(e) => setTitle(e.target.value)}
              />
              {view.page === "note" && (
                <Textarea
                  className="min-h-12 resize-y overflow-y-auto [@media(min-height:470px)]:min-h-36"
                  rows={8}
                  placeholder="写下笔记"
                  aria-label="正文"
                  value={body}
                  onChange={(e) => setBody(e.target.value)}
                />
              )}
              <div className="flex shrink-0 justify-end gap-2">
                {view.page === "note" && scope.lastAnswer && (
                  <Button
                    type="button"
                    variant="ghost"
                    disabled={!!body}
                    onClick={() => setBody(scope.lastAnswer?.() ?? "")}
                  >
                    引用上条回答
                  </Button>
                )}
                <Button
                  type="submit"
                  disabled={saving || !title.trim() || (view.page === "note" && !body.trim())}
                >
                  {view.page === "create" ? "创建" : "保存"}
                </Button>
              </div>
            </form>
          )}
          {view.page === "remove" && (
            <>
              <p
                className="max-h-[3lh] min-h-0 overflow-y-auto overscroll-contain select-text [overflow-wrap:anywhere]"
                title={view.source?.title ?? current?.name}
              >
                {view.source?.title ?? current?.name}
              </p>
              <div className="flex shrink-0 items-center justify-end gap-2">
                {!view.source && !!current?.sources && (
                  <span className="mr-auto text-ui-sm text-foreground-subtle">
                    {current.sources} 个来源
                  </span>
                )}
                <Button variant="ghost" disabled={saving} onClick={back}>
                  取消
                </Button>
                <Button variant="destructive" disabled={saving} onClick={() => void act(commit)}>
                  {view.source ? "移除" : "删除"}
                </Button>
              </div>
            </>
          )}
          {view.page === "onion" && (
            <OnionReader call={call} url={view.url} settings={() => show({ page: "engines" })} />
          )}
          {view.page === "reader" && <Reader call={call} initial={view.at} />}
          {view.page === "engines" && <EngineSettings call={call} />}
          {view.page === "web" && book && (
            <Research
              call={call}
              book={book}
              initial={view.url}
              done={() => {
                invalidate();
                back();
                void load(book);
              }}
            />
          )}
          {home &&
            (!shelf ? (
              !problem && <LoaderCircle className="size-4 animate-spin" />
            ) : !book ? (
              <div className="flex justify-center py-8">
                <Button data-testid="knowledge-create" onClick={() => show({ page: "create" })}>
                  <Plus />
                  新建知识库
                </Button>
              </div>
            ) : (
              <>
                <input
                  ref={files}
                  data-testid="knowledge-files"
                  className="hidden"
                  type="file"
                  multiple
                  accept={accept}
                  onChange={(e) => {
                    const input = e.currentTarget;
                    void act(() => importFiles(input));
                  }}
                />
                <input
                  ref={folder}
                  className="hidden"
                  type="file"
                  multiple
                  {...{ webkitdirectory: "" }}
                  onChange={(e) => {
                    const input = e.currentTarget;
                    void act(() => importFiles(input));
                  }}
                />
                {!sourceIds.length && !progress && !shelf.jobs.some(busyJob) && (
                  <div className="flex justify-center py-10">{addSources}</div>
                )}
                {progress && (
                  <div className="flex items-center gap-2 text-ui-sm">
                    <LoaderCircle className="size-3.5 animate-spin" />
                    <span className="flex-1 truncate">{progress.label}</span>
                    <IconButton label="取消上传" act={progress.stop}>
                      <X />
                    </IconButton>
                  </div>
                )}
                <Tasks
                  items={
                    progress ? shelf.jobs.filter((job) => !progress.jobs.has(job.id)) : shelf.jobs
                  }
                  act={(op, job) =>
                    void act(async () => {
                      await call(op, { job });
                      await load(book);
                    })
                  }
                  directory={(url) => show({ page: "web", url })}
                />
                <Sources
                  key={book}
                  shelf={shelf}
                  call={call}
                  running={activeSearch}
                  selection={ids}
                  toggle={toggle}
                  read={(at) => show({ page: "reader", at })}
                  view={{
                    ...draft,
                    search,
                    update: (query, mode, results, search) =>
                      setDraft({ query, mode, results, search }),
                  }}
                  replace={replace}
                  remove={(source) => show({ page: "remove", source })}
                />

                {!search?.editing && (bound || !!sourceIds.length) && (
                  <div className="flex shrink-0 items-center justify-end gap-2">
                    {bound && (
                      <Button
                        variant="ghost"
                        disabled={saving}
                        onClick={() => void act(() => bind(true))}
                      >
                        停止引用
                      </Button>
                    )}
                    <Button
                      data-testid="knowledge-use"
                      disabled={saving || !ids.length}
                      onClick={() => void act(() => bind())}
                    >
                      用于对话
                    </Button>
                  </div>
                )}
              </>
            ))}
        </DialogContent>
      </Dialog>
    </TooltipProvider>
  );
}
