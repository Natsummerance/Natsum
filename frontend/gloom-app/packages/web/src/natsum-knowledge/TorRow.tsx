import { useCallback, useEffect, useRef, useState } from "react";
import { Download, Trash2, X } from "lucide-react";
import { Button } from "../../../ui/src/components/ui/button.js";
import { type Client, type TorStatus, message } from "./client.js";
import { ErrorLine, IconButton } from "./controls.js";

export function TorRow({ call }: { call: Client }) {
  const [data, setData] = useState<TorStatus>();
  const [error, setError] = useState("");
  const [waiting, setWaiting] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const revision = useRef(0);
  const invoke = useCallback(
    async (op: "tor" | "installTor" | "startTor" | "stopTor" | "removeTor") => {
      const tag = ++revision.current;
      if (op !== "tor") setWaiting(true);
      try {
        const status = await call(op);
        if (tag === revision.current) {
          setData(status);
          setError(status.error ?? "");
        }
      } catch (e) {
        if (tag === revision.current) setError(message(e));
      } finally {
        if (tag === revision.current) setWaiting(false);
      }
    },
    [call],
  );
  useEffect(() => {
    void invoke("tor");
    return () => {
      revision.current++;
    };
  }, [invoke]);
  useEffect(() => {
    if (!data || waiting || data.stage === "error" || data.stage === "idle") return;
    const id = window.setTimeout(() => void invoke("tor"), data.stage === "ready" ? 5000 : 1200);
    return () => window.clearTimeout(id);
  }, [invoke, data, waiting]);
  if (!data?.supported) return <ErrorLine text={error} />;
  const busy = ["downloading", "checking", "connecting", "ready"].includes(data.stage);
  return (
    <>
      <div
        data-testid="knowledge-tor"
        className="flex items-center gap-2 border-t border-border pt-3"
      >
        <span className="min-w-0 flex-1 pl-2">Tor</span>
        {busy ? (
          <>
            <span className="text-ui-sm tabular-nums text-foreground-subtle">
              {data.stage === "ready"
                ? "已连接"
                : data.stage === "connecting"
                  ? "连接中 · " + data.progress + "%"
                  : data.stage === "checking"
                    ? "校验中"
                    : "下载中 · " + Math.floor((data.downloaded / data.size) * 100) + "%"}
            </span>
            <IconButton
              label={data.installed ? "断开" : "取消安装"}
              act={() => void invoke("stopTor")}
            >
              <X />
            </IconButton>
          </>
        ) : !data.installed ? (
          <Button
            variant="outline"
            size="sm"
            disabled={waiting}
            onClick={() => void invoke("installTor")}
          >
            <Download />
            安装 · {Math.ceil(data.size / 1024 ** 2)} MB
          </Button>
        ) : confirm ? (
          <>
            <Button
              size="sm"
              variant="destructive"
              disabled={waiting}
              onClick={() => {
                setConfirm(false);
                void invoke("removeTor");
              }}
            >
              卸载 Tor
            </Button>
            <IconButton label="取消" act={() => setConfirm(false)}>
              <X />
            </IconButton>
          </>
        ) : (
          <>
            <Button
              size="sm"
              variant="outline"
              disabled={waiting}
              onClick={() => void invoke("startTor")}
            >
              连接
            </Button>
            <IconButton label="卸载 Tor" act={() => setConfirm(true)}>
              <Trash2 />
            </IconButton>
          </>
        )}
      </div>
      <ErrorLine text={error} />
    </>
  );
}
