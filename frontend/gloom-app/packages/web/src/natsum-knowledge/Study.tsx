import type { ReactNode } from "react";
import { ArrowUpRight, ChevronRight, Search } from "lucide-react";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "../../../ui/src/components/ui/collapsible.js";
import type { Excerpt, FollowUp, Matches, SearchState, StyleMetrics } from "./client.js";
import type { Location } from "./Reader.js";

type StudyView = {
  results: Matches;
  search: SearchState;
  change: (next: SearchState) => void;
  read: (target: Location) => void;
  locate: (start: number, end: number) => void;
  follow: (next: FollowUp) => void;
  pending: boolean;
};

const rowClass =
  "w-full min-w-0 rounded-lg px-2 py-2.5 text-left hover:bg-hover focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring";

function aspects(craft: Matches["craft"]) {
  return [
    ...(craft?.dimensions ?? []),
    ...(craft?.sequences ? [{ ...craft.sequences, key: "sequences", label: "叙事衔接" }] : []),
  ].filter((d) => d.observations.length || d.draft?.length || d.examples.length);
}

export function Fold({
  view: { search, change, results },
  id,
  label,
  open = false,
  children,
}: {
  view: Pick<StudyView, "search" | "change"> & Partial<Pick<StudyView, "results">>;
  id: string;
  label: string;
  open?: boolean;
  children: ReactNode;
}) {
  return (
    <Collapsible
      open={search.expanded?.[id] ?? open}
      onOpenChange={(value) => {
        const next = { ...search.expanded, [id]: value };
        // A long draft can have many techniques. Keep the current example in view
        // without pushing its siblings below all the previously opened excerpts.
        if (value && id.startsWith("aspect-")) {
          for (const d of aspects(results?.craft))
            next["aspect-" + d.key] = id === "aspect-" + d.key;
        }
        if (value && ["examples", "guidance", "overlap", "passages"].includes(id)) {
          for (const key of ["examples", "guidance", "overlap", "passages"]) next[key] = key === id;
        }
        change({ ...search, expanded: next });
      }}
    >
      <CollapsibleTrigger
        type="button"
        className={rowClass + " group/fold flex items-center gap-2 font-medium"}
        data-testid={"knowledge-" + id}
      >
        <ChevronRight className="size-3.5 text-foreground-subtle transition-transform motion-reduce:transition-none group-data-[state=open]/fold:rotate-90" />
        {label}
      </CollapsibleTrigger>
      <CollapsibleContent className="pb-2 sm:pl-5">{children}</CollapsibleContent>
    </Collapsible>
  );
}

function Citation({
  item,
  read,
  testId = "example",
  compact = false,
}: {
  item: Excerpt;
  read: StudyView["read"];
  testId?: string;
  compact?: boolean;
}) {
  const cid = /^#natsum-source-([0-9a-f]{24,32})$/.exec(item.ref)?.[1];
  if (!cid || !item.excerpt) return null;
  const label = [item.related && "线索", !compact && item.feature, item.title, item.location]
    .filter(Boolean)
    .join(" · ");
  if (compact)
    return (
      <button
        type="button"
        className="flex max-w-full items-center gap-1 rounded-md px-2 py-1.5 text-left text-ui-sm text-foreground-subtle hover:bg-hover hover:text-foreground focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring"
        title={label}
        data-testid={"knowledge-" + testId}
        onClick={() => read({ cid, match: [item.start, item.end] })}
      >
        <span className="truncate">{label}</span>
        <ArrowUpRight className="size-3.5 shrink-0" />
      </button>
    );
  return (
    <button
      type="button"
      className={rowClass + " block"}
      title={label + "\n" + item.excerpt}
      data-testid={"knowledge-" + testId}
      onClick={() => read({ cid, match: [item.start, item.end] })}
    >
      <span className="block truncate text-ui-sm text-foreground-subtle">{label}</span>
      <span className="mt-1 line-clamp-2 break-words">{item.excerpt}</span>
    </button>
  );
}

const percent = (n: number) => (n * 100).toFixed(1) + "%";
function Contrast({ source, draft }: { source: StyleMetrics; draft: StyleMetrics }) {
  const length = (n: number | null, unit: string) => (n == null ? null : n + " " + unit);
  const ratio = (n: number | null) => (n == null ? null : percent(n));
  const cells = [
    [
      "句长中位数",
      length(source.medianSentence, source.unit),
      length(draft.medianSentence, draft.unit),
    ],
    [
      "分句中位数",
      length(source.medianClause, source.unit),
      length(draft.medianClause, draft.unit),
    ],
    ["引语占比", ratio(source.quotedShare), ratio(draft.quotedShare)],
  ];
  if (source.window && source.window === draft.window && source.unit === draft.unit)
    cells.push(["用词多样性", ratio(source.lexicalDiversity), ratio(draft.lexicalDiversity)]);
  return (
    <table
      className="w-full table-fixed text-ui-sm tabular-nums [&_td]:py-1 [&_th]:py-1"
      data-testid="knowledge-contrast"
    >
      <thead className="text-foreground-subtle">
        <tr>
          <th className="text-left font-normal">指标</th>
          <th className="text-right font-normal">样本</th>
          <th className="text-right font-normal">草稿</th>
        </tr>
      </thead>
      <tbody>
        {cells.map(([label, left, right]) =>
          left != null && right != null ? (
            <tr key={label}>
              <th className="text-left font-normal">{label}</th>
              <td className="text-right">{left}</td>
              <td className="text-right">{right}</td>
            </tr>
          ) : null,
        )}
      </tbody>
    </table>
  );
}

