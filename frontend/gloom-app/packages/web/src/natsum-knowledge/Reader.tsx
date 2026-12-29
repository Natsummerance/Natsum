import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { BookOpen, ChevronLeft, ChevronRight, Copy, ExternalLink } from "lucide-react";
import { Button } from "../../../ui/src/components/ui/button.js";
import { toast } from "../../../ui/src/components/ui/toast.js";
import { type Client, type Page, type Chapter, type QuoteSpan, message } from "./client.js";
import { ErrorLine, IconButton, passageLabel } from "./controls.js";

export type Location =
  | { cid: string; match?: [number, number]; span?: QuoteSpan }
  | { source: string; seq: number };
const chapterPage = 100;

function ReadingLines({ label }: { label: string }) {
  return (
    <div role="status" aria-label={label} className="space-y-3 py-3 motion-safe:animate-pulse">
      <div className="h-3 rounded bg-secondary" />
      <div className="h-3 w-11/12 rounded bg-secondary" />
      <div className="h-3 w-2/3 rounded bg-secondary" />
    </div>
  );
}

function readingRange(body: string, match?: [number, number]) {
  if (!match) return;
  const [start, end] = match;
  // The service measures a span in Unicode code points. A quote may include
  // spaces, newlines or repeated words. Highlight that one continuous range.
  const chars = Array.from(body);
  if (start < 0 || end <= start || end > chars.length) return;
  return (
    <>
      {chars.slice(0, start).join("")}
      <mark className="box-decoration-clone rounded-sm bg-accent font-medium text-foreground">
        {chars.slice(start, end).join("")}
      </mark>
      {chars.slice(end).join("")}
    </>
  );
}

