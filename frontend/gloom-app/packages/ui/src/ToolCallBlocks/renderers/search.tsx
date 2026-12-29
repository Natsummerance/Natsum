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

const sourceRef = /^#natsum-source-([a-f0-9]{24}(?:[a-f0-9]{8})?)$/;

function researchDetails(input: unknown, raw: unknown, output: unknown) {
  // Only local tools can supply reader links. A WebSearch argument or a
  // reference embedded in a web excerpt is never a local citation.
  if (!isPlainRecord(raw) || typeof raw.toolName !== "string" || !isPlainRecord(input)) return null;
  const tool = /^(?:mcp__natsum_host__|natsum_host[_./:])([a-z_]+)$/.exec(
    raw.toolName.toLowerCase(),
  )?.[1];
  if (!tool || tool !== input.natsumResearch || !researchLabels.has(tool)) return null;
  if (typeof output !== "string") return null;
  let result: unknown;
  try {
    result = JSON.parse(output);
  } catch {
    return null;
  }
  if (!isPlainRecord(result)) return null;
  const local = tool.startsWith("knowledge_");
  const items = new Map<string, { title: string; body: string; related: boolean }>();
  const text = (value: unknown) => (typeof value === "string" ? value.trim() : "");
  const add = (row: unknown) => {
    if (!isPlainRecord(row)) return;
    let ref = "";
    if (local && row.ref !== undefined) {
      if (typeof row.ref !== "string") return;
      const cid = sourceRef.exec(row.ref)?.[1];
      if (!cid || (row.cid !== undefined && row.cid !== cid)) return;
      ref = row.ref;
    } else if (typeof row.url === "string" && /^https?:\/\//.test(row.url)) {
      try {
        const url = new URL(row.url);
        if (!url.username && !url.password && !/\.onion\.?$/i.test(url.hostname)) ref = url.href;
      } catch {
        return;
      }
    }
    const title = text(row.title) || text(row.heading);
    const location =
      text(row.location) ||
      (!title && typeof row.seq === "number" ? "第 " + (row.seq + 1) + " 段" : "");
    const label = [title, location].filter(Boolean).join(" · ");
    const body = text(row.excerpt) || text(row.body);
    if (!ref && !label && !body) return;
    const key = ref || "text:" + label + "\n" + body;
    const previous = items.get(key);
    if (previous) {
      if (row.related === true) previous.related = true;
      return;
    }
    if (items.size < 16) {
      items.set(key, {
        title: label || (ref && (local ? "原文" : ref)),
        body,
        related: row.related === true,
      });
    }
  };
  const addRows = (rows: unknown) => {
    if (Array.isArray(rows)) rows.forEach(add);
  };
  // Prefer the actual supporting excerpt over the enclosing search result.
  // Restrict traversal to fields produced by the store and study services.
  if (tool === "knowledge_read") addRows(result.outline);
  if (tool === "knowledge_search") {
    if (isPlainRecord(result.synthesis)) addRows(result.synthesis.evidence);
    const craft = result.craft;
    if (isPlainRecord(craft)) {
      if (isPlainRecord(craft.sequences)) addRows(craft.sequences.examples);
      if (isPlainRecord(craft.overlap) && Array.isArray(craft.overlap.matches)) {
        for (const match of craft.overlap.matches) {
          add(match);
          if (isPlainRecord(match)) add(match.endEvidence);
        }
      }
      if (Array.isArray(craft.dimensions)) {
        for (const dimension of craft.dimensions) {
          if (isPlainRecord(dimension)) addRows(dimension.examples);
        }
      }
    }
  }
  if (tool === "knowledge_collect" && result.ref) add(result);
  addRows(result.items);
  if (local) addRows(result.sources);
  else addRows(result.links);
  if (!items.size) return null;
  return (
    <div
      data-testid="knowledge-tool-details"
      className="flex max-h-52 flex-col gap-1 overflow-y-auto px-2 py-1 select-text"
    >
      {Array.from(items, ([key, { title, body, related }]) => {
        const contents = (
          <>
            <span className="block truncate">
              {related && "线索 · "}
              {title}
            </span>
            {body && (
              <span className="line-clamp-2 break-words text-ui-sm text-foreground-subtle">
                {body}
              </span>
            )}
          </>
        );
        return key.startsWith("text:") ? (
          <div key={key} className="min-w-0 shrink-0 py-1">
            {contents}
          </div>
        ) : (
          <a
            key={key}
            href={key}
            data-testid={key.startsWith("#") ? "knowledge-tool-citation" : undefined}
            data-related={related || undefined}
            className="min-w-0 shrink-0 rounded-md px-1 py-1 text-foreground hover:bg-hover focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring"
          >
            {contents}
          </a>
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
    () => researchDetails(toolCall.input, toolCall.raw, toolCall.output),
    [toolCall.input, toolCall.raw, toolCall.output],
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
