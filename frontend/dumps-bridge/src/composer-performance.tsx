import { useEffect, useMemo, useState, useSyncExternalStore, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { Context } from '@dumps/cordis'
import { installIconSprite } from '../../references/dumps/packages/client/ui-theme/src/client/icon-sprite.ts'
import { zh as commonZh } from '../../references/dumps/packages/client/locale/src/locales/zh.ts'
import { en as commonEn } from '../../references/dumps/packages/client/locale/src/locales/en.ts'
import { en as chatEn, zh as chatZh } from '../../references/dumps/packages/client/ui-chat/src/client/locale.ts'
import { en as conversationEn, zh as conversationZh } from '../../references/dumps/packages/client/ui-conversation/src/client/locales.ts'
import { ContextMeter } from '../../references/dumps/packages/client/ui-conversation/src/client/skeleton/ContextMeter.tsx'
import { LIVE_RUN_CLOCK_INTERVAL_MS } from '../../references/dumps/packages/client/ui-chat/src/client/chat/message-chrome.ts'
import { selectPerformance, type StatsChat, type ModelCatalog } from './composer-metrics.ts'
import { ActivityPill, UsagePill, ElapsedPill } from './ComposerStatsPills.tsx'
import './dumps-theme.css'
import './composer-performance.css'

// 会话统计弹窗的聚合行（轮数/步数/总用量/上下文占用）在 Dumps locale 里没有现成键，
// 由桥接层补齐；t() 对缺失键回退为键名本身，这里显式给中文文案。
const labels: Record<string, string> = {
  ...commonZh,
  ...conversationZh,
  ...chatZh,
  'stats.dialog.turnCount': '轮数',
  'stats.dialog.stepCount': '步数',
  'stats.dialog.totalTokens': '总用量',
  'stats.dialog.contextPercent': '上下文占用',
  'stats.dialog.elapsed': '本轮耗时',
  'stats.dialog.start': '开始',
  'stats.dialog.end': '结束',
  'stats.dialog.running': '进行中',
}
const english: Record<string, string> = {
  ...commonEn, ...conversationEn, ...chatEn,
  'stats.dialog.turnCount': 'Turns',
  'stats.dialog.stepCount': 'Steps',
  'stats.dialog.totalTokens': 'Total tokens',
  'stats.dialog.contextPercent': 'Context used',
  'stats.dialog.elapsed': 'Turn duration',
  'stats.dialog.start': 'Started',
  'stats.dialog.end': 'Finished',
  'stats.dialog.running': 'In progress',
}
const translate = (messages: Record<string,string>) => (key: string, fields: Record<string, string | number> = {}) => {
  if (messages === english && key === 'stats.counts') {
    return `${fields.turns} ${fields.turns === 1 ? 'turn' : 'turns'} ${fields.steps} ${fields.steps === 1 ? 'step' : 'steps'}`
  }
  return (messages[key] ?? key).replace(/\{(\w+)\}/g, (placeholder, name) =>
    fields[name] == null ? placeholder : String(fields[name]))
}
const zh = translate(labels), en = translate(english)
const language = () => /^en\b/i.test(document.documentElement.lang) ? en : zh
const t = (key: string, fields?: Record<string, string | number>) => language()(key, fields)
const emptyCatalog: ModelCatalog = []

function Portal({ children, onKeyDown }: { children: ReactNode; onKeyDown?: (e: KeyboardEvent) => void }) {
  useEffect(() => {
    if (!onKeyDown) return
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [onKeyDown])
  return createPortal(children, document.body)
}

function LiveElapsed({ running, started, ended }: { running: boolean; started: number; ended?: number }) {
  const [now, setNow] = useState(Date.now)
  useEffect(() => {
    if (!running) return
    const id = window.setInterval(() => setNow(Date.now()), LIVE_RUN_CLOCK_INTERVAL_MS)
    return () => window.clearInterval(id)
  }, [running])
  if (!Number.isFinite(started) || (!running && !Number.isFinite(ended))) return null
  return <ElapsedPill started={started} ended={ended} elapsed={Math.max(0, (ended ?? now) - started)} t={t} />
}

export function DumpsComposerStats({ chat, mode, catalog = emptyCatalog }: {
  chat: StatsChat
  mode: 'compact' | 'detailed'
  catalog?: ModelCatalog
}) {
  const getProjection = useMemo(() => selectPerformance(chat, catalog), [chat, catalog])
  const t = language()
  const view = useSyncExternalStore(chat.subscribe, getProjection)
  useEffect(() => {
    const ctx = new Context()
    installIconSprite(ctx, undefined)
    return () => { void ctx.fiber.dispose().catch(() => {}) }
  }, [])
  if (!view.current) return null
  return (
    <div key={view.sessionId} data-natsum-composer-stats data-composer-dock
      className="natsum-dumps-theme natsum-composer-stats">
      <LiveElapsed key={view.current.id} {...view.current} />
      {/* DSH 分组：轮数/步数/速度胶囊可点开聚合弹窗，总用量、缓存命中与上下文占用
          一并进入该弹窗；用量胶囊自带同款弹窗（总量进标题、计费桶进正文），
          输入框下与消息轮尾的用量胶囊都可点开（见 ComposerStatsPills）。 */}
      <ActivityPill stats={view.sessionStats} usage={view.tokenUsage} contextPressure={view.contextPressure} mode={mode} t={t} />
      <UsagePill usage={view.tokenUsage} mode={mode} t={t} />
      <ContextMeter Portal={Portal} t={t}
        useProjection={(key: string) => key === 'contextPressure' ? view.contextPressure
          : key === 'contextBreakdown' ? view.contextBreakdown : undefined} />
    </div>
  )
}

export { projectPerformance, lastContext } from './composer-metrics.ts'
// 轮尾用量复用 DSH 用量统计组件（ComposerStatsPills），与输入区胶囊同一版式。
export { UsagePill, ActivityPill, ElapsedPill } from './ComposerStatsPills.tsx'
export const dumpsStatsTranslate = t
