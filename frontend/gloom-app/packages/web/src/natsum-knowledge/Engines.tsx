import { useCallback, useEffect, useRef, useState } from "react";
import { Trash2, X } from "lucide-react";
import { Button } from "../../../ui/src/components/ui/button.js";
import { Progress } from "../../../ui/src/components/ui/progress.js";
import { RadioGroup, RadioGroupItem } from "../../../ui/src/components/ui/radio-group.js";
import { type Client, type Engines, type Engine, message } from "./client.js";
import { TorRow } from "./TorRow.js";
import { ErrorLine, IconButton } from "./controls.js";

const names: Record<Engine, string> = {
  auto: "自动选择",
  qwen: "Qwen3 · 8B + 8B",
  e5: "E5 small · FP32",
  lexical: "全文检索",
};
const giga = (value: number) => (value / 1024 ** 3).toFixed(1) + " GB";
const mega = (value: number) => Math.ceil(value / 1024 ** 2) + " MB";

export function EngineSettings({ call }: { call: Client }) {
  const [data, setData] = useState<Engines>();
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const active = useRef<AbortController | null>(null);
  const busy = data?.stage === "downloading" || data?.stage === "checking";
  const run = useCallback(
    async (
      op: "engines" | "setEngine" | "installEngine" | "removeEngine" | "stopInstall",
      engine?: Engine,
    ) => {
      active.current?.abort();
      const request = new AbortController();
      active.current = request;
      if (op !== "engines") setPending(true);
      try {
        const next = await call(op, { engine }, request.signal);
        if (!request.signal.aborted) {
          setData(next);
          setError(next.error ?? "");
        }
      } catch (e) {
        if (!request.signal.aborted) setError(message(e));
      } finally {
        if (!request.signal.aborted) setPending(false);
      }
    },
    [call],
  );
  useEffect(() => {
    void run("engines");
    return () => active.current?.abort();
  }, [run]);
  useEffect(() => {
    if (!busy || pending || error) return;
    // Wait for each response before scheduling the next status request.
    const timer = window.setTimeout(() => void run("engines"), 1200);
    return () => window.clearTimeout(timer);
  }, [busy, pending, error, data, run]);
  const failure = error && (
    <div className="flex min-w-0 items-center justify-between gap-3 px-2">
      <ErrorLine text={error} />
      {(!data || busy) && (
        <Button variant="ghost" disabled={pending} onClick={() => void run("engines")}>
          重试
        </Button>
      )}
    </div>
  );
  if (!data)
    return (
      failure || (
        <div
          role="status"
          aria-label="读取检索设置"
          className="space-y-6 px-2 py-3 motion-safe:animate-pulse"
        >
          <div className="h-4 w-1/3 rounded bg-secondary" />
          <div className="h-4 w-1/2 rounded bg-secondary" />
          <div className="h-4 w-2/5 rounded bg-secondary" />
        </div>
      )
    );
  const engines: Engine[] = ["auto"];
  if (data.qwen || data.choice === "qwen") engines.push("qwen");
  if (data.installed) engines.push("e5");
  engines.push("lexical");
  const current = data.selected?.includes("qwen3") ? "qwen" : data.selected ? "e5" : "lexical";
  const device = [
    data.cores + " 核",
    data.memory > 0 && giga(data.memory) + " 内存",
    giga(data.disk) + " 可用",
  ]
    .filter(Boolean)
    .join(" · ");
  return (
    <div
      className="min-h-0 min-w-0 overflow-y-auto overscroll-contain"
      data-testid="knowledge-engines"
    >
      <RadioGroup
        className="gap-0.5"
        aria-label="本机检索引擎"
        value={data.choice}
        disabled={pending}
        onValueChange={(value) => {
          setConfirm(false);
          void run("setEngine", value as Engine);
        }}
      >
        {engines.map((engine) => {
          const unavailable = engine === "qwen" && !data.qwen;
          const hint = unavailable
            ? "不可用"
            : data.choice === "auto" && engine === current
              ? "使用中"
              : engine === data.recommended && engine !== current
                ? "推荐"
                : "";
          return (
            <div
              key={engine}
              className="flex min-w-0 items-center gap-1 px-2 hover:bg-hover rounded-lg"
            >
              <label
                title={engine === "auto" ? device : names[engine]}
                className="flex min-h-10 min-w-0 flex-1 cursor-pointer items-center gap-3 py-1"
              >
                <RadioGroupItem
                  className="shrink-0"
                  value={engine}
                  disabled={pending || unavailable}
                  aria-label={names[engine]}
                />
                <span className="min-w-0 flex-1 truncate">{names[engine]}</span>
                {hint && (
                  <span className="max-w-[52%] truncate text-ui-sm text-foreground-subtle">
                    {hint}
                  </span>
                )}
              </label>
              {engine === "e5" && !confirm && (
                <IconButton label="卸载 E5" disabled={pending} act={() => setConfirm(true)}>
                  <Trash2 />
                </IconButton>
              )}
              {engine === "e5" && confirm && (
                <>
                  <Button
                    size="sm"
                    variant="destructive"
                    disabled={pending}
                    aria-label="卸载 E5"
                    onClick={() => {
                      setConfirm(false);
                      void run("removeEngine");
                    }}
                  >
                    卸载
                  </Button>
                  <IconButton label="取消" act={() => setConfirm(false)}>
                    <X />
                  </IconButton>
                </>
              )}
            </div>
          );
        })}
      </RadioGroup>
      {busy ? (
        <div className="flex min-h-10 min-w-0 items-center gap-3 px-2">
          <div className="min-w-0 flex-1 space-y-1">
            <div className="flex min-w-0 items-center justify-between gap-2">
              <span className="truncate">{names.e5}</span>
              <span className="shrink-0 text-ui-sm tabular-nums text-foreground-subtle">
                {data.stage === "checking"
                  ? "校验中"
                  : mega(data.downloaded) + " / " + mega(data.size)}
              </span>
            </div>
            <Progress
              aria-label="安装 E5"
              value={data.size ? (100 * data.downloaded) / data.size : 0}
            />
          </div>
          <IconButton label="取消安装" disabled={pending} act={() => void run("stopInstall")}>
            <X />
          </IconButton>
        </div>
      ) : (
        !data.installed &&
        (data.supported || data.size > 0) && (
          <button
            className="flex min-h-10 w-full min-w-0 items-center justify-between gap-2 rounded-lg px-2 text-left enabled:hover:bg-hover focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring disabled:text-foreground-subtle"
            type="button"
            disabled={pending || !data.supported}
            data-testid="knowledge-install"
            onClick={() => void run("installEngine")}
            title={device}
          >
            <span className="truncate">{names.e5}</span>
            {data.supported && data.recommended === "e5" && (
              <span className="mr-auto truncate text-ui-sm text-foreground-subtle">推荐</span>
            )}
            <span className="shrink-0 text-ui-sm">
              {data.supported ? "安装 · " + mega(data.size) : "设备资源不足"}
            </span>
          </button>
        )
      )}
      {failure}
      <TorRow call={call} />
    </div>
  );
}
