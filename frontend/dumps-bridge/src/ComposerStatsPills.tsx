// From Dumps ui-chat/src/client/chat/StatsPills.tsx. The local projection also
// supports providers without any cache counters or one side of token billing.
import { memo, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { IconDatabaseOutlineRegular, IconGaugeOutlineRegular, IconClockOutlineRegular } from '../../references/dumps/packages/client/ui-primitives/src/client/icons/index.tsx'
import { Tooltip } from '../../references/dumps/packages/client/ui-primitives/src/client/Tooltip.tsx'
import type { projectPerformance, lastContext } from './composer-metrics.ts'
import { formatTokensPerSecond } from '../../references/dumps/packages/client/ui-chat/src/client/chat/message-chrome.ts'
import { formatCacheHitPercent, formatExactTokens, formatTokens } from '../../references/dumps/packages/client/ui-chat/src/client/chat/token-format.ts'
import { useStatDialog } from '../../references/dumps/packages/client/ui-chat/src/client/chat/stat-dialog.ts'
import css from '../../references/dumps/packages/client/ui-chat/src/client/chat/StatsPills.module.css'
import dialogCss from '../../references/dumps/packages/client/ui-chat/src/client/chat/stat-dialog.module.css'

type WindowStats = ReturnType<typeof projectPerformance>['sessionStats']
type TokenUsageProjection = ReturnType<typeof projectPerformance>['tokenUsage']
/** 最后一轮的上下文压力投影（pressureTokens / contextWindow），缺席时为 undefined。 */
type ContextPressure = ReturnType<typeof lastContext>
// 桥接层的 t() 接受任意键（缺失时回退键名）；聚合行的新增键由 composer-performance 补齐。
type Translate = (key: string, fields?: Record<string, string | number>) => string
interface StatPillProps {
  mode: 'compact' | 'detailed'
  t: Translate
}

/**
 * Compact duration: 45.2s under a minute, 2m42s from there on.
 * @param ms - duration in milliseconds.
 * @returns display string.
 */
export function formatDuration(ms: number, t: Translate): string {
  const s = ms / 1_000
  if (s < 60) return t('duration.compactSeconds', { seconds: Math.round(s * 10) / 10 })
  const whole = Math.round(s)
  return t('duration.compactMinutes', {
    minutes: Math.floor(whole / 60),
    seconds: whole % 60,
  })
}

/**
 * Display-ready cache-hit share of prompt-side input over the whole durable log.
 * @param usage - the session's token-usage projection value.
 * @returns integer text when integer rounding stays below 100, otherwise the
 * minimum decimal precision that still rounds below 100; a full hit returns
 * 100, and no billed input returns null.
 */
export function cacheHitPercent(usage: TokenUsageProjection): string | null {
  const denominator = billedInputTokens(usage)
  return formatCacheHitPercent(usage.cacheReadTokens, denominator)
}

/**
 * Sum the three disjoint prompt-side billing buckets.
 * @param usage - the session's token-usage projection value.
 * @returns billed input tokens.
 */
export function billedInputTokens(usage: TokenUsageProjection): number {
  return usage.uncachedInputTokens + usage.cacheReadTokens + usage.cacheWriteTokens
}

/** Dock entry id carried as `data-composer-stat` on each pill. */
type StatId = 'activity' | 'usage' | 'elapsed'

interface PillContent {
  stat: StatId
  icon: ReactNode
  label: ReactNode
  /** The full reading as plain text: the accessible name and the tooltip shown while the label is cut off. */
  text: string
}

function exactCount(value: number, t: Translate): string {
  return t('message.turnUsage.count', { count: formatExactTokens(value, t) })
}

/** One or two reading segments, visually joined by a separator glyph. */
function reading(first: string, second: string | null): Pick<PillContent, 'label' | 'text'> {
  if (second === null) return { label: first, text: first }
  return {
    label: (
      <>
        {first}
        <span data-stat-secondary><span className={css.sep} aria-hidden>·</span>{second}</span>
      </>
    ),
    text: `${first} · ${second}`,
  }
}

function decodeSpeed(stats: WindowStats, t: Translate): string {
  return t('message.tokensPerSecond', {
    tps: formatTokensPerSecond(stats.decodeTokens / (stats.decodeMs / 1_000)),
  })
}

/** The full reading above a pill, only while an ellipsis cuts its label; the delay matches the dock's context meter. */
const FULL_READING_TOOLTIP = { side: 'top', portal: true, delayMs: 200, onlyWhenClipped: true } as const

/**
 * A pill button opening its own portaled dialog. Each pill owns its open
 * state; useStatDialog closes it on Escape or an outside pointerdown or click,
 * so at most one dialog is open across the dock.
 */
function DialogPill({ stat, icon, label, text, title, titleValue, children }: PillContent & {
  title: string
  titleValue?: string
  children: ReactNode
}) {
  const { open, setOpen, rootRef, panelRef, anchorName } = useStatDialog()
  return (
    <span ref={rootRef} style={{ anchorName }} className={css.anchor} data-composer-stat={stat} data-status-capsule={stat}>
      {/* The open dialog already shows every figure; a tooltip would cover it. */}
      <Tooltip label={text} {...FULL_READING_TOOLTIP} onlyWhenClipped={label !== null} disabled={open}>
        <button
          type="button"
          className={css.pill}
          aria-haspopup="dialog"
          aria-expanded={open}
          aria-label={label === null ? title : text.startsWith(title) ? text : title + ' · ' + text}
          data-natsum-turn-usage={label===null?"icon":undefined}
          onClick={() => { setOpen(!open) }}
        >
          {icon}
          {label!=null && <span data-stat-label className={css.label}>{label}</span>}
        </button>
      </Tooltip>
      {open && createPortal(
        <div
          ref={panelRef}
          data-natsum-stat-panel={stat}
          className={dialogCss.panel}
          role="dialog"
          aria-label={title}
          style={{ positionAnchor: anchorName }}
        >
          <div className={dialogCss.title}>
            <span className={dialogCss.titleLabel}>
              {icon}
              {title}
            </span>
            {titleValue !== undefined && <span className={dialogCss.titleValue}>{titleValue}</span>}
          </div>
          <div className={dialogCss.titleRule} aria-hidden />
          {children}
        </div>,
        document.body,
      )}
    </span>
  )
}

/**
 * Turn and step counts with whole-session speed, opening the time and speed
 * dialog; Compact keeps only the speed reading.
 *
 * 每个计量入口沿用同一弹窗和键盘关闭规则。
 */
export const ActivityPill = memo(function ActivityPill({ stats, usage, contextPressure, mode, t }: StatPillProps & {
  stats: WindowStats
  usage?: TokenUsageProjection
  contextPressure?: ContextPressure
}) {
  const speed = stats.decodeMs > 0 ? decodeSpeed(stats, t) : null
  const icon = <IconGaugeOutlineRegular />
  if (stats.steps === 0) return null
  const counts = t('stats.counts', { turns: stats.turns, steps: stats.steps })
  const content: PillContent = { stat: 'activity', icon, ...reading(mode==='compact'&&speed?speed:counts,mode==='compact'?null:speed) }
  // 会话聚合行：总用量 = 三个输入计费桶之和 + 输出（与 UsagePill 的 total 同口径）。
  const totalTokens = usage === undefined ? null : billedInputTokens(usage) + usage.outputTokens
  const hasTokenRows = totalTokens !== null && totalTokens > 0
  const cacheHit = usage?.cacheKnown ? cacheHitPercent(usage) : null
  // 与 ContextMeter 同口径：pressureTokens / contextWindow，封顶 100%（lastContext 投影
  // 不带 projectedTokens，分子即 pressureTokens）。
  const contextPercent = contextPressure !== undefined && contextPressure.contextWindow > 0
    ? Math.min(100, Math.round((contextPressure.pressureTokens / contextPressure.contextWindow) * 100))
    : null
  return (
    // The counts head the dialog, so a cut-off reading stays complete once the dialog opens.
    <DialogPill {...content} title={t('stats.dialog.title')} titleValue={counts}>
      <dl className={dialogCss.details} data-session-stats-details>
        <dt>{t('stats.dialog.turnCount')}</dt>
        <dd>{stats.turns}</dd>
        <dt>{t('stats.dialog.stepCount')}</dt>
        <dd>{stats.steps}</dd>
        {stats.llmMs > 0 && (
          <>
            <dt>{t('stats.dialog.llmTime')}</dt>
            <dd>{formatDuration(stats.llmMs, t)}</dd>
          </>
        )}
        {stats.toolMs > 0 && (
          <>
            <dt>{t('stats.dialog.toolTime')}</dt>
            <dd>{formatDuration(stats.toolMs, t)}</dd>
          </>
        )}
        {stats.ttftSteps > 0 && (
          <>
            <dt>{t('stats.dialog.ttft')}</dt>
            <dd>{formatDuration(stats.ttftMs / stats.ttftSteps, t)}</dd>
          </>
        )}
        {speed !== null && (
          <>
            <dt>{t('stats.dialog.speed')}</dt>
            <dd>{speed}</dd>
          </>
        )}
        {hasTokenRows && totalTokens !== null && (
          <>
            <dt>{t('stats.dialog.totalTokens')}</dt>
            <dd>{exactCount(totalTokens, t)}</dd>
          </>
        )}
        {cacheHit !== null && (
          <>
            <dt>{t('message.turnUsage.cacheHit')}</dt>
            <dd>{`${cacheHit}%`}</dd>
          </>
        )}
        {contextPercent !== null && (
          <>
            <dt>{t('stats.dialog.contextPercent')}</dt>
            <dd>{`${contextPercent}%`}</dd>
          </>
        )}
      </dl>
    </DialogPill>
  )
})

/** Whole-log token total and cache hit; Compact keeps only the cache hit. */
export const UsagePill = memo(function UsagePill({ usage, mode, turn, t }: StatPillProps & {usage: TokenUsageProjection; turn?:boolean}) {
  // Gated on actual token activity: a session whose steps all settled without
  // billing (e.g. every request failed) shows no usage pill.
  if (usage === undefined || (billedInputTokens(usage) === 0 && usage.outputTokens === 0)) return null
  const cacheHit = usage.cacheKnown ? cacheHitPercent(usage) : null
  const cacheHitText = cacheHit !== null ? t('stats.cacheHit', { percent: cacheHit }) : null
  const icon = <IconDatabaseOutlineRegular />
  // Same aggregate as the Turn pill's totalTokens: every prompt-side billing bucket plus output.
  const total = billedInputTokens(usage) + usage.outputTokens
  const totalText = (usage.partial ? '≥ ' : '') + t('message.turnUsage.count', { count: formatTokens(total, t) })
  // 恢复 DSH 用量胶囊弹窗：总量进标题，正文按上游 StatsPills 列出计费桶；
  // 输入框下的用量胶囊与消息轮尾同版式胶囊共用本弹窗。
  return (
    <DialogPill
      stat="usage"
      icon={icon}
      {...(turn?{label:null,text:t('message.turnUsage.title')+' · '+totalText}
        :mode==='compact'?reading(cacheHitText??totalText,null):reading(totalText,cacheHitText))}
      title={t(turn?'message.turnUsage.title':'stats.dialog.usageTitle')}
      titleValue={exactCount(total, t)}
    >
      <dl className={dialogCss.details} data-session-stats-usage>
        {cacheHit !== null && (
          <>
            <dt>{t('message.turnUsage.cacheHit')}</dt>
            <dd>{`${cacheHit}%`}</dd>
          </>
        )}
        <dt>{t('message.turnUsage.input')}</dt>
        <dd>{usage.inputKnown?exactCount(usage.uncachedInputTokens,t):'—'}</dd>
        {usage.cacheKnown&&<>
          <dt>{t('message.turnUsage.cacheRead')}</dt>
          <dd>{exactCount(usage.cacheReadTokens, t)}</dd>
        </>}
        {usage.cacheWriteTokens !== 0 && (
          <>
            <dt>{t('message.turnUsage.cacheWrite')}</dt>
            <dd>{exactCount(usage.cacheWriteTokens, t)}</dd>
          </>
        )}
        <dt>{t('message.turnUsage.output')}</dt>
        <dd>{usage.outputKnown?exactCount(usage.outputTokens,t):'—'}</dd>
      </dl>
    </DialogPill>
  )
})


export function ElapsedPill({ elapsed, started, ended, t }: {elapsed: number; started:number; ended?: number; t: Translate}) {
  const label = formatDuration(elapsed, t)
  const time = (ms:number)=>new Date(ms).toLocaleTimeString()
  return <DialogPill stat="elapsed" icon={<IconClockOutlineRegular />} label={label}
    text={t('stats.dialog.elapsed')+' '+label} title={t('stats.dialog.elapsed')} titleValue={label}>
    <dl className={dialogCss.details}>
      <dt>{t('stats.dialog.start')}</dt><dd>{time(started)}</dd>
      <dt>{t('stats.dialog.end')}</dt><dd>{ended===undefined?t('stats.dialog.running'):time(ended)}</dd>
    </dl>
  </DialogPill>
}
