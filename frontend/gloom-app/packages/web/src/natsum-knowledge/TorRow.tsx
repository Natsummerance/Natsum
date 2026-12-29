import { useCallback, useEffect, useRef, useState } from "react";
import { Trash2, X } from "lucide-react";
import { Button } from "../../../ui/src/components/ui/button.js";
import { type Client, type TorStatus, message } from "./client.js";
import { ErrorLine, IconButton } from "./controls.js";

export function TorRow({ call }: { call: Client }) {
  const [data, setData] = useState<TorStatus>();
  const [error, setError] = useState("");
  const [waiting, setWaiting] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const active = useRef<AbortController | null>(null);
  const invoke = useCallback(
    async (op: "tor" | "installTor" | "startTor" | "stopTor" | "removeTor") => {
      active.current?.abort();
      const request = new AbortController();
      active.current = request;
      if (op !== "tor") setWaiting(true);
      try {
        const status = await call(op, {}, request.signal);
        if (!request.signal.aborted) {
          setData(status);
          setError(status.error ?? "");
        }
      } catch (e) {
        if (!request.signal.aborted) setError(message(e));
      } finally {
        if (!request.signal.aborted) setWaiting(false);
      }
    },
    [call],
  );
  useEffect(() => {
    void invoke("tor");
    return () => active.current?.abort();
  }, [invoke]);
  useEffect(() => {
    if (!data || waiting || error || data.stage === "error" || data.stage === "idle") return;
    const id = window.setTimeout(() => void invoke("tor"), data.stage === "ready" ? 5000 : 1200);
    return () => window.clearTimeout(id);
  }, [invoke, data, waiting, error]);
  if (!data?.supported)
    return error ? (
      <div className="flex min-w-0 items-center justify-between gap-3 px-2">
        <ErrorLine text={error} />
        <Button variant="ghost" onClick={() => void invoke("tor")}>
          重试
        </Button>
      </div>
    ) : null;
  const installing = data.stage === "downloading" || data.stage === "checking";
  const connected = data.stage === "ready" || data.stage === "connecting";
  const busy = installing || connected;
  const op = busy ? "stopTor" : data.installed ? "startTor" : "installTor";
  const action = installing ? "取消安装" : connected ? "断开" : data.installed ? "连接" : "安装";
  const size = Math.ceil(data.size / 1024 ** 2) + " MB";
  const status =
    data.stage === "ready"
      ? "已连接"
      : data.stage === "connecting"
        ? "连接中 · " + data.progress + "%"
        : data.stage === "checking"
          ? "校验中"
          : installing && data.size
            ? "下载中 · " + Math.floor((data.downloaded / data.size) * 100) + "%"
            : !data.installed
              ? size
              : "";
  return (
    <>
      <div
        data-testid="knowledge-tor"
        className="flex min-h-10 min-w-0 items-center gap-1 rounded-lg px-2 hover:bg-hover"
      >
        {confirm && data.installed && !busy ? (
          <>
            <span className="min-w-0 flex-1">Tor</span>
            <Button
              size="sm"
              variant="destructive"
              disabled={waiting}
              aria-label="卸载 Tor"
              onClick={() => {
                setConfirm(false);
                void invoke("removeTor");
              }}
            >
              卸载
            </Button>
            <IconButton label="取消" act={() => setConfirm(false)}>
              <X />
            </IconButton>
          </>
        ) : (
          <>
            <button
              type="button"
              className="flex min-h-10 min-w-0 flex-1 items-center gap-3 rounded-lg text-left focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring disabled:opacity-50"
              aria-label={data.installed || busy ? action : "安装 · " + size}
              aria-busy={waiting}
              title={"Tor · " + data.version}
              disabled={waiting}
              onClick={() => void invoke(op)}
            >
              <span className="min-w-0 flex-1">Tor</span>
              {busy && status && (
                <span className="truncate text-ui-sm tabular-nums text-foreground-subtle">
                  {status}
                </span>
              )}
              <span className="shrink-0 text-ui-sm">
                {!data.installed && !busy ? "安装 · " + size : action}
              </span>
            </button>
            {data.installed && !busy && (
              <IconButton label="卸载 Tor" disabled={waiting} act={() => setConfirm(true)}>
                <Trash2 />
              </IconButton>
            )}
          </>
        )}
      </div>
      <ErrorLine text={error} />
    </>
  );
}
