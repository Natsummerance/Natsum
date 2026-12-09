// Browser-only projection of the constants used by Dumps' unchanged chat
// settings controls and presentation policy. Its server schema is not needed
// in this client and depends on a separate schema package.
export const TRANSCRIPT_VIEW_MODES = ['compact', 'standard', 'detailed', 'verbose'] as const
export type TranscriptViewMode = typeof TRANSCRIPT_VIEW_MODES[number]
export const COLLAPSE_TIMINGS = ['completion', 'next-input'] as const
export type CollapseTiming = typeof COLLAPSE_TIMINGS[number]
export const FOLDED_REPLIES = ['all', 'final'] as const
export type FoldedReplies = typeof FOLDED_REPLIES[number]
export const DEFAULT_FOLDED_REPLIES: FoldedReplies = 'all'
export type PerformanceUsageMode = 'compact' | 'detailed'
