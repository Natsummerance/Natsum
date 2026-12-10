import type { OAuthProviderId } from "@gloom/shared";
import { GLOOM_CN_PROVIDER_ID, GLOOM_PROVIDER_ID } from "@gloom/shared";
import { LogInIcon } from "lucide-react";
import { cn } from "@/components/lib/utils.js";
import bigModelIcon from "@/assets/provider-icons/logo-gloomcn.svg";
import gloomIcon from "@/assets/provider-icons/logo-gloom.svg";

const OAUTH_PROVIDER_ICON_SRC: Partial<Record<OAuthProviderId, string>> = {
  [GLOOM_CN_PROVIDER_ID]: bigModelIcon,
  [GLOOM_PROVIDER_ID]: gloomIcon,
};

export function renderOAuthProviderIcon(provider: OAuthProviderId, className?: string) {
  const src = OAUTH_PROVIDER_ICON_SRC[provider];
  if (!src) {
    return <LogInIcon className={cn("shrink-0", className)} />;
  }

  return (
    <img src={src} alt="" aria-hidden="true" className={cn("shrink-0 object-contain", className)} />
  );
}
