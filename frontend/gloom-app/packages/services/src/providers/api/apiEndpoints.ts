import { buildRuntimeGloomApiUrl, resolveGloomBusinessBaseUrl } from "@gloom/shared";

export const GLOOM_CLIENT_SCENES_URL = buildRuntimeGloomApiUrl(
  process.env,
  "/api/v1/client/scenes",
);

export const GLOOM_API_HOST = resolveGloomBusinessBaseUrl(process.env);
