import { type KeyboardEvent, type RefObject, useLayoutEffect, useRef, useState } from "react";
import {
  ArrowLeft,
  ArrowUpRight,
  Check,
  ChevronDown,
  Ellipsis,
  LoaderCircle,
  RefreshCw,
  Search,
  SquarePen,
  Trash2,
  X,
} from "lucide-react";
import { Button } from "../../../ui/src/components/ui/button.js";
import { Checkbox } from "../../../ui/src/components/ui/checkbox.js";
import { Input } from "../../../ui/src/components/ui/input.js";
import { Textarea } from "../../../ui/src/components/ui/textarea.js";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "../../../ui/src/components/ui/dropdown-menu.js";
import {
  type Client,
  type Matches,
  type SearchState,
  type Shelf,
  type Source,
  type Job,
  busyJob,
  indexing,
  message,
} from "./client.js";
import { ErrorLine, IconButton, PassageText, passageLabel } from "./controls.js";
import type { Location } from "./Reader.js";
import { Fold, Study } from "./Study.js";

export function Tasks({
  items,
  act,
  directory,
}: {
  items: Job[];
  act: (op: "cancel" | "dismiss", id: string) => void;
  directory: (url: string) => void;
}) {
  const [expanded, expand] = useState(false);
  const jobs = items.filter(
    (j) =>
      (j.state !== "completed" && j.state !== "cancelled") ||
      j.detail.items.some((i) => i.duplicate),
  );
  if (!jobs.length) return null;
  const grouped =
    jobs.length > 1 &&
    jobs.every((j) => !busyJob(j) && j.detail.errors.length && !j.detail.directories?.length);
  const visible = !grouped || expanded;
  return (
    <div
      role="region"
      aria-label="导入任务"
      className="flex shrink-0 flex-col text-ui-sm text-foreground-subtle"
    >
      {grouped && (
        <button
          type="button"
          aria-expanded={expanded}
          className="flex h-7 w-full items-center gap-1.5 rounded-md px-1 text-left hover:bg-accent"
          onClick={() => expand(!expanded)}
        >
          <ChevronDown
            aria-hidden
            className={
              "size-3.5 transition-transform motion-reduce:transition-none " +
              (expanded ? "" : "-rotate-90")
            }
          />
          <span className="text-destructive">
            {jobs.length}
            {jobs.every(
              (job) => job.state === "failed" && job.total <= 1 && !job.detail.items.length,
            )
              ? " 份未导入"
              : " 项导入异常"}
          </span>
        </button>
      )}
      {visible && (
        <div
          tabIndex={0}
          className="max-h-28 overflow-y-auto overscroll-contain [@media(max-height:470px)]:max-h-7"
        >
          {jobs.map((job) => {
            const active = busyJob(job);
            const progress = job.detail.progress;
            const title =
              job.state === "waiting"
                ? "等待导入"
                : job.state === "interrupted"
                  ? "导入已中断"
                  : active
                    ? progress?.phase === "checking"
                      ? "校验文件"
                      : progress?.phase === "indexing"
                        ? "建立索引"
                        : "导入中"
                    : job.detail.errors.length
                      ? job.detail.errors[0]
                      : "已跳过重复来源";
            return (
              <div key={job.id} className="flex items-center gap-2">
                {active && <LoaderCircle className="size-3.5 animate-spin" />}
                <span
                  className="min-w-0 flex-1 truncate"
                  title={job.detail.errors.join("\n") || title}
                >
                  {title}
                </span>
                {active && job.total > 0 && (
                  <span className="tabular-nums">
                    {progress && progress.totalBytes > 0
                      ? Math.floor((100 * progress.bytes) / progress.totalBytes) + "%"
                      : job.done + "/" + job.total}
                  </span>
                )}
                {job.detail.directories?.map((item) => (
                  <Button
                    size="sm"
                    variant="ghost"
                    key={item.url}
                    title={item.title}
                    onClick={() => directory(item.url)}
                  >
                    选择章节
                    <ArrowUpRight />
                  </Button>
                ))}
                <IconButton
                  label={active ? "取消导入" : "关闭"}
                  act={() => act(active ? "cancel" : "dismiss", job.id)}
                >
                  <X />
                </IconButton>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

const modes: Record<string, string> = {
  auto: "自动",
  answer: "问答",
  overview: "概览",
  quote: "原句",
  connections: "关联",
  timeline: "时间线",
  style: "文风",
  explore: "拓展",
};
const wholeBook = new Set(["overview", "style", "timeline", "explore"]);
const draftLimit = 16384;
const sourceBatch = 80;

export function chapter(text?: string) {
  if (!text?.trim()) return undefined;
  const value = text.trim().normalize("NFKC");
  if (!/^\d+$/.test(value) || !Number.isSafeInteger(Number(value)))
    throw new Error("请输入有效章号");
  return Number(value);
}

export function Sources({
  call,
  running,
  shelf,
  selection,
  toggle,
  view,
  read,
  replace,
  remove,
}: {
  call: Client;
  running: RefObject<AbortController | null>;
  shelf: Shelf;
  selection: string[];
  toggle: (id?: string) => void;
  view: {
    results?: Matches;
    query: string;
    mode: string;
    search?: SearchState;
    update: (query: string, mode: string, results?: Matches, search?: SearchState) => void;
  };
  read: (target: Location) => void;
  replace: (source: Source) => void;
  remove: (source: Source) => void;
}) {
  const [pending, setPending] = useState(false);
  const [problem, setProblem] = useState("");
  // The source row is a one-trip return address. Do not carry it into a
  // later search, where editing a result would move focus out of the input.
  const { sourcePosition, ...search } = view.search ?? {};
  const [visible, setVisible] = useState(() => {
    if (!sourcePosition) return sourceBatch;
    const index = shelf.sources.findIndex((s) => s.id === sourcePosition.id);
    return Math.max(sourceBatch, sourcePosition.visible, index + 1);
  });
  const sourceList = useRef<HTMLDivElement>(null);
  const draftField = useRef<HTMLTextAreaElement>(null);
  const chapterField = useRef<HTMLInputElement>(null);
  const focusChapter = useRef(false);
  const list = useRef<HTMLDivElement>(null);
  useLayoutEffect(
    () => () => {
      const request = running.current;
      running.current = null;
      request?.abort();
    },
    [running],
  );
  const { results, query, mode, update } = view;
  const { draft = "", previous } = search;
  const selected = new Set(selection);
  const all =
    selected.size === shelf.sources.length && shelf.sources.every((s) => selected.has(s.id));
  const style = mode === "style" || !!results?.craft;
  const tooLong = style && Array.from(draft).length > draftLimit;
  const stop = () => {
    running.current?.abort();
    setPending(false);
    setProblem("");
  };
  const change = (next: SearchState) => update(query, mode, results, next);
  const reset = (q: string, kind = mode, next = search) => {
    stop();
    update(q, kind, undefined, {
      ...next,
      previous: undefined,
      expanded: undefined,
    });
  };
  // Reader replaces this view in the dialog. Keep just the current row and
  // scroll offset in the dialog's transient search state, never in storage.
  const position = () => ({
    ...search,
    scroll: list.current?.scrollTop,
    focus: Array.from(list.current?.querySelectorAll("button") ?? []).findIndex(
      (b) => b === document.activeElement,
    ),
  });
  const readResult = (target: Location) => {
    change(position());
    read(target);
  };
  useLayoutEffect(() => {
    const panel = list.current;
    if (!panel) return;
    panel.scrollTop = search.scroll ?? 0;
    if (search.focus != null && search.focus >= 0)
      panel.querySelectorAll("button")[search.focus]?.focus({ preventScroll: true });
  }, [results, search.focus, search.scroll, search.editing]);
  useLayoutEffect(() => {
    const panel = sourceList.current;
    if (!panel || !sourcePosition) return;
    panel.scrollTop = sourcePosition.scroll;
    const button = panel.querySelector<HTMLButtonElement>(
      '[data-source-id="' + CSS.escape(sourcePosition.id) + '"]',
    );
    if (!button) return;
    button.focus({ preventScroll: true });
    const row = button.getBoundingClientRect();
    const bounds = panel.getBoundingClientRect();
    if (row.top < bounds.top || row.bottom > bounds.bottom)
      button.scrollIntoView({ block: "nearest" });
  }, [sourcePosition]);
  const locate = (start?: number, end?: number) => {
    stop();
    update(query, "style", results, { ...position(), editing: true });
    requestAnimationFrame(() => {
      const field = draftField.current;
      if (!field) return;
      if (start != null && end != null) {
        // Textarea selection uses UTF-16; Python reports Unicode code points.
        const chars = Array.from(field.value);
        field.setSelectionRange(
          chars.slice(0, start).join("").length,
          chars.slice(0, end).join("").length,
          "backward",
        );
      }
      field.focus();
    });
  };
  const submit = async (kind = mode, text = query, next = search) => {
    if (!selection.length || (!text.trim() && !wholeBook.has(kind))) return;
    const request = new AbortController();
    running.current?.abort();
    running.current = request;
    setProblem("");
    setPending(true);
    const settle = () => {
      if (running.current !== request) return;
      running.current = null;
      setPending(false);
    };
    request.signal.addEventListener("abort", settle, { once: true });
    try {
      if (!all && selected.size > 4096) throw new Error("请选择整个库或最多 4096 个来源");
      const start = chapter(next.start);
      const end = chapter(next.end);
      if (start != null && end != null && start > end) throw new Error("起始章不能晚于结束章");
      const compare = kind === "style" && next.draft?.trim() ? next.draft : "";
      if (compare && Array.from(compare).length > draftLimit)
        throw new Error("草稿最多 16384 个字符");
      const data = await call(
        "search",
        {
          book: shelf.book,
          sources: all ? [] : selection,
          mode: kind,
          query: text,
          start,
          end,
          ...(compare ? { draft: compare } : {}),
          limit: 12,
        },
        request.signal,
      );
      if (!request.signal.aborted)
        update(text, kind, data, {
          ...next,
          editing: false,
          rangeEditing: false,
          scroll: 0,
          focus: undefined,
          expanded: undefined,
        });
    } catch (error) {
      if (!request.signal.aborted) setProblem(message(error));
    } finally {
      request.signal.removeEventListener("abort", settle);
      settle();
    }
  };
  const ranged = !!(search.start?.trim() || search.end?.trim());
  const compact = search.range && !search.rangeEditing && ranged;
  const rangeTitle =
    search.start && search.end
      ? search.start === search.end
        ? "第 " + search.start + " 章"
        : "第 " + search.start + "–" + search.end + " 章"
      : search.start
        ? "从第 " + search.start + " 章起"
        : "至第 " + search.end + " 章";
  const applyRange = () => {
    try {
      const first = chapter(search.start);
      const last = chapter(search.end);
      if (first != null && last != null && first > last) throw new Error("起始章不能晚于结束章");
      const next = { ...search, rangeEditing: false, range: ranged };
      setProblem("");
      change(next);
      if (!search.editing && !results) void submit(mode, query, next);
    } catch (error) {
      setProblem(message(error));
    }
  };
  const confirmChapter = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key !== "Enter" || e.nativeEvent.isComposing) return;
    // A search result changes the form's default button to Clear. Neither
    // the current button nor menu focus restoration should own this key.
    e.preventDefault();
    if (!pending) applyRange();
  };
  const progress = shelf.sources.filter(indexing).length;
  const evidence = new Set(results?.synthesis?.evidence.map((e) => e.cid));
  const spans = new Set<string>();
  const hits =
    results?.items.filter((item) => {
      if (evidence.has(item.cid)) return false;
      if (!item.quoteSpan) return true;
      const key = item.quoteSpan.parts.map((part) => part.cid).join("/");
      if (spans.has(key)) return false;
      spans.add(key);
      return true;
    }) ?? [];
  const passages = hits.map((row) => (
    <button
      type="button"
      key={row.cid}
      onClick={() => readResult({ cid: row.cid, match: row.match, span: row.quoteSpan })}
      className="block w-full min-w-0 rounded-lg px-2 py-3 text-left hover:bg-hover focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring"
      data-testid="knowledge-hit"
    >
      <div
        className="mb-1 flex min-w-0 gap-2 text-ui-sm text-foreground-subtle"
        title={passageLabel(row)}
      >
        <span className="truncate">{passageLabel(row, false)}</span>
        <span className="shrink-0">
          {row.related && "线索 · "}第{" "}
          {row.quoteSpan?.parts.map((p) => p.seq + 1).join("–") ?? row.seq + 1} 段
        </span>
      </div>
      <span className="line-clamp-3 break-words">
        {row.quoteSpan ? (
          <mark className="rounded-sm bg-accent text-foreground">{row.quoteSpan.text}</mark>
        ) : (
          <PassageText body={row.body} match={row.match} preview />
        )}
      </span>
    </button>
  ));
  if (!shelf.sources.length) return null;
  return (
    <>
      <form
        className={
          "flex max-h-full min-h-0 min-w-0 flex-col gap-2.5 [@media(max-height:470px)]:gap-1.5 " +
          (style && search.editing ? "overflow-y-auto overscroll-contain" : "shrink-0")
        }
        onSubmit={(e) => {
          e.preventDefault();
          void submit();
        }}
      >
        <div className="flex min-w-0 items-center gap-1">
          {previous && (
            <IconButton
              label="返回上次检索"
              testId="study-back"
              act={() => {
                stop();
                update(previous.query, previous.mode, previous.results, previous.search);
              }}
            >
              <ArrowLeft />
            </IconButton>
          )}
          <div className="relative flex min-w-0 flex-1 items-center">
            <Input
              className="h-9 rounded-lg pl-3 pr-9"
              data-testid="knowledge-search"
              aria-label="检索所选来源"
              value={query}
              placeholder="检索来源"
              onChange={(e) => reset(e.target.value)}
            />
            <Button
              type={results || pending ? "button" : "submit"}
              size="icon-sm"
              variant="ghost"
              className="absolute right-1 text-foreground-subtle"
              aria-label={results || pending ? "清除" : "检索"}
              onClick={
                results || pending
                  ? (e) => {
                      // Clearing replaces the button with a submit trigger in this
                      // same event. Do not let its new type resubmit an empty query.
                      e.preventDefault();
                      reset("");
                    }
                  : undefined
              }
            >
              {pending ? <LoaderCircle className="animate-spin" /> : results ? <X /> : <Search />}
            </Button>
          </div>
          {style && !search.editing && (
            <IconButton
              label={draft ? "编辑草稿" : "对照草稿"}
              testId="draft-toggle"
              act={() => locate()}
            >
              <SquarePen />
            </IconButton>
          )}
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="ghost" type="button" aria-label="检索方式">
                {modes[mode]}
                <ChevronDown className="size-3 text-foreground-subtle" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent
              align="end"
              onCloseAutoFocus={(e) => {
                if (!focusChapter.current) return;
                e.preventDefault();
                focusChapter.current = false;
                const field = chapterField.current;
                const target = document.activeElement;
                if (target instanceof HTMLInputElement && field?.form === target.form) return;
                field?.focus();
              }}
            >
              {Object.entries(modes).map(([key, label]) => (
                <DropdownMenuItem
                  key={key}
                  onSelect={() => {
                    const next = {
                      ...search,
                      editing: false,
                      previous: undefined,
                    };
                    reset(query, key, next);
                    void submit(key, query, next);
                  }}
                >
                  {label}
                  {mode === key && <Check className="ml-auto size-3.5" />}
                </DropdownMenuItem>
              ))}
              <DropdownMenuSeparator />
              <DropdownMenuItem
                data-testid="knowledge-range"
                onSelect={() => {
                  stop();
                  focusChapter.current = true;
                  change({ ...search, range: true, rangeEditing: true });
                }}
              >
                章节范围
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
        {search.range && (
          <div className="flex min-w-0 items-center gap-1">
            {compact ? (
              <Button
                variant="ghost"
                type="button"
                data-testid="knowledge-range-summary"
                className="max-w-[80%] text-ui-sm text-foreground-subtle"
                onClick={() => {
                  change({ ...search, rangeEditing: true });
                  requestAnimationFrame(() => chapterField.current?.focus());
                }}
              >
                <span className="truncate">{rangeTitle}</span>
                <ChevronDown className="size-3" />
              </Button>
            ) : (
              <>
                <Input
                  ref={chapterField}
                  inputMode="numeric"
                  className="min-w-0 flex-1"
                  placeholder="起始章"
                  aria-label="起始章"
                  data-testid="knowledge-start"
                  onKeyDown={confirmChapter}
                  value={search.start ?? ""}
                  onChange={(e) => reset(query, mode, { ...search, start: e.target.value })}
                />
                <span aria-hidden className="text-foreground-subtle">
                  –
                </span>
                <Input
                  inputMode="numeric"
                  className="min-w-0 flex-1"
                  placeholder="结束章"
                  aria-label="结束章"
                  data-testid="knowledge-end"
                  onKeyDown={confirmChapter}
                  value={search.end ?? ""}
                  onChange={(e) => reset(query, mode, { ...search, end: e.target.value })}
                />
                <IconButton label="应用范围" act={applyRange}>
                  <Check />
                </IconButton>
              </>
            )}
            <IconButton
              label="移除章节范围"
              act={() => {
                const next = {
                  ...search,
                  range: false,
                  rangeEditing: false,
                  start: undefined,
                  end: undefined,
                  previous: undefined,
                };
                if (!search.start && !search.end) change(next);
                else {
                  reset(query, mode, next);
                  if (results) void submit(mode, query, next);
                }
              }}
            >
              <X />
            </IconButton>
          </div>
        )}
        {style && search.editing && (
          <>
            <Textarea
              ref={draftField}
              rows={3}
              className="h-[min(13rem,36dvh)] min-h-14 overflow-y-auto rounded-lg border border-popover-border p-3 [@media(max-height:470px)]:h-[18dvh]"
              data-testid="knowledge-draft"
              aria-label="对照草稿"
              aria-invalid={tooLong}
              placeholder="粘贴草稿"
              value={draft}
              onChange={(e) => reset(query, "style", { ...search, draft: e.target.value })}
              onKeyDown={(e) => {
                if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && !e.nativeEvent.isComposing) {
                  e.preventDefault();
                  if (!pending && !tooLong) void submit("style");
                }
              }}
            />
            <div className="flex items-center justify-end gap-1">
              {draft && (
                <Button
                  size="sm"
                  variant="ghost"
                  type="button"
                  className="mr-auto"
                  onClick={() => reset(query, "style", { ...search, draft: "" })}
                >
                  清空草稿
                </Button>
              )}
              <Button
                type="button"
                size="sm"
                variant="ghost"
                onClick={() => change({ ...search, editing: false })}
              >
                收起
              </Button>
              <Button
                type="submit"
                size="sm"
                data-testid="knowledge-compare"
                disabled={pending || !selected.size || tooLong}
              >
                {draft.trim() ? "对照" : "分析"}
              </Button>
            </div>
          </>
        )}
      </form>
      <ErrorLine text={tooLong ? "草稿最多 16384 个字符" : problem} />
      {style && search.editing ? null : results ? (
        <div
          ref={list}
          className="min-h-0 flex-1 overflow-y-auto overscroll-contain"
          data-testid="knowledge-results"
        >
          <Study
            results={results}
            search={search}
            change={change}
            read={readResult}
            locate={locate}
            pending={pending}
            follow={(item) =>
              void submit(item.mode, item.query, {
                ...search,
                previous: { query, mode, results, search: position() },
              })
            }
          />
          {hits.length && (results.craft || results.synthesis) ? (
            <Fold view={{ search, change }} id="passages" label={"相关段落（" + hits.length + "）"}>
              {passages}
            </Fold>
          ) : (
            passages
          )}
        </div>
      ) : (
        <>
          <div className="flex items-center gap-2 px-2 text-ui-sm text-foreground-subtle">
            <label className="flex min-h-7 min-w-0 flex-1 cursor-pointer items-center gap-2">
              <Checkbox
                aria-label="全部来源"
                checked={all || (selection.length ? "indeterminate" : false)}
                onCheckedChange={() => toggle()}
                disabled={pending}
              />
              <span>
                {all
                  ? shelf.sources.length + " 个来源"
                  : "已选 " + selection.length + " / " + shelf.sources.length}
              </span>
            </label>
            {shelf.encoder && progress > 0 && (
              <span className="ml-auto truncate">
                {shelf.indexStatus === "deferred" ? "全文检索可用" : "索引中 · " + progress}
              </span>
            )}
          </div>
          <div
            ref={sourceList}
            className="min-h-0 flex-1 overflow-y-auto"
            onScroll={(e) => {
              const panel = e.currentTarget;
              if (
                visible < shelf.sources.length &&
                panel.scrollHeight - panel.scrollTop - panel.clientHeight < 120
              )
                setVisible((n) => n + sourceBatch);
            }}
          >
            {shelf.sources.slice(0, visible).map((source) => (
              <div
                key={source.id}
                data-testid="knowledge-source"
                className="group flex items-center gap-2 rounded-lg px-2 py-2.5 hover:bg-hover"
              >
                <Checkbox
                  aria-label={"选择 " + source.title}
                  checked={selected.has(source.id)}
                  onCheckedChange={() => toggle(source.id)}
                  disabled={pending}
                />
                <button
                  type="button"
                  data-source-id={source.id}
                  onClick={() => {
                    change({
                      ...search,
                      sourcePosition: {
                        id: source.id,
                        visible,
                        scroll: sourceList.current?.scrollTop ?? 0,
                      },
                    });
                    read({ source: source.id, seq: 0 });
                  }}
                  className="flex min-w-0 flex-1 flex-col items-start gap-0.5 text-left"
                  title={
                    source.skippedShards
                      ? source.title + " · 部分内容未索引，请更新来源"
                      : source.title
                  }
                >
                  <span className="w-full truncate font-medium">
                    {source.title}
                    {source.skippedShards ? (
                      <span className="ml-2 text-ui-sm text-foreground-subtle">索引不完整</span>
                    ) : null}
                  </span>
                  <span className="w-full truncate text-ui-sm text-foreground-subtle">
                    {/^https?:\/\//.test(source.origin)
                      ? new URL(source.origin).hostname
                      : source.kind.toUpperCase()}
                    {" · "}
                    {source.chars.toLocaleString()} 字
                    {source.sections > 1 && " · " + source.sections + " 节"}
                  </span>
                </button>
                <DropdownMenu>
                  <DropdownMenuTrigger asChild>
                    <Button
                      type="button"
                      size="icon-sm"
                      variant="ghost"
                      aria-label={"管理 " + source.title}
                      className="text-foreground-subtle"
                    >
                      <Ellipsis />
                    </Button>
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="end">
                    <DropdownMenuItem onSelect={() => replace(source)}>
                      <RefreshCw />
                      更新来源
                    </DropdownMenuItem>
                    <DropdownMenuItem onSelect={() => remove(source)}>
                      <Trash2 />
                      移除
                    </DropdownMenuItem>
                  </DropdownMenuContent>
                </DropdownMenu>
              </div>
            ))}
            {visible < shelf.sources.length && (
              <Button
                type="button"
                variant="ghost"
                className="w-full"
                onClick={() => setVisible((n) => n + sourceBatch)}
              >
                更多来源
              </Button>
            )}
          </div>
        </>
      )}
    </>
  );
}
