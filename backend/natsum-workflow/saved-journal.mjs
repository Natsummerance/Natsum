// Only the private host channel can choose this location. Preserve the engine's
// journal, including the settle order, instead of replaying a list of prompts.
import { randomUUID } from 'node:crypto'
import { readFileSync, writeFileSync, renameSync, rmSync } from 'node:fs'
import { join } from 'node:path'
import { InMemoryJournalStore } from './vendor/dynamic-workflow/dist/index.js'

export function savedJournal(command, managed) {
  const { runId, sessionId, digest } = command
  const journal = new InMemoryJournalStore()
  const path = key => {
    if (!/^[a-f0-9]{32}$/.test(key)) throw Error('Invalid saved workflow id')
    return join(managed.root, key + '.engine')
  }
  const filename = path(runId)
  let sequence = 0
  if (managed.restore) {
    const snapshot = JSON.parse(readFileSync(path(managed.restore), 'utf8'))
    const previous = snapshot.run
    if (previous.runId !== managed.restore || previous.parentSessionId !== sessionId ||
        previous.scriptHash !== digest || previous.status === 'completed') {
      throw Error('The saved workflow checkpoint does not match this run')
    }
    // A settings amendment runs the *same* program and arguments. Restore
    // completed nodes under the successor ID. The engine owns cache hit checks
    // and in-flight asks. The predecessor stays readable and unmodified.
    const successor = managed.restore !== runId
    journal.createRun({ ...previous, runId, toolCallId: managed.toolCallId,
      caps: { maxConcurrency: managed.limit }, ...(successor ? { resumedFrom: managed.restore } : {}) })
    for (const actor of snapshot.actors) journal.putActor({ ...actor, runId })
    for (const node of snapshot.nodes) journal.putNode({ ...node, runId })
    for (const { event } of snapshot.events) {
      const data = event.runId === managed.restore ? { ...event, runId } : event
      journal.appendEvent(runId, data)
    }
    sequence = snapshot.sequence
  }
  function save(run) {
    const record = journal.getRun(runId)
    if (!record || run.savedSequence === run.sequence) return
    const snapshot = {
      run: record, sequence: run.sequence,
      actors: journal.listActors(runId, { withPersona: true }),
      nodes: journal.listNodes(runId, { kinds: 'all', withResult: true }),
      events: journal.listEvents(runId, { types: 'all', reportItems: 'all' }),
    }
    const temporary = filename + '.' + randomUUID() + '.tmp'
    try {
      writeFileSync(temporary, JSON.stringify(snapshot), { flag: 'wx', mode: 0o600 })
      renameSync(temporary, filename)
    } finally {
      rmSync(temporary, { force: true })
    }
    run.savedSequence = run.sequence
  }
  return { journal, sequence, save }
}
