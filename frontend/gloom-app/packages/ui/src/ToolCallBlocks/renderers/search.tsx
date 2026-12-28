import { SearchIcon } from "lucide-react";
import { useMemo } from "react";
import { useGloomIntl } from "@/i18n/IntlProvider.js";
import { ToolSnapshotFieldNotice } from "@/ToolCallBlocks/ToolSnapshotFieldNotice.js";
import { ToolLayout } from "../ToolLayout.js";
import type { ToolCallBlockRenderContext } from "../shared.js";

const SEARCH_TOOL_ICON = <SearchIcon className="size-4 shrink-0 text-foreground-subtle" />;

type IntlLike = {
  formatMessage: (descriptor: { id: string }, values?: Record<string, string>) => string;
};

function isPlainRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function getSearchPrimaryText(intl: IntlLike, input: unknown): string {
  if (typeof input === "string") {
    const trimmed = input.trim();
    return trimmed.length > 0
      ? intl.formatMessage({ id: "chat.toolCall.search.findWithQuery" }, { query: trimmed })
      : intl.formatMessage({ id: "chat.toolCall.search.find" });
  }

  if (!isPlainRecord(input)) {
    return intl.formatMessage({ id: "chat.toolCall.search.find" });
  }

  const parsedCmd = input.parsed_cmd;
  if (Array.isArray(parsedCmd)) {
    for (const item of parsedCmd) {
      if (!isPlainRecord(item) || typeof item.type !== "string") {
        continue;
      }

      if (item.type === "list_files") {
        const cwd =
          typeof input.cwd === "string" && input.cwd.trim().length > 0
            ? input.cwd.trim().replace(/\/+$/, "")
            : undefined;
        return cwd
          ? intl.formatMessage({ id: "chat.toolCall.search.listIn" }, { cwd })
          : intl.formatMessage({ id: "chat.toolCall.search.list" });
      }

      if (item.type === "search" || item.type === "grep" || item.type === "glob") {
        const candidate =
          typeof item.pattern === "string"
            ? item.pattern.trim()
            : typeof item.query === "string"
              ? item.query.trim()
              : typeof item.path === "string"
                ? item.path.trim()
                : "";
        return candidate.length > 0
          ? intl.formatMessage({ id: "chat.toolCall.search.findWithQuery" }, { query: candidate })
          : intl.formatMessage({ id: "chat.toolCall.search.find" });
      }
    }
  }

  for (const key of [
    "search_query",
    "searchQuery",
    "query",
    "pattern",
    "path",
    // WebFetch 同时带 url 和 prompt 时，权限/工具摘要展示 prompt 会遮住真正需要用户确认的目标地址。
    "url",
    "prompt",
    "target",
    "name",
  ] as const) {
    const candidate = input[key];
    if (typeof candidate !== "string") {
      continue;
    }

    const trimmed = candidate.trim();
    if (trimmed.length > 0) {
      return intl.formatMessage({ id: "chat.toolCall.search.findWithQuery" }, { query: trimmed });
    }
  }

  return intl.formatMessage({ id: "chat.toolCall.search.find" });
}

const researchLabels = new Map([
  ["knowledge_search", "检索知识库"],
  ["knowledge_read", "查阅原文"],
  ["knowledge_collect", "收集资料"],
  ["browser_search", "查阅网页"],
  ["web_research", "深度检索"],
  ["onion_research", "Tor 检索"],
]);

function researchTitle(input: unknown) {
  if (!isPlainRecord(input) || typeof input.natsumResearch !== "string") return;
  const label = researchLabels.get(input.natsumResearch);
  if (!label) return;
  const target = [input.query, input.name, input.book, input.url].find(
    (v): v is string => typeof v === "string" && v.length > 0 && !/^[a-f0-9]{24,32}$/.test(v),
  );
  return target ? label + " · " + target : label;
}

