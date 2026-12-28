import { useEffect, useRef, useState } from "react";
import {
  BookOpen,
  ChevronLeft,
  ChevronRight,
  Copy,
  ExternalLink,
  LoaderCircle,
} from "lucide-react";
import { Button } from "../../../ui/src/components/ui/button.js";
import { toast } from "../../../ui/src/components/ui/toast.js";
import { type Client, type Page, type Chapter, message } from "./client.js";
import { ErrorLine, IconButton, PassageText, passageLabel } from "./controls.js";

export type Location = { cid: string; match?: [number, number] } | { source: string; seq: number };
export function Reader({ call, initial }: { call: Client; initial: Location }) {
  const [location, setLocation] = useState<Location>(initial);
  const [page, setPage] = useState<Page>();
  const [chapters, setChapters] = useState<Chapter[]>();
  const [offset, setOffset] = useState(0);
  const [outline, setOutline] = useState(false);
  const [error, setError] = useState("");
  const viewport = useRef<HTMLDivElement>(null);
  const focused = page?.items.find((p) => p.seq === page.focus);
  const book = focused?.book,
    source = focused?.source;
  useEffect(() => {
    const request = new AbortController();
    const address = "cid" in location ? { cid: location.cid } : location;
    void call("read", { ...address, before: 2, after: 2 }, request.signal).then(
      (value) => {
        if (!request.signal.aborted) {
          setPage(value);
          setError("");
        }
      },
      (e) => {
        if (!request.signal.aborted) setError(message(e));
      },
    );
    return () => request.abort();
  }, [call, location]);
  useEffect(() => {
    if (!outline || !book || !source) return;
    const request = new AbortController();
    void call("outline", { book, source, offset, limit: 100 }, request.signal).then(
      (chapters) => {
        if (!request.signal.aborted) setChapters(chapters);
      },
      (e) => {
        if (!request.signal.aborted) setError(message(e));
      },
    );
    return () => request.abort();
  }, [outline, book, source, offset, call]);
  useEffect(() => {
    const view = viewport.current;
    if (!view || !page) return;
    const node = view.querySelector<HTMLElement>("[aria-current=true]");
    if (!node) {
      view.scrollTop = 0;
      return;
    }
    const target = node.querySelector("mark") ?? node;
    const top = target.getBoundingClientRect().top - view.getBoundingClientRect().top;
    view.scrollTop += top - (target === node ? 24 : view.clientHeight / 3);
  }, [page, outline, chapters]);
  if (!page || !focused || error)
    return error ? <ErrorLine text={error} /> : <LoaderCircle className="size-4 animate-spin" />;
  const next = (seq: number) => {
    setOutline(false);
    setLocation({ source: focused.source, seq });
  };
  const hasNext = page.items.some((item) => item.seq > page.focus);
  const copy = async () => {
    const text = focused.body + "\n\n[" + passageLabel(focused) + "](" + focused.ref + ")";
    try {
      await navigator.clipboard.writeText(text);
      toast("已复制引文");
    } catch {
      toast("无法访问剪贴板");
    }
  };
  return (
    <>
      <div className="flex items-center gap-2">
        <div className="min-w-0 flex-1">
          <div className="truncate font-medium" title={focused.title}>
            {focused.title}
          </div>
          <div className="truncate text-ui-sm text-foreground-subtle" title={focused.location}>
            {focused.page ? "第 " + focused.page + " 页 · " : ""}第 {focused.seq + 1} 段
          </div>
        </div>
        <IconButton label={outline ? "正文" : "目录"} act={() => setOutline(!outline)}>
          <BookOpen />
        </IconButton>
        {/^https?:\/\//.test(focused.origin) && (
          <Button variant="ghost" size="icon" asChild>
            <a href={focused.origin} title="打开原网页" aria-label="打开原网页">
              <ExternalLink />
            </a>
          </Button>
        )}
        <IconButton label="复制引文" act={() => void copy()}>
          <Copy />
        </IconButton>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto select-text" ref={viewport}>
        {outline
          ? chapters?.map((chapter) => (
              <button
                key={chapter.cid}
                type="button"
                onClick={() => next(chapter.seq)}
                className="block w-full truncate rounded-md px-2 py-1.5 text-left hover:bg-hover"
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
                className="rounded-lg px-3 py-2 leading-relaxed break-words whitespace-pre-wrap aria-current:bg-secondary"
                data-testid="knowledge-passage"
              >
                {item.heading &&
                  item.heading !== item.title &&
                  page.items[i - 1]?.heading !== item.heading && (
                    <div className="mb-2 font-medium">{item.heading}</div>
                  )}
                <PassageText
                  body={item.body}
                  match={
                    "cid" in location && item.cid === location.cid ? location.match : undefined
                  }
                />
              </div>
            ))}
      </div>
      <div className="flex items-center justify-end gap-1">
        <IconButton
          label={outline ? "上一页" : "上一段"}
          disabled={outline ? !offset : page.focus === 0}
          act={() => (outline ? setOffset(offset - 100) : next(page.focus - 1))}
        >
          <ChevronLeft />
        </IconButton>
        <IconButton
          label={outline ? "下一页" : "下一段"}
          disabled={outline ? chapters?.length !== 100 : !hasNext}
          act={() => (outline ? setOffset(offset + 100) : next(page.focus + 1))}
        >
          <ChevronRight />
        </IconButton>
      </div>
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
      <div className="truncate text-xs text-foreground-subtle" title={url}>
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
        <div className="min-h-0 overflow-y-auto whitespace-pre-wrap break-words leading-6">
          {page.body}
        </div>
      ) : (
        <LoaderCircle aria-label="连接 Tor" className="mx-auto my-5 size-4 animate-spin" />
      )}
    </>
  );
}
