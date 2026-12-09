/** The package names the plugin manager protects, hides, orders, or marks experimental. */

/**
 * Plugin packages the plugin manager refuses to disable or remove, because management itself needs them; a bundle that
 * contains one is read-only as well. Removing a name drops only this `management-required` refusal; the manager's own
 * entry, installation-carried bundles, and unaddressable rows stay protected by their own rules.
 */
export const PROTECTED_PLUGINS: ReadonlySet<string> = new Set([
  '@dumps/dumps-plugin-manager', '@dumps/cordis-plugin-loader',
  '@dumps/cordis-plugin-include', '@dumps/dumps-api-gateway',
  '@dumps/dumps-host-webserver', '@dumps/dumps-client-modules',
  '@dumps/dumps-client-ui-plugin-manager',
  '@dumps/dumps-host-plugin-inventory', '@dumps/dumps-typert-registry',
  '@dumps/dumps-api-remotes', '@dumps/dumps-api-remote-access',
  '@dumps/cordis-plugin-timer', '@dumps/dumps-client-connection',
  '@dumps/dumps-host-frontend-static', '@dumps/dumps-tools',
  '@dumps/dumps-hmr',
])

/**
 * Built-in profile bundles, the standalone worktree tool, the Computer Use MCP profile
 * bundle, and the execution environment option, which have no plugin manager page, also
 * while enabled. Their Host availability and activation stay intact, so a deployment's
 * configuration still enables them.
 */
export const HIDDEN_BUNDLES: ReadonlySet<string> = new Set([
  '@dumps/dumps-base',
  '@dumps/dumps-web-app',
  '@dumps/dumps-desktop-host',
  '@dumps/dumps-headless',
  '@dumps/dumps-sdk-app',
  '@dumps/dumps-acp-app',
  '@dumps/dumps-sdk-minimal',
  '@dumps/dumps-experimental-tool-worktree',
  '@dumps/dumps-cua-mcp',
  '@dumps/dumps-client-ui-environment',
])

/** Bundles whose plugin manager cards and details require the Desktop renderer. */
export const DESKTOP_ONLY_BUNDLES: ReadonlySet<string> = new Set([
  '@dumps/dumps-office-frame-forwarding-bundle',
])

/**
 * The optional bundles the plugin manager's main and More lists rank first, in this order. {@link MORE_BUNDLES}, not
 * this list, decides whether a bundle appears on the main list.
 */
export const EXTENSION_BUNDLES: readonly string[] = [
  '@dumps/dumps-experimental-voice-input-bundle',
  '@dumps/dumps-read-aloud-bundle',
  '@dumps/dumps-experimental-plugin-market-bundle',
  '@dumps/dumps-experimental-auto-review',
]

/**
 * The optional bundles the plugin manager's main list leaves out until the profile enables them; its More list,
 * which includes every eligible bundle, ranks them last in this order.
 */
export const MORE_BUNDLES: readonly string[] = [
  '@dumps/dumps-experimental-inspector-profile',
  '@dumps/dumps-cua-bundle',
  '@dumps/dumps-timeline',
  '@dumps/dumps-experimental-terminal-bundle',
  '@dumps/dumps-experimental-cot-translation-bundle',
  '@dumps/dumps-experimental-session-search',
  '@dumps/dumps-experimental-session-titles-bundle',
  '@dumps/dumps-experimental-badge-skill-bundle',
  '@dumps/dumps-experimental-ralph-bundle',
  '@dumps/dumps-dumps-chat-import',
  '@dumps/dumps-office-frame-forwarding-bundle',
  '@dumps/dumps-session-auto-resume',
  '@dumps/dumps-subagent-codex',
  '@dumps/dumps-subagent-claude-code',
]

/** Official bundles the plugin manager marks with the Experimental badge. */
export const EXPERIMENTAL_BUNDLES: ReadonlySet<string> = new Set([
  '@dumps/dumps-cua-bundle',
  '@dumps/dumps-cua-mcp',
  '@dumps/dumps-timeline',
  '@dumps/dumps-experimental-terminal-bundle',
  '@dumps/dumps-experimental-voice-input-bundle',
  '@dumps/dumps-read-aloud-bundle',
  '@dumps/dumps-experimental-auto-review',
  '@dumps/dumps-experimental-inspector-profile',
  '@dumps/dumps-experimental-forge-bundle',
  '@dumps/dumps-experimental-tool-worktree',
  '@dumps/dumps-experimental-cot-translation-bundle',
  '@dumps/dumps-experimental-session-search',
  '@dumps/dumps-experimental-session-titles-bundle',
  '@dumps/dumps-experimental-badge-skill-bundle',
  '@dumps/dumps-experimental-ralph-bundle',
  '@dumps/dumps-experimental-plugin-market-bundle',
  '@dumps/dumps-experimental-liveshare',
  '@dumps/dumps-dumps-chat-import',
  '@dumps/dumps-session-auto-resume',
  '@dumps/dumps-client-ui-connectors',
  '@dumps/dumps-client-ui-environment',
  '@dumps/dumps-office-frame-forwarding-bundle',
])