function Writing({ view }: { view: StudyView }) {
  const {
    results: { craft, style },
    search,
    read,
    locate,
  } = view;
  const overlap = craft?.overlap;
  const dimensions = aspects(craft);
  const source =
    craft?.stats ??
    (style && {
      medianSentence: style.medianSentenceChars,
      unit: "字",
      quotedShare: style.quotedCharShare,
    });
  const count = craft?.sampledPassages ?? style?.sampledPassages ?? 0;
  return (
    <div data-testid="knowledge-style">
      {craft?.draftStats && craft.sampledPassages > 0 ? (
        <div className="mb-2 px-2 pb-3 border-b border-popover-border">
          <Contrast source={craft.stats} draft={craft.draftStats} />
        </div>
      ) : source && count > 0 ? (
        <div
          data-testid="knowledge-style-metrics"
          className="flex flex-wrap gap-x-4 gap-y-1 px-2 py-1 text-ui-sm tabular-nums text-foreground-subtle"
        >
          {source.medianSentence != null && (
            <span>
              句长中位数 {source.medianSentence} {source.unit}
            </span>
          )}
          {source.quotedShare != null && <span>引语 {percent(source.quotedShare)}</span>}
          <span>样本 {count} 段</span>
        </div>
      ) : null}
      {craft && (
        <div data-testid="knowledge-craft">
          {overlap?.checked && overlap.matches.length > 0 ? (
            <Fold
              view={view}
              id="overlap"
              label={"局部重合（" + overlap.matches.length + "）"}
              open={overlap.matches.length === 1}
            >
              {overlap.matches.map((part) => (
                <div key={part.draftStart} className="pb-1">
                  <button
                    type="button"
                    data-testid="knowledge-overlap-draft"
                    className={rowClass + " block text-ui-sm text-foreground-subtle"}
                    onClick={() => locate(part.draftStart, part.draftEnd)}
                  >
                    <span className="flex items-center gap-1">
                      草稿第 {part.draftStart + 1}–{part.draftEnd} 字
                      <ArrowUpRight className="size-3.5" />
                    </span>
                    <span className="mt-1 block truncate text-ui-base text-foreground">
                      {Array.from(search.draft ?? "")
                        .slice(part.draftStart, part.draftEnd)
                        .join("")}
                    </span>
                  </button>
                  <Citation
                    compact
                    item={
                      part.endEvidence
                        ? part
                        : {
                            ...part,
                            start: part.sourceStart,
                            end: part.sourceEnd,
                          }
                    }
                    read={read}
                    testId="overlap-source"
                  />
                  {part.endEvidence && (
                    <Citation compact item={part.endEvidence} read={read} testId="overlap-source" />
                  )}
                </div>
              ))}
            </Fold>
          ) : overlap?.checked ? (
            <p className="px-2 py-1 text-ui-sm text-foreground-subtle">
              已核对 {overlap.checkedPassages} 段，未见连续重合
            </p>
          ) : null}
          {dimensions.length > 0 && (
            <Fold view={view} id="examples" label="写法与例证">
              {dimensions.map((d, i) => (
                <Fold key={d.key} view={view} id={"aspect-" + d.key} label={d.label} open={i === 0}>
                  <div className="px-2 py-1 text-ui-sm">
                    {!!d.observations.length && (
                      <p className="break-words">{d.observations.join(" · ")}</p>
                    )}
                    {!!d.draft?.length && (
                      <p className="break-words text-foreground-subtle">
                        草稿 · {d.draft.join(" · ")}
                      </p>
                    )}
                  </div>
                  {d.examples.map((item, i) => (
                    <Citation key={i} item={item} read={read} />
                  ))}
                </Fold>
              ))}
            </Fold>
          )}
          {(!!craft.guidance.length || !!craft.continuity?.length) && (
            <Fold view={view} id="guidance" label="试写建议">
              {craft.continuity?.map(({ term, anchors }) => (
                <div key={term} className="flex items-baseline gap-1 px-2 py-1 text-ui-sm">
                  <span className="min-w-0 max-w-[32%] truncate" title={term}>
                    {term}
                  </span>
                  <div className="flex min-w-0 flex-wrap items-baseline">
                    {anchors.map(({ sentence, start, end }) => (
                      <button
                        type="button"
                        key={start}
                        className="inline-flex items-center gap-1 whitespace-nowrap rounded-md px-1.5 py-1.5 text-foreground-muted hover:bg-hover hover:text-foreground focus-visible:ring-1 focus-visible:ring-ring"
                        data-testid="knowledge-draft-link"
                        aria-label={term + " · 草稿第 " + sentence + " 句"}
                        title={Array.from(search.draft ?? "")
                          .slice(start, end)
                          .join("")}
                        onClick={() => locate(start, end)}
                      >
                        第 {sentence} 句 <ArrowUpRight aria-hidden className="size-3" />
                      </button>
                    ))}
                  </div>
                </div>
              ))}
              {craft.guidance.map((line) => (
                <p className="px-2 py-1 text-ui-sm break-words" key={line}>
                  {line}
                </p>
              ))}
            </Fold>
          )}
        </div>
      )}
    </div>
  );
}

