// Exact pi-ai utilities required by the upstream agent loop, without provider SDKs.
export { EventStream, AssistantMessageEventStream } from './upstream/packages/ai/src/utils/event-stream.ts'
export { PI_ATTRIBUTION, mergeClientIdentity } from './upstream/packages/ai/src/utils/identity.ts'
export { normalizeContext, getCurrentTools, getToolStateChanges, toToolDeclaration } from './upstream/packages/ai/src/utils/transcript.ts'
export { validateToolArguments } from './upstream/packages/ai/src/utils/validation.ts'
