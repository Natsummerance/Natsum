// Browser side of Dumps' typed api/terminal-controller. The parent owns every
// PTY handle and enforces the selected session. Streams stay on the local RPC.
;(() => {
  const roster = new EventTarget()
  const changed = () => roster.dispatchEvent(new Event('change'))

  function positional(endpoint, args) {
    if (Array.isArray(args)) return args
    const session = args.agentId ?? args.sessionId
    switch (endpoint) {
      case 'terminal/create': return [session, args.request]
      case 'terminal/rename': return [session, args.id, args.title]
      case 'terminal/retain': case 'terminal/attach': case 'terminal/close': return [session, args.id]
      default: return [session]
    }
  }
  function valueOf(result) {
    if (result.ok) return result.value
    throw Object.assign(new Error(result.error.message), {code: result.error.code, details: result.error.details})
  }
  async function call(endpoint, args, signal, request) {
    const result = await request(endpoint, positional(endpoint, args), signal)
    if (result.ok && ['terminal/create', 'terminal/rename', 'terminal/close'].includes(endpoint)) changed()
    return result
  }

  // Keep just one outstanding uplink read. Input wakes the poll immediately,
  // without replaying a write if acknowledgement or attachment is interrupted.
  function sleeper(signal) {
    let dirty = false, resume
    const wake = () => {
      if (resume) resume()
      else dirty = true
    }
    signal.addEventListener('abort', wake, {once: true})
    return {
      wake,
      wait(ms) {
        if (dirty || signal.aborted) { dirty = false; return Promise.resolve() }
        return new Promise(resolve => {
          const timer = ms === undefined ? undefined : setTimeout(wake, ms)
          resume = () => { clearTimeout(timer); resume = undefined; resolve() }
        })
      },
      dispose() {
        signal.removeEventListener('abort', wake)
        resume?.()
      },
    }
  }

  async function* open(endpoint, payload, signal, request, uplink) {
    const args = positional(endpoint, payload)
    const sleep = sleeper(signal)
    let reader
    try {
      if (endpoint === 'terminal/watch') {
        roster.addEventListener('change', sleep.wake)
        let previous
        while (!signal.aborted) {
          const terminals = valueOf(await request('terminal/list', args, signal))
          const signature = JSON.stringify(terminals)
          if (signature !== previous) { previous = signature; yield terminals }
          await sleep.wait()
        }
        return
      }
      if (endpoint === 'terminal/retain') {
        let state
        while (!signal.aborted) {
          const info = valueOf(await request(endpoint, args, signal))
          if (!state) yield {type: 'retained'}
          else if (state !== info.state) changed()
          state = info.state
          await sleep.wait(20000)
        }
        return
      }
      if (endpoint !== 'terminal/attach') throw new Error('未知的终端数据流')
      const key = crypto.randomUUID()
      const streamArgs = [...args, key]
      const snapshot = valueOf(await request(endpoint, streamArgs, signal))
      let info = snapshot.info, sequence = snapshot.sequence
      yield snapshot
      let next, failure
      reader = uplink?.[Symbol.asyncIterator]()
      const pull = () => {
        reader?.next().then(item => {
          if (!item.done) { next = item.value; sleep.wake() }
        }, error => { failure = error; sleep.wake() })
      }
      pull()
      while (!signal.aborted && info.state === 'running') {
        await sleep.wait(120)
        if (signal.aborted) return
        if (failure) throw failure
        const command = next
        next = undefined
        const params = command ? [...streamArgs, command] : streamArgs
        const reply = valueOf(await request('terminal/stream', params, signal))
        if (signal.aborted) return
        if (command) {
          yield {type: 'ack', sequence: command.sequence, ...(reply.refused ? {refusal: 'not-running'} : {})}
          pull()
        }
        if (reply.data) yield {type: 'output', sequence: ++sequence, data: reply.data}
        if (info.state !== reply.info.state || info.cols !== reply.info.cols ||
            info.rows !== reply.info.rows || info.title !== reply.info.title) {
          info = reply.info
          changed()
          yield {type: 'state', info, writable: info.state === 'running'}
        }
      }
    } finally {
      roster.removeEventListener('change', sleep.wake)
      sleep.dispose()
      await reader?.return?.()
    }
  }

  window.NatsumTerminal = {call, open}
})()
