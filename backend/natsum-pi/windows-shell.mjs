// Pi's Windows Bash transport puts the exact command in PI_BASH_COMMAND to
// avoid MSYS argv truncation. Preserve the native process/stdio lifecycle,
// replacing only that carrier inside the already confined Windows CLI.
import {windowsShell,payload,commandFromEnvironment} from '../natsum-dsh/windows-command.mjs'

export function piWindowsShell(options,shell=windowsShell) {
 const argv=options.args
 if(!Array.isArray(argv)||argv.length!==3||argv[1]!=='-c'||
    !/(?:^|[\\/])bash(?:\.exe)?$/i.test(options.file)||!argv[2].includes('PI_BASH_COMMAND'))return options
 const pair=options.envPairs?.find(value=>/^PI_BASH_COMMAND=/i.test(value))
 if(!pair)throw Error('Pi did not provide a Windows command')
 const source=pair.slice(pair.indexOf('=')+1)
 const {command,args}=shell()
 const envPairs=options.envPairs.filter(value=>!/^(?:PI_BASH_COMMAND=|SHELL=|NATSUM_|OPENAI_|ANTHROPIC_|BASH_ENV=)/i.test(value))
 const fields=payload(source)
 const script=commandFromEnvironment(fields)
 for(const [key,value] of Object.entries(fields))envPairs.push(key+'='+value)
 return {...options,file:command,args:[command,...args,script],windowsVerbatimArguments:false,
  windowsHide:true,envPairs:[...envPairs,'SHELL='+command]}
}
