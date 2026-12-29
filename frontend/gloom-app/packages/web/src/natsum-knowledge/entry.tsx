import { useEffect, useRef, useState } from "react";
import { Library } from "lucide-react";
import { client } from "./client.js";
import type { KnowledgeScope, NatsumKnowledgeContract } from "./contract.js";
import { KnowledgeDesk } from "./KnowledgeDesk.js";

const onionEvent = "natsum:open-onion";
export function routeOnion(href: string): boolean {
  let target: URL;
  try {
    target = new URL(href);
  } catch {
    return false;
  }
  if (!/\.onion\.?$/i.test(target.hostname)) return false;
  if (["http:", "https:"].includes(target.protocol)) {
    window.dispatchEvent(new CustomEvent(onionEvent, { detail: target.href }));
  }
  return true;
}

const citation = /^#natsum-source-([a-f0-9]{24}(?:[a-f0-9]{8})?)$/;
export function useKnowledge(scope?: KnowledgeScope): NatsumKnowledgeContract {
  const workspace = scope?.workspace;
  const sessionId = scope?.sessionId;
  const key = workspace && sessionId ? JSON.stringify([workspace, sessionId]) : "";
  const selectionEpoch = useRef(0);
  const [active, setActive] = useState<{ key: string; selected: boolean }>();
  const [opened, setOpened] = useState<{ key: string; cid?: string; onion?: string }>();
  useEffect(() => {
    if (!workspace || !sessionId) return;
    const request = new AbortController();
    const update = () => {
      const epoch = ++selectionEpoch.current;
      void client({ workspace, sessionId })("selection", {}, request.signal).then(
        (selection) => {
          if (!request.signal.aborted && epoch === selectionEpoch.current) setActive({ key, selected: !!selection });
        },
        () => undefined,
      );
    };
    update();
    const handle = (event: MouseEvent) => {
      const link = event.target instanceof Element ? event.target.closest("a[href]") : null;
      const id = citation.exec(link?.getAttribute("href") ?? "")?.[1];
      if (!id) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      setOpened({ key, cid: id });
    };
    const onion = (event: Event) => {
      if (event instanceof CustomEvent && typeof event.detail === "string") {
        setOpened({ key, onion: event.detail });
      }
    };
    window.addEventListener(onionEvent, onion);
    document.addEventListener("click", handle, true);
    window.addEventListener("focus", update);
    return () => {
      request.abort();
      window.removeEventListener(onionEvent, onion);
      document.removeEventListener("click", handle, true);
      window.removeEventListener("focus", update);
    };
  }, [workspace, sessionId, key, scope?.collectionRevision]);
  if (!key || !scope) return { dialog: null };
  return {
    action: {
      id: "knowledge",
      label: "知识库",
      checked: active?.key === key && active.selected,
      icon: <Library className="size-4 shrink-0" />,
      onSelect: () => setOpened({ key }),
    },
    dialog:
      opened?.key === key ? (
        <KnowledgeDesk
          key={JSON.stringify([key, opened.cid, opened.onion])}
          scope={scope}
          initialCid={opened.cid}
          onion={opened.onion}
          onSelect={(selected) => {
            ++selectionEpoch.current;
            setActive({ key, selected });
          }}
          close={() => setOpened(undefined)}
        />
      ) : null,
  };
}