const gapLabels: Record<string, string> = {
  single_source: "样本仅一份来源",
  single_site: "样本仅一个站点",
  separate_excerpts: "分见多段",
  indirect_only: "仅有间接线索",
  partial_terms: "部分词命中",
  no_terms: "样本未命中",
};

function Explore({ view }: { view: StudyView }) {
  const {
    results: { synthesis },
    read,
    follow,
    pending,
  } = view;
  if (!synthesis) return null;
  const { evidence, relations, comparisons, followUps, gaps } = synthesis;
  const byCid = new Map(evidence.map((e) => [e.cid, e]));
  const paired = new Set(relations.flatMap((r) => r.cids));
  const others = evidence.filter((e) => !paired.has(e.cid));
  return (
    <div data-testid="knowledge-synthesis">
      {!!relations.length && (
        <Fold view={view} id="relations" label="线索对照" open>
          {relations.map((rel) => {
            const pair = comparisons.find((p) => p.cids.every((k) => rel.cids.includes(k)));
            const terms = Array.from(new Set([pair?.aspect, ...rel.terms].filter(Boolean)));
            return (
              <div key={rel.cids.join("-")} className="pb-1">
                {relations.length > 1 && (
                  <p className="truncate px-2 pt-2 text-ui-sm font-medium" title={terms.join("、")}>
                    {terms.slice(0, 3).join("、")}
                  </p>
                )}
                {rel.cids.map((id) => {
                  const e = byCid.get(id);
                  if (!e) return null;
                  const cell = pair?.cells.find((c) => c.cid === id);
                  return (
                    <Citation
                      key={id}
                      item={{
                        ...e,
                        start: cell?.start ?? e.start,
                        end: cell?.end ?? e.end,
                        excerpt: cell?.text ?? e.body,
                        feature: cell?.value,
                      }}
                      read={read}
                      testId="evidence"
                    />
                  );
                })}
              </div>
            );
          })}
        </Fold>
      )}
      {!!followUps.length && (
        <Fold view={view} id="follow-ups" label="继续检索" open>
          {followUps.map((item) => {
            const gap = gaps.find((g) => g.question === item.query);
            return (
              <button
                type="button"
                key={item.query}
                title={item.query}
                className={rowClass + " flex items-center gap-2 disabled:opacity-50"}
                data-testid="knowledge-follow-up"
                disabled={pending}
                onClick={() => follow(item)}
              >
                <Search className="size-3.5 shrink-0 text-foreground-subtle" />
                <span className="min-w-0 flex-1 truncate">{item.query}</span>
                {gap && (
                  <span className="shrink-0 text-ui-sm text-foreground-subtle">
                    {gapLabels[gap.kind]}
                  </span>
                )}
              </button>
            );
          })}
        </Fold>
      )}
      {others.length > 0 && (
        <Fold view={view} id="other-sources" label="原文依据" open={!relations.length}>
          {others.map((e) => (
            <Citation key={e.cid} item={{ ...e, excerpt: e.body }} read={read} testId="evidence" />
          ))}
        </Fold>
      )}
    </div>
  );
}

export function Study(view: StudyView) {
  const { items, corpus, partial, style, craft, synthesis } = view.results;
  const empty = !items.length && !synthesis?.evidence.length && !craft?.sampledPassages;
  const warning = corpus?.missing
    ? "部分索引不可用，请重新导入"
    : corpus?.busy
      ? "部分来源暂时忙，请稍后重试"
      : partial
        ? "未查完全部来源，请缩小范围"
        : "";
  return (
    <>
      {warning && (
        <p role="status" className="px-2 py-1.5 text-ui-sm text-foreground-subtle">
          {warning}
        </p>
      )}
      {(style || craft) && <Writing view={view} />}
      {synthesis && <Explore view={view} />}
      {empty && !warning && (
        <p className="py-8 text-center text-foreground-subtle">没有找到相关段落</p>
      )}
    </>
  );
}
