#!/usr/bin/env node
// Thin process wrapper; the Python implementation owns the protocol and task isolation.
import { spawn } from 'node:child_process'
import { fileURLToPath } from 'node:url'

const script = fileURLToPath(new URL('./main.py', import.meta.url))
const child = spawn('/usr/bin/python3', [script, ...process.argv.slice(2)], { stdio: 'inherit', env: process.env })
for (const sig of ['SIGTERM', 'SIGINT']) {
  process.on(sig, () => { if (child.exitCode === null) child.kill(sig) })
}
child.on('error', () => {
  process.stdout.write(JSON.stringify({kind: 'error', message: 'Unable to start OpenCode bridge'}) + '\n')
  process.exitCode = 1
})
child.on('exit', (code, signal) => { process.exitCode = code ?? (signal ? 1 : 0) })