function researchDetails(output: unknown) {
  if (typeof output !== "string") return null;
  let result: unknown;
  try {
    result = JSON.parse(output);
  } catch {
    return null;
  }
  if (!isPlainRecord(result)) return null;
  const rows = result.items ?? result.sources ?? result.links;
  if (!Array.isArray(rows)) return null;
  const items = rows.filter(isPlainRecord).slice(0, 16);
  if (!items.length) return null;
  return (
    <div className="flex max-h-52 flex-col gap-1 overflow-y-auto px-2 py-1 select-text">
      {items.map((item, index) => {
        const title = [item.title, item.location].filter((x) => typeof x === "string").join(" · ");
        const ref =
          typeof item.ref === "string" && /^#natsum-source-[a-f0-9]{24}$/.test(item.ref)
            ? item.ref
            : typeof item.url === "string" &&
                /^https?:\/\//.test(item.url) &&
                !item.url.includes(".onion")
              ? item.url
              : null;
        const body = item.excerpt ?? item.body;
        return (
          <div key={index} className="min-w-0 shrink-0 py-1">
            {ref ? (
              <a className="block truncate text-foreground hover:underline" href={ref}>
                {title || ref}
              </a>
            ) : (
              <div className="truncate">{title}</div>
            )}
            {typeof body === "string" && (
              <div className="line-clamp-2 text-ui-sm text-foreground-subtle">{body}</div>
            )}
          </div>
        );
      })}
    </div>
  );
}

export function SearchToolCallBlock(context: ToolCallBlockRenderContext) {
  const { intl } = useGloomIntl();
  const title = researchTitle(context.toolCallNode.toolCall.input);
  return (
    <SearchToolCallLayout
      {...context}
      {...(title ? { kindLabelOverride: "", titleOverride: title } : {})}
      searchPrimaryText={title ?? getSearchPrimaryText(intl, context.toolCallNode.toolCall.input)}
    />
  );
}

export function ToolSearchToolCallBlock(context: ToolCallBlockRenderContext) {
  const { intl } = useGloomIntl();
  const { input } = context.toolCallNode.toolCall;
  const query = isPlainRecord(input) && typeof input.query === "string" ? input.query.trim() : "";
  const selection = /^select:(.+)$/i.exec(query);
  const label = selection
    ? selection[1]!
        .split(",")
        .map((name) => name.trim())
        .filter(Boolean)
        .join(", ")
    : query;
  const searchPrimaryText = label
    ? intl.formatMessage({ id: "chat.toolCall.search.toolsWithQuery" }, { query: label })
    : intl.formatMessage({ id: "chat.toolCall.search.tools" });
  return (
    <SearchToolCallLayout
      {...context}
      searchPrimaryText={searchPrimaryText}
      kindLabelOverride=""
      titleOverride="ToolSearch"
      hideSnapshotNotice
    />
  );
}

function SearchToolCallLayout(
  context: ToolCallBlockRenderContext & {
    searchPrimaryText: string;
    titleOverride?: string;
    hideSnapshotNotice?: boolean;
  },
) {
  const { intl } = useGloomIntl();
  const { toolCallNode, isRunning, statusLabel, errorText } = context;
  const { toolCall } = toolCallNode;
  const { searchPrimaryText } = context;
  const details = useMemo(
    () => (researchTitle(toolCall.input) ? researchDetails(toolCall.output) : null),
    [toolCall.input, toolCall.output],
  );
  const primaryText = useMemo(
    () => <span className="truncate">{searchPrimaryText}</span>,
    [searchPrimaryText],
  );

  return (
    <>
      <ToolLayout
        toolId={toolCall.toolId}
        icon={SEARCH_TOOL_ICON}
        showIcon={context.showIcon !== false}
        canToggle={!!details}
        kindLabel={
          context.kindLabelOverride ??
          intl.formatMessage({
            id: isRunning ? "chat.toolCall.search.searching" : "chat.toolCall.search.searched",
          })
        }
        sourceLabel={context.sourceLabel}
        // search 的主文本直接拼成一句完整摘要，不再拆 secondaryText；
        // 这样能避免 title 干扰，也更适合列表/目录查询这类操作。
        primaryText={primaryText}
        statusLabel={statusLabel}
        statusTooltip={toolCall.status === "failed" ? errorText : undefined}
        showFailureStatus={toolCall.status === "failed"}
        isRunning={isRunning}
        title={context.titleOverride ?? toolCall.title}
        content={details}
      />
      {!context.hideSnapshotNotice && (
        <ToolSnapshotFieldNotice
          refs={toolCall.snapshotRefs ?? []}
          onLoadFullToolCallFields={
            context.onLoadFullToolCallFields
              ? () => context.onLoadFullToolCallFields?.(toolCall.toolId)
              : undefined
          }
        />
      )}
    </>
  );
}
