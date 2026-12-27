# Natsum

Natsum integrates the Gloom frontend, Dumps client plugins and project-specific adapters for seven coding-agent kernels. Natsum's original contributions are licensed under Apache-2.0. The included components retain their respective licenses and notices.

- Gloom includes its Apache license, NOTICE and third-party notices under `frontend/gloom-app/`.
- Dumps client code includes the license under `frontend/dumps-host/public/LICENSE-Dumps.txt`.
- Pi and ZCode components retain their licenses and source attribution in their adapter directories. See `docs/upstream-lock.json` for upstream revisions.
- Runtime JavaScript packages include their own licenses. Desktop packages include the official Node.js license. The Apple Silicon package also includes the Python runtime and its license materials.
- Desktop installers include Pi (MIT), ZCode (Apache-2.0), Codex CLI (Apache-2.0), DSH (MIT), OpenCode (MIT) and Loop (Apache-2.0), with their license texts and version/source records retained. Chisel (MIT) and fd (MIT OR Apache-2.0) are bundled as private runtime tools. The Cordis authoring guide is adapted from DSH's MIT-licensed tutorial.
- The Claude adapter is optional compatibility code. The installers do not contain Claude Code or its proprietary Agent SDK. On supported desktop installations, explicitly choosing the option labeled “Download on first use” obtains a locked SDK from the official npm registry. Automatic routing and Pocket cannot trigger installation. A user-managed runtime remains subject to Anthropic's applicable terms and authentication requirements: https://code.claude.com/docs/en/legal-and-compliance. Compatibility does not grant redistribution rights or imply that DeekSuck login alone enables Claude Code.

## Local account and usage services

Deeksuck account, recharge and usage pages are reused from the user-provided Deeksuck project. Its modified New API core is a separate loopback process under AGPL-3.0; LICENSE and NOTICE are retained in backend/natsum-deeksuck, and the exact corresponding source is supplied as a same-version Release asset. Python dependency licenses travel with their distributions. App usage queries and statistics builders reuse the pinned ZCode source under its retained license.
# Local service reuse

Natsum's local service bundle includes the retained Gloom Memory, Skills, Commands,
Hooks, Automation and task organization implementations. The custom-command
expansion source is copied from Gloom's `apps/gloom-cli/packages/contracts/src/commands/index.ts`
into `backend/natsum-core/vendor/gloom-custom-commands.ts`. It retains the same
upstream license identified in the Gloom notices distributed with Natsum.
