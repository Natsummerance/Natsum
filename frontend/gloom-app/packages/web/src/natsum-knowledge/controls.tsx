import type { ReactNode } from "react";
import { HighlightedMatchText } from "../../../ui/src/quickpick/HighlightedMatchText.js";
import type { Passage } from "./client.js";
import { Button } from "../../../ui/src/components/ui/button.js";
import { Tooltip, TooltipContent, TooltipTrigger } from "../../../ui/src/components/ui/tooltip.js";

export function IconButton({
  label,
  children,
  disabled,
  act,
  testId,
}: {
  label: string;
  children: ReactNode;
  disabled?: boolean;
  act: () => void;
  testId?: string;
}) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          className="text-foreground-subtle"
          size="icon"
          data-testid={testId && "knowledge-" + testId}
          disabled={disabled}
          aria-label={label}
          onClick={act}
        >
          {children}
        </Button>
      </TooltipTrigger>
      <TooltipContent>{label}</TooltipContent>
    </Tooltip>
  );
}

export function ErrorLine({ text }: { text: string }) {
  return text ? (
    <p className="text-ui-sm text-destructive break-words" role="alert">
      {text}
    </p>
  ) : null;
}

export function passageLabel({ title, heading, page, seq }: Passage, includeNumber = true) {
  const normalize = (s: string) => s.replace(/\s+/g, "");
  return [
    title,
    heading && normalize(title) !== normalize(heading) ? heading : null,
    page ? "第 " + page + " 页" : null,
    includeNumber ? "第 " + (seq + 1) + " 段" : null,
  ]
    .filter(Boolean)
    .join(" · ");
}

export function PassageText({
  body,
  match,
  preview = false,
}: Pick<Passage, "body" | "match"> & { preview?: boolean }) {
  if (!match) return <>{body}</>;
  // Search service offsets are Unicode code points, not UTF-16 indices.
  const chars = Array.from(body);
  const [start, end] = match;
  if (start < 0 || end <= start || end > chars.length) return <>{body}</>;
  const from = preview && start > 36 ? start - 24 : 0;
  const original = chars.slice(start, end).join("");
  return (
    <>
      {from > 0 ? "…" : ""}
      {chars.slice(from, start).join("")}
      <HighlightedMatchText text={original} query={original} />
      {chars.slice(end).join("")}
    </>
  );
}
