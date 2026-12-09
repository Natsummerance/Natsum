import { Button } from "@/components/ui/button.js";
import { useGloomIntl } from "@/i18n/IntlProvider.js";

export function GloomCnRegistrationHint({
  onOpenRegistration,
}: {
  onOpenRegistration?: () => void;
}) {
  const { intl } = useGloomIntl();

  return (
    <span className="flex flex-wrap items-center gap-x-1.5 gap-y-1 text-ui-base text-foreground-subtle">
      {intl.formatMessage({
        id: "settings.modelProvider.codingPlan.gloomcn.unregisteredHint",
      })}
      {onOpenRegistration ? (
        <Button
          type="button"
          variant="link"
          size="xs"
          className="h-auto p-0 text-ui-base/relaxed"
          onClick={onOpenRegistration}
        >
          {intl.formatMessage({
            id: "settings.modelProvider.codingPlan.gloomcn.registerAction",
          })}
        </Button>
      ) : null}
    </span>
  );
}

export function isGloomCnUnregisteredAuthError(error: string | null | undefined): boolean {
  if (!error) {
    return false;
  }

  const normalized = error.toLowerCase();
  return (
    error.includes("GloomCn 账号未注册") ||
    normalized.includes("gloomcn account is not registered") ||
    normalized.includes("not registered")
  );
}
