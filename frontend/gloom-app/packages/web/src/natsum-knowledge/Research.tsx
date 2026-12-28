import { useEffect, useRef, useState } from "react";
import { ExternalLink, Globe, LoaderCircle, Search, SlidersHorizontal } from "lucide-react";
import { Button } from "../../../ui/src/components/ui/button.js";
import { Checkbox } from "../../../ui/src/components/ui/checkbox.js";
import { Input } from "../../../ui/src/components/ui/input.js";
import { Textarea } from "../../../ui/src/components/ui/textarea.js";
import { type Client, type WebItem, message } from "./client.js";
import { ErrorLine, IconButton } from "./controls.js";

export function Research({
  call,
  book,
  done,
  initial = "",
}: {
  call: Client;
  book: string;
  done: () => void;
  initial?: string;
}) {
  const [value, setValue] = useState(initial);
  const [scope, setScope] = useState("");
  const [tor, setTor] = useState(false);
  const [browser, setBrowser] = useState(false);
  const [onion, setOnion] = useState(false);
  useEffect(() => {
    const request = new AbortController();
    void call("browser", {}, request.signal).then(
      (status) => {
        if (!request.signal.aborted) setBrowser(status.enabled);
      },
      () => undefined,
    );
    void call("tor", {}, request.signal).then(
      (status) => {
        if (!request.signal.aborted) setTor(status.installed);
      },
      () => undefined,
    );
    return () => request.abort();
  }, [call]);
  const [advanced, setAdvanced] = useState(!!initial);
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [rows, setRows] = useState<WebItem[]>();
  const [checked, setChecked] = useState(new Set<string>());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), []);
  const query = value.trim();
  const urls = /^https?:\/\//i.test(query) ? query.split(/\s+/) : [];
  const sites = scope
    .trim()
    .split(/[\s,，]+/)
    .filter(Boolean);
  const reset = () => {
    pending.current?.abort();
    setBusy(false);
    setRows(undefined);
    setChecked(new Set());
    setError("");
  };
  const canBrowse =
    browser && !onion && urls.length === 1 && !/\.onion(?:[/:?#]|$)/i.test(urls[0]!);
  const submit = async (collect = false, viaBrowser = false) => {
    const request = new AbortController();
    pending.current?.abort();
    pending.current = request;
    setBusy(true);
    setError("");
    try {
      if (viaBrowser && canBrowse) {
        await call("browserImport", { book, url: urls[0] }, request.signal);
        if (!request.signal.aborted) done();
      } else if (onion && !urls.length && !collect) {
        const next = await call("onionSearch", { query }, request.signal);
        if (!request.signal.aborted) {
          setRows(next.items);
          setChecked(new Set());
        }
      } else if (urls.length || collect) {
        const routeTor = onion || urls.some((url) => /\.onion(?:[/:?#]|$)/i.test(url));
        if (routeTor && !tor) throw new Error("请在检索设置中安装 Tor");
        const range =
          !routeTor && urls.length === 1 && advanced && (start || end)
            ? { fromChapter: Number(start || 1), toChapter: Number(end || start) }
            : {};
        await call(
          "collect",
          {
            book,
            ...(urls.length
              ? { urls, ...range }
              : checked.size
                ? { urls: Array.from(checked) }
                : { query }),
            onion: routeTor,
            ...(!routeTor && advanced && sites.length ? { sites } : {}),
          },
          request.signal,
        );
        if (!request.signal.aborted) done();
      } else {
        const next = await call(
          "discover",
          { query, sites: advanced ? sites : [], limit: 12 },
          request.signal,
        );
        if (!request.signal.aborted) {
          setRows(next.items);
          setChecked(new Set());
        }
      }
    } catch (e) {
      if (!request.signal.aborted) setError(message(e));
    } finally {
      if (!request.signal.aborted) setBusy(false);
    }
  };
  return (
    <>
      <form
        className="flex flex-col gap-2"
        onSubmit={(event) => {
          event.preventDefault();
          if (query && !busy) void submit();
        }}
      >
        <div className="flex items-center gap-1">
          <Textarea
            className="min-h-9 flex-1 resize-none"
            rows={1}
            aria-label="搜索词或网页链接"
            placeholder="搜索词或网页链接"
            value={value}
            data-testid="knowledge-web-query"
            disabled={busy && !!urls.length}
            onChange={(e) => {
              reset();
              setValue(e.target.value);
            }}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault();
                if (query && !busy) void submit();
              }
            }}
          />
          {tor && (
            <Button
              type="button"
              aria-pressed={onion}
              variant={onion ? "secondary" : "ghost"}
              onClick={() => {
                setOnion(!onion);
                setAdvanced(false);
                reset();
              }}
            >
              Tor
            </Button>
          )}
          {!onion && (
            <IconButton
              label="限定范围"
              act={() => {
                setAdvanced(!advanced);
                reset();
              }}
            >
              <SlidersHorizontal />
            </IconButton>
          )}
          {!urls.length && (
            <Button
              type="submit"
              variant="secondary"
              size="icon"
              aria-label="搜索网页"
              disabled={!query || busy}
            >
              {busy ? <LoaderCircle className="animate-spin" /> : <Search />}
            </Button>
          )}
        </div>
        {advanced && (
          <div className="flex flex-wrap items-center gap-2">
            <Input
              className="min-w-32 flex-1"
              placeholder="限定域名"
              aria-label="限定域名"
              value={scope}
              onChange={(e) => {
                reset();
                setScope(e.target.value);
              }}
            />
            {urls.length === 1 && (
              <>
                <Input
                  className="w-20"
                  placeholder="起始章"
                  aria-label="起始章节"
                  type="number"
                  min={1}
                  value={start}
                  onChange={(e) => setStart(e.target.value)}
                />
                <span>至</span>
                <Input
                  className="w-20"
                  placeholder="结束章"
                  aria-label="结束章节"
                  type="number"
                  min={1}
                  value={end}
                  onChange={(e) => setEnd(e.target.value)}
                />
              </>
            )}
          </div>
        )}
      </form>
      <ErrorLine text={error} />
      <div className="min-h-0 overflow-y-auto">
        {rows?.map((item) => (
          <div
            key={item.url}
            className="flex items-center gap-3 rounded-lg px-1 py-2 hover:bg-hover"
          >
            <label className="flex min-w-0 flex-1 cursor-pointer items-center gap-3">
              <Checkbox
                checked={checked.has(item.url)}
                onCheckedChange={(on) =>
                  setChecked((previous) => {
                    const next = new Set(previous);
                    if (on) next.add(item.url);
                    else next.delete(item.url);
                    return next;
                  })
                }
              />
              <div className="min-w-0">
                <div className="truncate font-medium" title={item.title}>
                  {item.title}
                </div>
                <div className="line-clamp-2 text-ui-sm text-foreground-subtle">
                  {item.snippet || item.url}
                </div>
              </div>
            </label>
            <Button variant="ghost" size="icon" asChild>
              <a href={item.url} title={new URL(item.url).hostname} aria-label="查看来源">
                <ExternalLink />
              </a>
            </Button>
          </div>
        ))}
        {rows?.length === 0 && (
          <p className="py-6 text-center text-foreground-subtle">未找到匹配网页</p>
        )}
      </div>
      <div className="flex justify-end gap-2">
        {canBrowse && !advanced && (
          <IconButton
            label="用已登录的浏览器导入"
            disabled={busy}
            testId="browser-import"
            act={() => void submit(true, true)}
          >
            <Globe />
          </IconButton>
        )}
        {busy && (
          <Button variant="ghost" onClick={reset}>
            取消
          </Button>
        )}
        <Button
          disabled={!query || busy || (onion && !urls.length && !checked.size)}
          data-testid="knowledge-save-web"
          onClick={() => void submit(true)}
        >
          {urls.length
            ? "导入"
            : checked.size
              ? "导入 " + checked.size + " 项"
              : onion
                ? "导入"
                : "深度收集"}
        </Button>
      </div>
    </>
  );
}
