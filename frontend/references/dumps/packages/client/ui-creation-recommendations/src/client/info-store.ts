import { createSnapshotStore, type SnapshotStore } from '@dumps/dumps-client-store'

/** Remember the dismissed creation notice across sessions in this browser.
 * @returns a plugin-owned preference; unavailable storage only disables persistence.
 */
export function createCreationInfoStore(): SnapshotStore<boolean> {
  return createSnapshotStore(false, { persist: { name: 'dumps.creation-recommendations.info-dismissed' } })
}
