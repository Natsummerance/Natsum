// macOS Seatbelt launcher. workflow-isolate.mjs selects a separate WASM cell
// on Windows/Linux. Never execute a user .dwf.ts using node:vm alone.
import {realpathSync} from 'node:fs'
import {sep} from 'node:path'
const entry=realpathSync(process.argv[2]), cwd=realpathSync(process.cwd()), node=realpathSync(process.execPath)
if(!entry.startsWith(cwd+sep)||process.platform!=='darwin'||typeof process.execve!=='function') throw Error('Local workflow sandbox unavailable')
const path=JSON.stringify
const profile=['(version 1)','(allow default)','(deny network*)','(deny file-write* (subpath "/"))',
  '(deny file-read-data (subpath "/Users") (subpath "/Volumes") (subpath "/private/var/folders") (subpath "/private/etc"))',
  '(allow file-read-data (subpath '+path(cwd)+') (literal '+path(node)+'))',
  '(deny process-exec)','(allow process-exec (literal '+path(node)+'))','(deny process-fork)'].join('\n')
const cmd='/usr/bin/sandbox-exec'
process.execve(cmd,[cmd,'-p',profile,node,'--max-old-space-size=128','--permission','--allow-fs-read='+entry,entry],
  {HOME:cwd,TMPDIR:cwd,LANG:'en_US.UTF-8',PATH:'/usr/bin:/bin'})
