import type { Context } from '@dumps/cordis'
import { apply, inject } from '../../references/dumps/packages/client/ui-goal/src/client/index.ts'

/** Upstream plugin entry and its unchanged service-injection declaration. */
export const dumpsGoalPlugin = { name: '@dumps/dumps-client-ui-goal', inject, apply }

export type NativePluginActivation =
  | { status: 'unavailable'; missing: string[] }
  | { status: 'active'; dispose: () => Promise<void> }

/**
 * Install the complete upstream plugin on an existing real Cordis context.
 * Missing services return immediately; no surrogate services are fabricated.
 */
export async function activateDumpsGoalPlugin(ctx: Context): Promise<NativePluginActivation> {
  const missing = inject.filter(name => ctx.get(name) === undefined)
  if (missing.length) return { status: 'unavailable', missing }
  const fiber = ctx.plugin(dumpsGoalPlugin)
  try { await fiber.await() }
  catch (error) { await fiber.dispose(); throw error }
  return { status: 'active', dispose: () => fiber.dispose() }
}
