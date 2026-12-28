import { useEffect, useRef, useState } from "react";
import {
  ArrowUpRight,
  ChevronDown,
  Ellipsis,
  LoaderCircle,
  RefreshCw,
  Search,
  Trash2,
  X,
} from "lucide-react";
import { Button } from "../../../ui/src/components/ui/button.js";
import { Checkbox } from "../../../ui/src/components/ui/checkbox.js";
import { Input } from "../../../ui/src/components/ui/input.js";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "../../../ui/src/components/ui/dropdown-menu.js";
import {
  type Client,
  type Matches,
  type Shelf,
  type Source,
  type Job,
  busyJob,
  message,
} from "./client.js";
import { ErrorLine, IconButton, PassageText, passageLabel } from "./controls.js";
import type { Location } from "./Reader.js";

export function Tasks({
  items,
  act,
  directory,
}: {
  items: Job[];
  act: (op: "cancel" | "dismiss", id: string) => void;
  directory: (url: string) => void;
}) {
  const jobs = items.filter(
    (j) =>
      (j.state !== "completed" && j.state !== "cancelled") ||
      j.detail.items.some((i) => i.duplicate),
  );
  if (!jobs.length) return null;
  return (
    <div className="max-h-28 shrink-0 overflow-y-auto text-ui-sm text-foreground-subtle">
      {jobs.map((job) => {
        const active = busyJob(job);
        const title =
          job.state === "waiting"
            ? "等待导入"
            : job.state === "interrupted"
              ? "导入已中断"
              : active
                ? "导入中"
                : job.detail.errors.length
                  ? job.detail.errors[0]
                  : "已跳过重复来源";
        return (
          <div key={job.id} className="flex items-center gap-2">
            {active && <LoaderCircle className="size-3.5 animate-spin" />}
            <span className="min-w-0 flex-1 truncate" title={job.detail.errors.join("\n") || title}>
              {title}
            </span>
            {active && job.total > 0 && (
              <span className="tabular-nums">
                {job.done}/{job.total}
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
};
export function Sources({
  call,
  shelf,
  selection,
  toggle,
  view,
  read,
  replace,
  remove,
}: {
  call: Client;
  shelf: Shelf;
  selection: string[];
  toggle: (id?: string) => void;
  view: {
    results?: Matches;
    query: string;
    mode: string;
    update: (query: string, mode: string, results?: Matches) => void;
  };
  read: (target: Location) => void;
  replace: (source: Source) => void;
  remove: (source: Source) => void;
}) {
  const [pending, setPending] = useState(false);
  const [problem, setProblem] = useState("");
  const running = useRef<AbortController | null>(null);
  useEffect(() => () => running.current?.abort(), []);
  const { results, query, mode, update } = view;
  const reset = (q: string, kind = mode) => {
    running.current?.abort();
    setPending(false);
    setProblem("");
    update(q, kind);
  };
  const submit = async (kind = mode) => {
    if (!selection.length || (!query.trim() && !["overview", "style", "timeline"].includes(kind)))
      return;
    const request = new AbortController();
    running.current?.abort();
    running.current = request;
    setProblem("");
    setPending(true);
    try {
      const data = await call(
        "search",
        { book: shelf.book, sources: selection, mode: kind, query, limit: 12 },
        request.signal,
      );
      if (!request.signal.aborted) update(query, kind, data);
    } catch (error) {
      if (!request.signal.aborted) setProblem(message(error));
    } finally {
      if (!request.signal.aborted) setPending(false);
    }
  };
  const all = selection.length === shelf.sources.length;
  const progress = shelf.sources.filter((s) => s.indexed !== s.segments).length;
  if (!shelf.sources.length) return null;
  return (
    <>
      <form
        className="flex min-w-0 items-center gap-1"
        onSubmit={(e) => {
          e.preventDefault();
          void submit();
        }}
      >
        <div className="relative flex min-w-0 flex-1 items-center">
          <Input
            className="pr-9"
            data-testid="knowledge-search"
            aria-label="检索所选来源"
            value={query}
            placeholder="检索所选来源"
            onChange={(e) => reset(e.target.value)}
          />
          <Button
            type="button"
            size="icon-sm"
            variant="ghost"
            className="absolute right-1 text-foreground-subtle"
            aria-label={results || pending ? "清除" : "检索"}
            onClick={() => (results || pending ? reset("") : void submit())}
          >
            {pending ? <LoaderCircle className="animate-spin" /> : results ? <X /> : <Search />}
          </Button>
        </div>
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button variant="ghost" type="button" aria-label="检索方式">
              {modes[mode]}
              <ChevronDown className="size-3 text-foreground-subtle" />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            {Object.entries(modes).map(([key, label]) => (
              <DropdownMenuItem
                key={key}
                onSelect={() => {
                  reset(query, key);
                  void submit(key);
                }}
              >
                {label}
              </DropdownMenuItem>
            ))}
          </DropdownMenuContent>
        </DropdownMenu>
      </form>
      <ErrorLine text={problem} />
      {results ? (
        <div className="min-h-0 flex-1 overflow-y-auto" data-testid="knowledge-results">
          {results.style && (
            <div
              className="flex flex-wrap gap-x-4 gap-y-1 px-2 py-1 text-ui-sm tabular-nums text-foreground-subtle"
              data-testid="knowledge-style"
            >
              <span>句长中位数 {results.style.medianSentenceChars} 字</span>
              <span>引语 {(results.style.quotedCharShare * 100).toFixed(1)}%</span>
              <span>样本 {results.style.sampledPassages} 段</span>
            </div>
          )}
          {!results.items.length && (
            <p className="py-8 text-center text-foreground-subtle">没有找到相关段落</p>
          )}
          {results.items.map((row) => (
            <button
              type="button"
              key={row.cid}
              onClick={() => read({ cid: row.cid, match: row.match })}
              className="block w-full min-w-0 rounded-lg p-2 text-left hover:bg-hover focus-visible:ring-1 focus-visible:ring-ring"
              data-testid="knowledge-hit"
            >
              <div
                className="mb-1 flex min-w-0 gap-1 text-ui-sm text-foreground-subtle"
                title={passageLabel(row)}
              >
                <span className="truncate">{passageLabel(row, false)}</span>
                <span className="shrink-0">· 第 {row.seq + 1} 段</span>
              </div>
              <span className="line-clamp-3 break-words">
                <PassageText body={row.body} match={row.match} preview />
              </span>
            </button>
          ))}
        </div>
      ) : (
        <>
          <div className="flex items-center gap-2 px-2 text-ui-sm text-foreground-subtle">
            <Checkbox
              aria-label="全部来源"
              checked={all || (selection.length ? "indeterminate" : false)}
              onCheckedChange={() => toggle()}
              disabled={pending}
            />
            <span>
              {selection.length} / {shelf.sources.length} 个来源
            </span>
            {shelf.encoder && progress > 0 && (
              <span className="ml-auto truncate">
                {shelf.indexStatus === "deferred" ? "全文检索可用" : "索引中 · " + progress}
              </span>
            )}
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto">
            {shelf.sources.map((source) => (
              <div
                key={source.id}
                data-testid="knowledge-source"
                className="group flex items-center gap-2 rounded-lg px-2 py-1.5 hover:bg-hover"
              >
                <Checkbox
                  aria-label={"选择 " + source.title}
                  checked={selection.includes(source.id)}
                  onCheckedChange={() => toggle(source.id)}
                  disabled={pending}
                />
                <button
                  type="button"
                  onClick={() => read({ source: source.id, seq: 0 })}
                  className="flex min-w-0 flex-1 flex-col items-start gap-0.5 text-left"
                  title={source.title}
                >
                  <span className="w-full truncate font-medium">{source.title}</span>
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
          </div>
        </>
      )}
    </>
  );
}
