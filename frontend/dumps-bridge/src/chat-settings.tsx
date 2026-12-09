import { useEffect, type ComponentType } from 'react'
import { Context } from '@dumps/cordis'
import { installIconSprite } from '../../references/dumps/packages/client/ui-theme/src/client/icon-sprite.ts'
import { TranscriptViewRow } from '../../references/dumps/packages/client/ui-chat/src/client/settings/TranscriptViewRow.tsx'
import { PerformanceUsageRow } from '../../references/dumps/packages/client/ui-chat/src/client/settings/PerformanceUsageRow.tsx'
import { zh } from '../../references/dumps/packages/client/ui-chat/src/client/locale.ts'
import { presentationPolicyFor } from '../../references/dumps/packages/client/ui-chat/src/client/presentation-policy.ts'
import type { CollapseTiming, FoldedReplies, PerformanceUsageMode, TranscriptViewMode } from './chat-settings-runtime.ts'
import './settings-surface.css'

export interface DumpsChatPreferences {
  transcriptView: TranscriptViewMode
  collapseTiming: CollapseTiming
  foldedReplies: FoldedReplies
  performanceUsage: PerformanceUsageMode
}
export const defaultDumpsChatPreferences: DumpsChatPreferences = {
  transcriptView: 'detailed', collapseTiming: 'completion', foldedReplies: 'all', performanceUsage: 'detailed',
}
export function getDumpsPresentationPolicy(value: DumpsChatPreferences) {
  return presentationPolicyFor(value.transcriptView, value.collapseTiming, value.foldedReplies)
}

/** The real preference rows, driven by the host's persisted, controlled state. */
export function DumpsChatSettings({value, onChange}: {
  value: DumpsChatPreferences
  onChange(patch: Partial<DumpsChatPreferences>): void
}) {
  useEffect(() => {
    const ctx = new Context()
    installIconSprite(ctx, undefined)
    return () => { void ctx.fiber.dispose().catch(() => {}) }
  }, [])
  // Slots normally inject selector hooks. These selector functions read the
  // controlled prop; the host is responsible for subscriptions and saving.
  const Transcript = TranscriptViewRow as ComponentType<any>
  const Performance = PerformanceUsageRow as ComponentType<any>
  const t = (key: keyof typeof zh) => zh[key] ?? key
  return <section className="natsum-dumps-settings" data-natsum-chat-preferences>
    <Transcript t={t}
      useTranscriptView={(select: (value: TranscriptViewMode) => unknown) => select(value.transcriptView)}
      useCollapseTiming={(select: (value: CollapseTiming) => unknown) => select(value.collapseTiming)}
      useFoldedReplies={(select: (value: FoldedReplies) => unknown) => select(value.foldedReplies)}
      setTranscriptView={(transcriptView: TranscriptViewMode) => onChange({transcriptView})}
      setCollapseTiming={(collapseTiming: CollapseTiming) => onChange({collapseTiming})}
      setFoldedReplies={(foldedReplies: FoldedReplies) => onChange({foldedReplies})} />
    <Performance t={t}
      usePerformanceUsage={(select: (value: PerformanceUsageMode) => unknown) => select(value.performanceUsage)}
      setPerformanceUsage={(performanceUsage: PerformanceUsageMode) => onChange({performanceUsage})} />
  </section>
}
