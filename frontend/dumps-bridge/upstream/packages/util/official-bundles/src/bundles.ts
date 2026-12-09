/** The bundle package names the dumps installation selects, offers, installs on demand, or retires. */

/** Installation-owned defaults used when a shipped profile is first opened. */
export interface ProfileTemplate {
  /** Ordered bundle layer list. */
  bundles: readonly string[]
}

/** The shipped profile templates auto-initialized on first use, by name. */
export const PROFILE_TEMPLATES: Record<string, ProfileTemplate> = {
  acp: {
    bundles: ['@dumps/dumps-base', '@dumps/dumps-acp-app'],
  },
  web: {
    bundles: ['@dumps/dumps-base', '@dumps/dumps-web-app'],
  },
  headless: {
    bundles: ['@dumps/dumps-base', '@dumps/dumps-headless'],
  },
  sdk: {
    bundles: ['@dumps/dumps-base', '@dumps/dumps-sdk-app'],
  },
  'sdk-minimal': {
    bundles: ['@dumps/dumps-sdk-minimal'],
  },
}

/**
 * Installation-owned bundle tuples that an earlier release wrote into a shipped profile; app-boot replaces an exact
 * match with the {@link PROFILE_TEMPLATES} entry of the same name and leaves every other list untouched.
 */
export const INSTALLATION_OWNED_PROFILE_TUPLES: Readonly<Record<string, readonly string[]>> = {
  headless: ['@dumps/dumps-base', '@dumps/dumps-web-app', '@dumps/dumps-headless'],
}

/** Bundles an earlier release shipped and the installation no longer carries; app-boot removes them from profiles. */
export const RETIRED_BUNDLES: ReadonlySet<string> = new Set([
  // The Web composition mounts Schedule itself
  // ([upgrade guide](../../../../docs/upgrade-guide/v0.2.0-rc.2/schedule-bundle-retired/guide.md)).
  '@dumps/dumps-experimental-schedule-bundle',
  '@dumps/dumps-experimental-agent-team-profile',
  // The Web composition mounts personalized recommendations itself
  // ([upgrade guide](../../../../docs/upgrade-guide/v0.2.2-rc.5/personalized-recommendations-bundle-retired/guide.md)).
  '@dumps/dumps-personalized-recommendations',
])

/** The bundle list a `dumps plugin` init uses for a name with no shipped template. */
export const DEFAULT_PROFILE_BUNDLES: readonly string[] = ['@dumps/dumps-base']

/**
 * The bundles the dumps installation ships for a person to switch on: each a
 * runtime dependency of the installation that declares `dumps.bundle.patch`,
 * an `icon`, and `./locale/*.json` display metadata, selected by no shipped
 * template, and offered switched off by the plugin manager when listed
 * ([rationale](../../../../.agents/notes/implemented/process/2026-09-15-shipped-optional-bundles.md),
 * [admission](../../../../.agents/notes/implemented/architecture/2026-09-21-experimental-capabilities-as-optional-bundles.md)).
 */
export const OPTIONAL_BUNDLES: readonly string[] = [
  '@dumps/dumps-cua-bundle',
  '@dumps/dumps-cua-mcp',
  '@dumps/dumps-timeline',
  '@dumps/dumps-office-frame-forwarding-bundle',
  '@dumps/dumps-experimental-session-search',
  '@dumps/dumps-experimental-ralph-bundle',
  '@dumps/dumps-experimental-terminal-bundle',
  '@dumps/dumps-experimental-badge-skill-bundle',
  '@dumps/dumps-experimental-session-titles-bundle',
  '@dumps/dumps-experimental-voice-input-bundle',
  '@dumps/dumps-read-aloud-bundle',
  '@dumps/dumps-experimental-cot-translation-bundle',
  '@dumps/dumps-experimental-auto-review',
  '@dumps/dumps-experimental-inspector-profile',
  '@dumps/dumps-experimental-liveshare',
  '@dumps/dumps-experimental-plugin-market-bundle',
  '@dumps/dumps-experimental-tool-worktree',
  '@dumps/dumps-experimental-forge-bundle',
  '@dumps/dumps-dumps-chat-import',
  '@dumps/dumps-session-auto-resume',
  '@dumps/dumps-client-ui-connectors',
  '@dumps/dumps-client-ui-environment',
]

/** Public Dumps release members available through the ordinary on-demand bundle installer. */
export const ON_DEMAND_BUNDLES: readonly string[] = [
  '@dumps/dumps-subagent-claude-code',
  '@dumps/dumps-subagent-codex',
]

/**
 * The official connector bundles: public Dumps release members published at the Dumps version and installed separately.
 * The installation does not ship them, and the plugin manager does not list one until a profile installs it.
 * `OFFICIAL_CONNECTOR_CATALOG` embeds their metadata in this order.
 */
export const CONNECTOR_BUNDLES: readonly string[] = [
  '@dumps/dumps-feishu',
  '@dumps/dumps-wecom',
  '@dumps/dumps-dingtalk',
  '@dumps/dumps-tencent-meeting',
  '@dumps/dumps-notion',
  '@dumps/dumps-tencent-docs',
  '@dumps/dumps-linear',
]
