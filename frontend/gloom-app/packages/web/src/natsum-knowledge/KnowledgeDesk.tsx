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
  DropdownMenuTrigger,
} from "../../../ui/src/components/ui/dropdown-menu.js";
import { TooltipProvider } from "../../../ui/src/components/ui/tooltip.js";
import { Input } from "../../../ui/src/components/ui/input.js";
import { Textarea } from "../../../ui/src/components/ui/textarea.js";
import type { KnowledgeScope } from "./contract.js";
import {
  accept,
  busyJob,
  client,
  message,
  uploadFile,
  type Matches,
  type Shelf,
  type Source,
} from "./client.js";
import { ErrorLine, IconButton } from "./controls.js";
import { EngineSettings } from "./Engines.js";
import { OnionReader, Reader, type Location } from "./Reader.js";
import { Research } from "./Research.js";
import { Sources, Tasks } from "./Sources.js";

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
  remove: "移除",
};
const blank = { query: "", mode: "auto" };
type Draft = typeof blank & { results?: Matches };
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
  const [selected, setSelected] = useState<{ book: string; ids: string[] | null }>();
  const [draft, setDraft] = useState<Draft>(blank);
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [problem, fail] = useState("");
  const [saving, save] = useState(false);
  const [progress, report] = useState("");
  const request = useRef<AbortController | null>(null);
  const upload = useRef<AbortController | null>(null);
  const replacement = useRef<string | undefined>(undefined);
  const files = useRef<HTMLInputElement>(null);
  const folder = useRef<HTMLInputElement>(null);
  const book = shelf?.book;
  const current = shelf?.books.find((which) => which.id === book);
  const sourceIds = shelf?.sources.map((s) => s.id) ?? [];
  const bound = !!book && shelf?.selection?.book === book;
  const saved = bound && shelf?.selection?.sources.length ? shelf.selection.sources : null;
  const selection = (selected?.book === book && selected ? selected.ids : saved) ?? sourceIds;
  const ids = selection.filter((id) => sourceIds.includes(id));

  const load = useCallback(
    async (id?: string) => {
      request.current?.abort();
      const token = new AbortController();
      request.current = token;
      try {
        const next = await call("list", { book: id }, token.signal);
        if (!token.signal.aborted) setShelf(next);
      } catch (e) {
        if (!token.signal.aborted) fail(message(e));
      }
    },
    [call],
  );
  useEffect(() => {
    void load();
    return () => {
      request.current?.abort();
      upload.current?.abort();
    };
  }, [load]);
  useEffect(() => {
    if (!shelf?.book || view.page !== "library" || saving) return;
    const working = shelf.jobs.some(busyJob);
    const needsIndex =
      shelf.encoder &&
      shelf.indexStatus !== "deferred" &&
      shelf.sources.some((s) => s.segments !== s.indexed);
    if (!working && !needsIndex) return;
    const timer = window.setTimeout(() => void load(shelf.book), working ? 800 : 2400);
    return () => window.clearTimeout(timer);
  }, [shelf, view.page, saving, load]);

  const back = () => {
    show({ page: "library" });
    setTitle("");
    setBody("");
    fail("");
  };
  const choose = (id?: string) => {
    setSelected(undefined);
    setDraft(blank);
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
      setDraft(blank);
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
    const selection = await call(
      "bind",
      unset ? {} : { book, sources: ids.length === sourceIds.length ? [] : ids },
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
          .some((part) => part.startsWith(".") || part === "node_modules"),
    );
    if (!batch.length || (replace && batch.length !== 1)) throw new Error("请选择可导入的文档");
    if (batch.length > 512) throw new Error("请分批选择，每次最多 512 份");
    const controller = new AbortController();
    upload.current = controller;
    const errors: string[] = [];
    try {
      for (const [i, file] of batch.entries()) {
        report(batch.length > 1 ? i + 1 + " / " + batch.length : file.name);
        try {
          await uploadFile(call, book, file, controller.signal, replace);
        } catch (e) {
          if (controller.signal.aborted) break;
          errors.push(file.name + " · " + message(e));
        }
      }
      if (errors.length) fail(errors.slice(0, 3).join("，"));
    } finally {
      report("");
      setDraft(blank);
      upload.current = null;
      await load(book);
    }
  };
  const replace = (source: Source) => {
    if (/^https?:\/\//.test(source.origin)) {
      void act(async () => {
        await call(source.kind === "browser" ? "browserImport" : "refresh", {
          book,
          source: source.id,
        });
        setDraft(blank);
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
    setSelected({ book, ids: values.length === sourceIds.length ? null : values });
  };
  const home = view.page === "library";
  const editor = view.page === "create" || view.page === "rename" || view.page === "note";
  const dialog = useRef<HTMLDivElement>(null);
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
          className="flex w-[calc(100vw-2rem)] max-w-lg flex-col gap-3 overflow-hidden max-h-[min(38rem,calc(100dvh-2rem))]"
        >
          <div className="flex min-h-6 shrink-0 items-center gap-1 pr-7">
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
              {labels[view.page]}
            </DialogTitle>
            <DialogDescription className="sr-only">本机知识库</DialogDescription>
            {home && current && (
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <Button
                    size="lg"
                    variant="ghost"
                    className="min-w-0 max-w-full px-1"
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
                </DropdownMenuContent>
              </DropdownMenu>
            )}
            {home && (
              <div className="ml-auto flex items-center">
                {book && (
                  <IconButton
                    label="新建知识库"
                    testId="create"
                    disabled={saving}
                    act={() => show({ page: "create" })}
                  >
                    <Plus />
                  </IconButton>
                )}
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
                value={title}
                data-testid="knowledge-title"
                aria-label="名称"
                placeholder={view.page === "note" ? "标题" : "知识库名称"}
                onFocus={(event) => event.target.select()}
                onChange={(e) => setTitle(e.target.value)}
              />
              {view.page === "note" && (
                <Textarea
                  className="min-h-36 resize-y"
                  rows={8}
                  placeholder="写下笔记"
                  aria-label="正文"
                  value={body}
                  onChange={(e) => setBody(e.target.value)}
                />
              )}
              <div className="flex justify-end gap-2">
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
              <p className="break-words">
                {view.source
                  ? "移除「" + view.source.title + "」？"
                  : "删除「" + current?.name + "」及其中的 " + current?.sources + " 个来源？"}
              </p>
              <div className="flex justify-end gap-2">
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
                setDraft(blank);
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
                <div className="flex flex-wrap items-center gap-1">
                  <Button
                    variant="secondary"
                    disabled={saving}
                    onClick={() => {
                      replacement.current = undefined;
                      files.current?.click();
                    }}
                  >
                    <FilePlus2 />
                    文件
                  </Button>
                  <Button
                    variant="ghost"
                    disabled={saving}
                    onClick={() => {
                      replacement.current = undefined;
                      folder.current?.click();
                    }}
                  >
                    <FolderPlus />
                    文件夹
                  </Button>
                  <Button variant="ghost" disabled={saving} onClick={() => show({ page: "web" })}>
                    <Globe />
                    网页
                  </Button>
                  <Button variant="ghost" disabled={saving} onClick={() => show({ page: "note" })}>
                    <NotebookPen />
                    笔记
                  </Button>
                </div>
                {progress && (
                  <div className="flex items-center gap-2 text-ui-sm">
                    <LoaderCircle className="size-3.5 animate-spin" />
                    <span className="flex-1 truncate">{progress}</span>
                    <IconButton label="取消上传" act={() => upload.current?.abort()}>
                      <X />
                    </IconButton>
                  </div>
                )}
                <Tasks
                  items={shelf.jobs}
                  act={(op, job) =>
                    void act(async () => {
                      await call(op, { job });
                      await load(book);
                    })
                  }
                  directory={(url) => show({ page: "web", url })}
                />
                <Sources
                  shelf={shelf}
                  call={call}
                  selection={ids}
                  toggle={toggle}
                  read={(at) => show({ page: "reader", at })}
                  view={{
                    ...draft,
                    update: (query, mode, results) => setDraft({ query, mode, results }),
                  }}
                  replace={replace}
                  remove={(source) => show({ page: "remove", source })}
                />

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
              </>
            ))}
        </DialogContent>
      </Dialog>
    </TooltipProvider>
  );
}
