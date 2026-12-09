# Natsum

Natsum integrates the Gloom frontend, Dumps client plugins and project-specific adapters for seven coding-agent kernels. Natsum's original contributions are licensed under Apache-2.0. The included components retain their respective licenses and notices.

- Gloom includes its Apache license, NOTICE and third-party notices under `frontend/gloom-app/`.
- Dumps client code includes the license under `frontend/dumps-host/public/LICENSE-Dumps.txt`.
- Pi and ZCode components retain their licenses and source attribution in their adapter directories. See `docs/upstream-lock.json` for upstream revisions.
- Runtime JavaScript packages include their own licenses. Desktop packages include the official Node.js license. The Apple Silicon package also includes the Python runtime and its license materials.
- Desktop installers include Codex CLI (Apache-2.0), DSH (MIT), OpenCode (MIT) and Loop (Apache-2.0), with their license texts in the platform kernel archive. The Cordis authoring guide is adapted from DSH's MIT-licensed tutorial. The official Claude Agent SDK is fetched on first selection and is subject to its upstream terms.

## Local account and usage services

Deeksuck account, recharge and usage pages are reused from the user-provided Deeksuck project. Its modified New API core is a separate loopback process under AGPL-3.0; LICENSE and NOTICE are retained in backend/natsum-deeksuck, and the exact corresponding source is supplied as a same-version Release asset. Python dependency licenses travel with their distributions. App usage queries and statistics builders reuse the pinned ZCode source under its retained license.
