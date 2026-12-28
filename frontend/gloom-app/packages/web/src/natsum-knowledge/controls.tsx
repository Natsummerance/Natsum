import type { ReactNode } from "react";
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