export function Reader({ call, initial }: { call: Client; initial: Location }) {
  const [location, setLocation] = useState<Location>(initial);
  const [page, setPage] = useState<Page>();
  const [chapters, setChapters] = useState<Chapter[]>();
  const [offset, setOffset] = useState(0);
  const [outline, setOutline] = useState(false);
  const [moving, setMoving] = useState(false);
  const [error, setError] = useState("");
  const [outlineError, failOutline] = useState("");
  const [retry, refresh] = useState(0);
  const viewport = useRef<HTMLDivElement>(null);
  const readingTop = useRef<number | null>(null);
  const focused = page?.items.find((p) => p.seq === page.focus);
  const book = focused?.book,
    source = focused?.source;
  useEffect(() => {
    const request = new AbortController();
    setError("");
    const address = "cid" in location ? { cid: location.cid } : location;
    void call("read", { ...address, before: 2, after: 2 }, request.signal).then(
      (value) => {
        if (!request.signal.aborted) {
          setPage(value);
          setMoving(false);
          setError("");
        }
      },
      (e) => {
        if (!request.signal.aborted) setError(message(e));
      },
    );
    return () => request.abort();
  }, [call, location, retry]);
  useEffect(() => {
    if (!outline || !book || !source) return;
    const request = new AbortController();
    failOutline("");
    setChapters(undefined);
    // One lookahead row keeps an exact multiple of 100 from opening a blank page.
    void call("outline", { book, source, offset, limit: chapterPage + 1 }, request.signal).then(
      (chapters) => {
        if (!request.signal.aborted) setChapters(chapters);
      },
      (e) => {
        if (!request.signal.aborted) failOutline(message(e));
      },
    );
    return () => request.abort();
  }, [outline, book, source, offset, call]);
  useLayoutEffect(() => {
    const view = viewport.current;
    if (!view || !page) return;
    if (!outline && readingTop.current != null) {
      view.scrollTop = readingTop.current;
      readingTop.current = null;
      return;
    }
    const node = view.querySelector<HTMLElement>("[aria-current=true]");
    if (!node) {
      view.scrollTop = 0;
      return;
    }
    const target = node.querySelector("mark") ?? node;
    const top = target.getBoundingClientRect().top - view.getBoundingClientRect().top;
    view.scrollTop += top - (target === node ? 12 : view.clientHeight / 3);
  }, [page, outline, chapters]);
  if (error)
    return (
      <div className="flex min-w-0 items-center justify-between gap-3">
        <ErrorLine text={error} />
        <Button variant="ghost" onClick={() => refresh((n) => n + 1)}>
          重试
        </Button>
      </div>
    );
  if (!page || !focused) return <ReadingLines label="读取原文" />;
  const next = (cid: string) => {
    readingTop.current = null;
    setMoving(true);
    setOutline(false);
    setLocation({ cid });
  };
  const previous = page.items.find((item) => item.seq === page.focus - 1);
  const following = page.items.find((item) => item.seq === page.focus + 1);
  const hasPrevious = outline ? offset > 0 : !!previous;
  const hasNext = outline ? (chapters?.length ?? 0) > chapterPage : !!following;
  const range =
    "cid" in initial && initial.cid === focused.cid
      ? readingRange(focused.body, initial.match)
      : undefined;
  const fragments = new Map<string, [number, number]>();
  if ("cid" in initial && initial.cid === focused.cid) {
    for (const part of initial.span?.parts ?? []) {
      fragments.set(part.cid, [part.start, part.end]);
    }
  }
  const copy = async () => {
    const selected = "cid" in initial && initial.cid === focused.cid ? initial.span : undefined;
    const citations = selected
      ? selected.parts.map((part) => page.items.find((row) => row.cid === part.cid))
      : [focused];
    const text =
      (selected?.text ?? focused.body) +
      "\n\n" +
      citations
        .flatMap((row) => (row ? ["[" + passageLabel(row) + "](" + row.ref + ")"] : []))
        .join(" ");
    try {
      await navigator.clipboard.writeText(text);
      toast("已复制引文");
    } catch {
      toast("无法访问剪贴板");
    }
  };
  return (
    <>
      <div className="flex min-w-0 shrink-0 items-center gap-1">
        <h3 className="min-w-0 flex-1 truncate font-medium" title={focused.title}>
          {focused.title}
        </h3>
        {(previous || following) && (
          <IconButton
            label={outline ? "正文" : "目录"}
            disabled={moving}
            act={() => {
              if (!outline) readingTop.current = viewport.current?.scrollTop ?? null;
              setOutline(!outline);
            }}
          >
            <BookOpen />
          </IconButton>
        )}
        {!outline && /^https?:\/\//.test(focused.origin) && (
          <Button variant="ghost" size="icon" className="text-foreground-subtle" asChild>
            <a href={focused.origin} title="打开原网页" aria-label="打开原网页">
              <ExternalLink />
            </a>
          </Button>
        )}
        {!outline && (
          <IconButton label="复制引文" disabled={moving} act={() => void copy()}>
            <Copy />
          </IconButton>
        )}
      </div>
      <div
        className="min-h-0 min-w-0 flex-1 overflow-y-auto overscroll-contain select-text"
        aria-label={outline ? "目录" : "原文"}
        aria-busy={moving}
        tabIndex={0}
        ref={viewport}
      >
        {outline && outlineError && <ErrorLine text={outlineError} />}
        {outline && !chapters && !outlineError && <ReadingLines label="读取目录" />}
        {outline
          ? chapters?.slice(0, chapterPage).map((chapter) => (
              <button
                key={chapter.cid}
                type="button"
                title={chapter.heading}
                onClick={() => next(chapter.cid)}
                className="block w-full truncate rounded-lg px-2 py-2 text-left hover:bg-hover focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring aria-current:bg-secondary aria-current:font-medium"
                aria-current={
                  page.focus >= chapter.seq && page.focus < chapter.seq + chapter.segments
                }
              >
                {chapter.heading ||
                  (chapter.page ? "第 " + chapter.page + " 页" : "第 " + (chapter.seq + 1) + " 段")}
              </button>
            ))
          : page.items.map((item, i) => (
              <div
                key={item.cid}
                aria-current={page.focus === item.seq}
                className={
                  "rounded-lg px-2 py-2 leading-7 whitespace-pre-wrap [overflow-wrap:anywhere]" +
                  (range || page.items.length === 1 ? "" : " aria-current:bg-secondary")
                }
                data-testid="knowledge-passage"
              >
                {item.heading &&
                  item.heading !== item.title &&
                  page.items[i - 1]?.heading !== item.heading && (
                    <div className="mb-2 font-medium">{item.heading}</div>
                  )}
                {page.focus === item.seq && range
                  ? range
                  : (readingRange(item.body, fragments.get(item.cid)) ?? item.body)}
              </div>
            ))}
      </div>
      {(hasPrevious || hasNext) && (
        <div className="flex min-w-0 shrink-0 items-center gap-1">
          <span
            aria-live="polite"
            className="min-w-0 flex-1 truncate text-ui-sm tabular-nums text-foreground-subtle"
            title={outline ? undefined : focused.location}
          >
            {outline
              ? "第 " + (offset / chapterPage + 1) + " 页"
              : (focused.page ? "第 " + focused.page + " 页 · " : "") +
                "第 " +
                (focused.seq + 1) +
                " 段"}
          </span>
          <IconButton
            label={outline ? "上一页" : "上一段"}
            disabled={!hasPrevious || moving}
            act={() => (outline ? setOffset(offset - chapterPage) : previous && next(previous.cid))}
          >
            <ChevronLeft />
          </IconButton>
          <IconButton
            label={outline ? "下一页" : "下一段"}
            disabled={!hasNext || moving}
            act={() =>
              outline ? setOffset(offset + chapterPage) : following && next(following.cid)
            }
          >
            <ChevronRight />
          </IconButton>
        </div>
      )}
    </>
  );
}

/** Never hand a .onion address to the OS browser or a link-preview service. */
export function OnionReader({
  call,
  url,
  settings,
}: {
  call: Client;
  url: string;
  settings: () => void;
}) {
  const [page, setPage] = useState<{ title: string; body: string }>();
  const [problem, fail] = useState("");
  const [retry, refresh] = useState(0);
  useEffect(() => {
    const request = new AbortController();
    const read = async () => {
      fail("");
      const state = await call("tor", {}, request.signal);
      if (!state.installed) throw new Error("尚未安装 Tor");
      const data = await call("onionSearch", { url }, request.signal);
      if (!request.signal.aborted) setPage(data);
    };
    void read().catch((e) => {
      if (!request.signal.aborted) fail(message(e));
    });
    return () => request.abort();
  }, [url, call, retry]);
  return (
    <>
      <div className="min-w-0 shrink-0 truncate font-medium" title={url}>
        {page?.title || url}
      </div>
      {problem ? (
        <>
          <ErrorLine text={problem} />
          <div className="flex justify-end gap-2">
            <Button variant="ghost" onClick={settings}>
              检索设置
            </Button>
            <Button onClick={() => refresh((v) => v + 1)}>重试</Button>
          </div>
        </>
      ) : page ? (
        <div
          tabIndex={0}
          className="min-h-0 min-w-0 overflow-y-auto overscroll-contain leading-7 whitespace-pre-wrap select-text [overflow-wrap:anywhere]"
        >
          {page.body}
        </div>
      ) : (
        <ReadingLines label="连接 Tor" />
      )}
    </>
  );
}
