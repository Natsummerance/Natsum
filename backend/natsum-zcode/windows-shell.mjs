// Translate only the carrier emitted by ZCode's execution-command and
// cwd-capture adapters. The approved command text is never tokenized or
// split. Keep the native cwd checkpoint and the original process pipes.
import {win32} from 'node:path'
import {tmpdir} from 'node:os'
import {windowsShell,payload,commandFromEnvironment} from '../natsum-dsh/windows-command.mjs'

// The Windows CLI supports cmd or Git Bash as its transport. Select cmd via
// the native preferences RPC so it never starts an MSYS login shell to build
// a snapshot before the confined PowerShell command. Keep all other settings.
export function zcodeWindowsPreferences(preferences,systemRoot=process.env.SystemRoot??process.env.SYSTEMROOT) {
 if(!systemRoot||!win32.isAbsolute(systemRoot))throw Error('Windows system directory unavailable')
 return {...preferences,integratedTerminalShell:{mode:'shell',dialect:'cmd',id:'natsum:windows',
   label:'Windows PowerShell',path:win32.join(systemRoot,'System32','cmd.exe')}}
}

const cmdSuffix=/\r\nset "__zcode_status=%ERRORLEVEL%"\r\nif "%__zcode_status%"=="0" cd > "([^"\r\n]+)"\r\nexit \/b %__zcode_status%$/
const bashSuffix=/\n__zcode_status=\$\?\nif \[ "\$__zcode_status" -eq 0 \]; then pwd -P > '([^\n]+)'; fi\nexit "\$__zcode_status"$/

export function zcodeWindowsShell(options,shell=windowsShell,temp=tmpdir()) {
 const argv=options.args
 if(!Array.isArray(argv))return options
 const cmd=/(?:^|[\\/])cmd(?:\.exe)?$/i.test(options.file)&&argv.length===5&&
   argv.slice(1,4).join(' ').toLowerCase()==='/d /s /c'&&options.windowsVerbatimArguments&&
   argv[4].startsWith('"')&&argv[4].endsWith('"')
 const bash=/(?:^|[\\/])bash(?:\.exe)?$/i.test(options.file)&&argv[1]==='-c'&&
   (argv.length===3||argv.length===4&&argv[2]==='-l')
 if(!cmd&&!bash)return options
 let source=cmd?argv[4].slice(1,-1):argv.at(-1)
 const match=source.match(cmd?cmdSuffix:bashSuffix)
 if(match){
  const capture=win32.normalize(cmd?match[1]:match[1].replaceAll("'\\''","'").replace(/^\/([a-z])\//i,'$1:/'))
  const leaf=win32.basename(capture)
  if(!/^zcode-[\da-f-]{36}-cwd$/i.test(leaf)||win32.relative(temp,capture)!==leaf)
   throw Error('ZCode working directory checkpoint is outside its private temporary directory')
  // UTF-8 without BOM, just like readCapturedCwd expects. Never interpolate
  // an unquoted path into a PowerShell program.
  source=source.slice(0,match.index)+'\nif (!$?) { if ($LASTEXITCODE) { exit $LASTEXITCODE }; exit 1 }\n'+
    "[IO.File]::WriteAllText('"+capture.replaceAll("'","''")+"', $PWD.ProviderPath)"
 } else if(cmd&&!options.shell)return options // .cmd shim with literal argv
 const {command,args}=shell()
 const envPairs=options.envPairs.filter(value=>!/^(?:SHELL=|NATSUM_|OPENAI_|ANTHROPIC_|BASH_ENV=|ZCODE_PERSONAL_PROVIDER_CONFIG_FILE=)/i.test(value))
 const fields=payload(source)
 // Preserve newlines and quotes across CreateProcess. CPython-style argv
 // quoting isn't PowerShell's grammar, even for a short script.
 const script=commandFromEnvironment(fields,Boolean(match))
 for(const [key,value] of Object.entries(fields))envPairs.push(key+'='+value)
 return {...options,file:command,args:[command,...args,script],shell:false,windowsVerbatimArguments:false,
  windowsHide:true,envPairs:[...envPairs,'SHELL='+command]}
}
