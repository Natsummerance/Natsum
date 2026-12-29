import { useEffect, useRef, useState } from "react";
import { ExternalLink, Globe, Search, SlidersHorizontal, X } from "lucide-react";
import { Button } from "../../../ui/src/components/ui/button.js";
import { Checkbox } from "../../../ui/src/components/ui/checkbox.js";
import { Input } from "../../../ui/src/components/ui/input.js";
import { Textarea } from "../../../ui/src/components/ui/textarea.js";
import { type Client, type WebItem, message } from "./client.js";
import { ErrorLine, IconButton } from "./controls.js";

function hostname(url: string) {
  try {
    return new URL(url).hostname.replace(/\.$/, "");
  } catch {
    return "";
  }
}

function chapterRange(start: string, end: string) {
  if (!start && !end) return {};
  const first = start.trim().normalize("NFKC") || "1";
  const last = end.trim().normalize("NFKC") || first;
  const fromChapter = Number(first);
  const toChapter = Number(last);
  if (
    !/^\d+$/.test(first) ||
    !/^\d+$/.test(last) ||
    !Number.isSafeInteger(fromChapter) ||
    !Number.isSafeInteger(toChapter) ||
    fromChapter < 1 ||
    toChapter < fromChapter
  )
    throw new Error("请检查起止章号");
  if (toChapter - fromChapter >= 300) throw new Error("一次最多导入 300 章");
  return { fromChapter, toChapter };
}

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
  const [working, setWorking] = useState<"search" | "import">();
  const busy = !!working;
  const saving = working === "import";
  const [error, setError] = useState("");
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), []);
  const query = value.trim();
  const urls = /^https?:\/\//i.test(query) ? query.split(/\s+/) : [];
  const throughTor = onion || urls.some((url) => /\.onion$/i.test(hostname(url)));
  const filters = advanced && !throughTor;
  const sites = scope
    .trim()
    .split(/[\s,，]+/)
    .filter(Boolean);
  const reset = () => {
    pending.current?.abort();
    setWorking(undefined);
    setRows(undefined);
    setChecked(new Set());
    setError("");
  };
  const canBrowse = browser && !throughTor && urls.length === 1 && !!hostname(urls[0]!);
  const submit = async (collect = false, viaBrowser = false) => {
    if (!query || busy) return;
    const request = new AbortController();
    pending.current?.abort();
    pending.current = request;
    setWorking(collect || urls.length ? "import" : "search");
    setError("");
    try {
      if (throughTor && !tor) throw new Error("请在检索设置中安装 Tor");
      if (throughTor && urls.some((url) => !/\.onion$/i.test(hostname(url))))
        throw new Error("请分开导入普通网页和 Tor 网页");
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
        const range = filters && urls.length === 1 ? chapterRange(start, end) : {};
        await call(
          "collect",
          {
            book,
            ...(urls.length
              ? { urls, ...range }
              : checked.size
                ? { urls: Array.from(checked) }
                : { query }),
            onion: throughTor,
            ...(filters && sites.length ? { sites } : {}),
          },
          request.signal,
        );
        if (!request.signal.aborted) done();
      } else {
        const next = await call(
          "discover",
          { query, sites: filters ? sites : [], limit: 12 },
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
      if (!request.signal.aborted) setWorking(undefined);
    }
  };
  return (
    <form
      className="flex min-h-0 min-w-0 flex-col gap-3"
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
    >
      <div className="flex min-w-0 shrink-0 items-center gap-1">
        <Textarea
          className="max-h-[min(8rem,24dvh)] min-h-9 min-w-0 flex-1 overflow-y-auto"
          rows={1}
          aria-label="搜索词或网页链接"
          placeholder="搜索词或网页链接"
          value={value}
          data-testid="knowledge-web-query"
          disabled={saving}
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
        {tor && (!urls.length || onion) && (
          <Button
            type="button"
            aria-pressed={onion}
            disabled={saving}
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
        {!throughTor && (
          <IconButton
            label="限定范围"
            disabled={saving}
            act={() => {
              setAdvanced(!advanced);
              reset();
            }}
          >
            <SlidersHorizontal />
          </IconButton>
        )}
        {working === "search" ? (
          <IconButton label="取消" act={reset}>
            <X />
          </IconButton>
        ) : (
          !urls.length && (
            <Button
              type="submit"
              variant="secondary"
              size="icon"
              aria-label="搜索网页"
              disabled={!query || busy}
            >
              <Search />
            </Button>
          )
        )}
      </div>
      {filters && (
        <div className="flex min-w-0 shrink-0 flex-col gap-2 sm:flex-row">
          <Input
            className="min-w-0 sm:flex-1"
            placeholder="限定域名"
            aria-label="限定域名"
            value={scope}
            disabled={saving}
            onChange={(e) => {
              reset();
              setScope(e.target.value);
            }}
          />
          {urls.length === 1 && (
            <div className="flex min-w-0 items-center gap-2 sm:w-52">
              <Input
                className="min-w-0 flex-1"
                placeholder="起始章"
                aria-label="起始章节"
                inputMode="numeric"
                disabled={saving}
                value={start}
                onChange={(e) => {
                  reset();
                  setStart(e.target.value);
                }}
              />
              <span aria-hidden className="text-foreground-subtle">
                –
              </span>
              <Input
                className="min-w-0 flex-1"
                placeholder="结束章"
                aria-label="结束章节"
                inputMode="numeric"
                disabled={saving}
                value={end}
                onChange={(e) => {
                  reset();
                  setEnd(e.target.value);
                }}
              />
            </div>
          )}
        </div>
      )}
      <ErrorLine text={error} />
      {working === "search" ? (
        <div
          role="status"
          aria-label="搜索中"
          className="min-h-0 space-y-5 overflow-hidden px-2 py-2 motion-safe:animate-pulse"
        >
          {[0, 1, 2].map((n) => (
            <div key={n} className="space-y-2">
              <div className="h-3 w-2/5 rounded bg-secondary" />
              <div className="h-3 w-5/6 rounded bg-secondary" />
            </div>
          ))}
        </div>
      ) : (
        rows && (
          <div className="min-h-0 min-w-0 overflow-y-auto overscroll-contain">
            {rows.map((item) => (
              <div
                key={item.url}
                className="flex min-w-0 items-center gap-1 rounded-lg px-2 hover:bg-hover"
              >
                <label className="flex min-w-0 flex-1 cursor-pointer items-center gap-3 py-2.5">
                  <Checkbox
                    checked={checked.has(item.url)}
                    aria-label={item.title || item.url}
                    disabled={saving}
                    onCheckedChange={(on) =>
                      setChecked((previous) => {
                        const next = new Set(previous);
                        if (on) next.add(item.url);
                        else next.delete(item.url);
                        return next;
                      })
                    }
                  />
                  <span className="min-w-0 flex-1">
                    <span className="flex min-w-0 items-baseline gap-2">
                      <span
                        className="min-w-0 flex-1 truncate font-medium"
                        title={item.title || item.url}
                      >
                        {item.title || item.url}
                      </span>
                      <span className="max-w-[42%] truncate text-ui-sm text-foreground-subtle">
                        {hostname(item.url)}
                      </span>
                    </span>
                    {item.snippet && item.snippet !== item.title && (
                      <span className="mt-0.5 line-clamp-2 text-ui-sm text-foreground-subtle [overflow-wrap:anywhere]">
                        {item.snippet}
                      </span>
                    )}
                  </span>
                </label>
                <Button variant="ghost" size="icon" className="text-foreground-subtle" asChild>
                  <a href={item.url} title={item.url} aria-label="查看来源">
                    <ExternalLink />
                  </a>
                </Button>
              </div>
            ))}
            {!rows.length && (
              <p className="py-6 text-center text-foreground-subtle">未找到匹配网页</p>
            )}
          </div>
        )
      )}
      {query && working !== "search" && (!throughTor || !!urls.length || !!checked.size) && (
        <div className="flex shrink-0 items-center justify-end gap-2">
          {canBrowse && !filters && (
            <IconButton
              label="用已登录的浏览器导入"
              disabled={busy}
              testId="browser-import"
              act={() => void submit(true, true)}
            >
              <Globe />
            </IconButton>
          )}
          {saving && (
            <Button
              type="button"
              variant="ghost"
              onClick={() => {
                pending.current?.abort();
                setWorking(undefined);
              }}
            >
              取消
            </Button>
          )}
          <Button
            type={urls.length ? "submit" : "button"}
            disabled={busy}
            data-testid="knowledge-save-web"
            onClick={urls.length ? undefined : () => void submit(true)}
          >
            {saving
              ? "提交中"
              : urls.length
                ? "导入"
                : checked.size
                  ? "导入 " + checked.size + " 项"
                  : "深度收集"}
          </Button>
        </div>
      )}
    </form>
  );
}
