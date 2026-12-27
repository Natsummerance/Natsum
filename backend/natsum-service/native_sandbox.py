"""macOS file-write boundary for Natsum's resident and one-shot CLI profiles.

Network, the model relay and read access stay on the normal native path. DSH
and Codex already launch their own Seatbelt jobs. macOS refuses to nest them.
"""
from pathlib import Path
import sys


def workspace_command(command,executor,context,env):
    if sys.platform!='darwin':
        return command
    permission='read-only' if context.get('planMode') else context.get('permission')
    if permission=='danger-full-access' or executor in ('dsh','codex'):
        return command
    # These values come only from start_native. Keep Unix sockets short and
    # session-owned, even for a worktree with a long absolute path.
    temporary=Path(env['TMPDIR']).resolve(strict=True)
    profile=Path(env['NATSUM_NATIVE_PROFILE']).resolve(strict=True)
    roots=[profile,temporary]
    env['NATSUM_WORKSPACE_SANDBOX']='1'
    if executor=='loop':
        env['NATSUM_LOOP_SOCKET_DIR']=str(temporary/'loop')
    if executor=='claude':
        env['CLAUDE_CODE_TMPDIR']=str(temporary)
    if executor=='zcode' and env.get('NATSUM_ZCODE_HOME'):
        roots.append(Path(env['NATSUM_ZCODE_HOME']).resolve(strict=True))
        if env.get('ZCODE_GEN_UI_OUTPUT_ROOT'):
            root=Path(context.get('dataRoot') or profile).resolve(strict=True)
            visual=root/'features'/'.gloom'/'v2'/'visualizations'
            if Path(env['ZCODE_GEN_UI_OUTPUT_ROOT']).resolve()!=visual:
                raise ValueError('Invalid Gloom visualization output directory')
            visual.mkdir(parents=True,exist_ok=True,mode=0o700)
            roots.append(visual)
    if permission=='workspace-write':
        roots.append(Path(context['workspace']).resolve(strict=True))
    # Pass canonical paths as SBPL parameters, not as executable source.
    args=['/usr/bin/sandbox-exec']
    rules=['(version 1)','(allow default)','(deny file-write*)',
           '(allow file-write* (literal "/dev/null"))']
    for n,path in enumerate(dict.fromkeys(roots)):
        if path==Path(path.anchor):
            raise ValueError('Native write scope cannot be a filesystem root')
        key=f'ROOT_{n}'
        args.extend(['-D',f'{key}={path}'])
        rules.append(f'(allow file-write* (subpath (param "{key}")))')
    return [*args,'-p','\n'.join(rules),*command]
