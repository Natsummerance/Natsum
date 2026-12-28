import { useCallback, useEffect, useRef, useState } from "react";
import { Check, Download, LoaderCircle, Trash2, X } from "lucide-react";
import { Button } from "../../../ui/src/components/ui/button.js";
import { Progress } from "../../../ui/src/components/ui/progress.js";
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
  const sequence = useRef(0);
  const busy = data?.stage === "downloading" || data?.stage === "checking";
  const run = useCallback(
    async (
      op: "engines" | "setEngine" | "installEngine" | "removeEngine" | "stopInstall",
      engine?: Engine,
    ) => {
      const ticket = ++sequence.current;
      if (op !== "engines") setPending(true);
      try {
        const next = await call(op, { engine });
        if (ticket === sequence.current) {
          setData(next);
          setError(next.error ?? "");
        }
      } catch (e) {
        if (ticket === sequence.current) setError(message(e));
      } finally {
        if (ticket === sequence.current) setPending(false);
      }
    },
    [call],
  );
  useEffect(() => {
    void run("engines");
    return () => {
      sequence.current++;
    };
  }, [run]);
  useEffect(() => {
    if (!busy || pending) return;
    const timer = window.setInterval(() => void run("engines"), 1200);
    return () => window.clearInterval(timer);
  }, [busy, pending, run]);
  if (!data)
    return error ? <ErrorLine text={error} /> : <LoaderCircle className="size-4 animate-spin" />;
  const engines: Engine[] = data.qwen
    ? ["auto", "qwen", "e5", "lexical"]
    : ["auto", "e5", "lexical"];
  const current = data.selected?.includes("qwen3") ? "qwen" : data.selected ? "e5" : "lexical";
  return (
    <div className="flex flex-col gap-3" data-testid="knowledge-engines">
      <div className="flex flex-wrap gap-x-3 text-ui-sm text-foreground-subtle">
        <span>{data.cores} 核</span>
        {data.memory > 0 && <span>{giga(data.memory)} 内存</span>}
        <span>{giga(data.disk)} 可用</span>
      </div>
      <div className="flex flex-col gap-0.5">
        {engines.map((engine) => {
          const selected = data.choice === engine;
          const download = engine === "e5" && !data.installed;
          return (
            <div key={engine} className="flex items-center gap-1">
              <button
                type="button"
                role="radio"
                aria-checked={selected}
                disabled={pending || download}
                onClick={() => void run("setEngine", engine)}
                className="flex min-h-9 min-w-0 flex-1 items-center gap-2 rounded-lg px-2 text-left hover:bg-hover disabled:text-foreground-subtle"
              >
                <span className="w-4">{selected && <Check className="size-4" />}</span>
                <span className="min-w-0 flex-1 truncate">{names[engine]}</span>
                {engine === data.recommended && (
                  <span className="text-ui-sm text-foreground-subtle">推荐</span>
                )}
                {engine === "auto" && selected && (
                  <span className="truncate text-ui-sm text-foreground-subtle">
                    {names[current]}
                  </span>
                )}
              </button>
              {download && !busy && (
                <Button
                  variant="outline"
                  size="sm"
                  data-testid="knowledge-install"
                  onClick={() => void run("installEngine")}
                  disabled={pending || !data.supported}
                >
                  {data.supported ? (
                    <>
                      <Download />
                      安装 · {mega(data.size)}
                    </>
                  ) : (
                    "设备资源不足"
                  )}
                </Button>
              )}
              {engine === "e5" && data.installed && !confirm && (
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
                    onClick={() => {
                      setConfirm(false);
                      void run("removeEngine");
                    }}
                  >
                    卸载 E5
                  </Button>
                  <IconButton label="取消" act={() => setConfirm(false)}>
                    <X />
                  </IconButton>
                </>
              )}
            </div>
          );
        })}
      </div>
      {busy && (
        <div className="flex items-center gap-3">
          <Progress className="h-1 flex-1" value={(100 * data.downloaded) / data.size} />
          <span className="text-ui-sm tabular-nums text-foreground-subtle">
            {data.stage === "checking" ? "校验中" : mega(data.downloaded) + " / " + mega(data.size)}
          </span>
          <IconButton label="取消安装" act={() => void run("stopInstall")}>
            <X />
          </IconButton>
        </div>
      )}
      <ErrorLine text={error} />
      <TorRow call={call} />
    </div>
  );
}
