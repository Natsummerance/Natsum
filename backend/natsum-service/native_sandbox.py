"""Constrain writes from native tools without replacing their process model.

DSH and Codex launch their own jobs. The other five adapters only auto-approve
shell commands if this launcher has established an OS write boundary.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from host_platform import TARGET, CODEX_TRIPLE

BACKEND = Path(__file__).resolve().parents[1]


def _codex_namespace_blocked(env):
    """Detect denial during namespace creation or isolated loopback setup."""
    bundled=BACKEND/'natsum-codex/node_modules'/('@openai/codex-'+TARGET)/'vendor'/CODEX_TRIPLE/'bin/codex'
    binary=env.get('NATSUM_CODEX_BINARY') or str(bundled)
    if not os.path.isfile(binary):
        return False
    try:
        result=subprocess.run([binary,'sandbox','linux','--','/bin/true'],
                              env={**env,'CODEX_HOME':env['NATSUM_NATIVE_PROFILE']},cwd=env['TMPDIR'],
                              stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,timeout=8)
    except (OSError,subprocess.TimeoutExpired):
        return False
    return bool(result.returncode and any(
        line.startswith(b'bwrap:') and (b'namespace' in line or line.startswith(b'bwrap: loopback:')) and
        any(word in line for word in (b'no permissions',b'not permitted',b'permission denied'))
        for line in result.stderr.lower().splitlines()))


def _probe(args, env):
    try:
        result = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, env=env, timeout=3)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def _landlock_filesystem(launcher, env):
    verdict = _probe([str(launcher), '--probe'], env)
    if verdict == b'landlock: fully enforced':
        return True
    if verdict != b'landlock: partially enforced (older ABI)':
        return False
    # DSH also calls ABI 3 and 4 partial because they lack the device ioctl
    # rule added in ABI 5. Test ordinary file writes and truncate, including
    # execution of the bundled interpreter through the host's actual loader.
    probe = """
import os,sys
own,other=sys.argv[1:]
with open(own,'x') as proof:
    proof.write('ok')
for effect in (lambda:os.open(other,os.O_WRONLY),lambda:os.truncate(other,0)):
    try:effect()
    except PermissionError:continue
    raise SystemExit(1)
print('confined')
"""
    try:
        with tempfile.TemporaryDirectory(prefix='natsum-fs-',dir=env.get('TMPDIR')) as check:
            inside = Path(check)/'allow'
            inside.mkdir()
            outside = Path(check)/'deny'
            outside.write_bytes(b'unchanged')
            result = _probe([str(launcher),'--ro','/','--rw','/dev/null','--rw',str(inside),'--',
                             sys.executable,'-I','-B','-S','-c',probe,str(inside/'proof'),str(outside)],env)
            return result == b'confined' and outside.read_bytes()==b'unchanged' and (inside/'proof').read_bytes()==b'ok'
    except OSError:
        return False


def _linux_launcher(roots, env):
    # Mirror DSH's native probe instead of testing only for a launcher binary.
    # An older ABI can allow truncation even when ordinary open(O_WRONLY) fails.
    package = '@deepseek-ai/node-addon-system-' + TARGET + '/bin/landlock-run'
    for owner in (BACKEND/'natsum-dsh', BACKEND.parent/'runtime/deps/dsh'):
        launcher = owner/'node_modules'/package
        if launcher.is_file() and _landlock_filesystem(launcher, env):
            args = [str(launcher), '--ro', '/', '--rw', '/dev/null']
            for root in roots:
                args.extend(('--rw', str(root)))
            return [*args, '--']
    # Optional host fallback for kernels with no complete Landlock support.
    # Never search a user-controlled workspace or PATH for a sandbox binary.
    for program in ('/usr/bin/bwrap', '/bin/bwrap'):
        if not os.path.isfile(program):
            continue
        args = [program, '--die-with-parent', '--unshare-pid', '--ro-bind', '/', '/',
                '--dev', '/dev', '--proc', '/proc']
        for root in roots:
            args.extend(('--bind', str(root), str(root)))
        args.append('--')
        if _probe([*args, '/bin/true'], env) is not None:
            return args
    return None


def workspace_command(command,executor,context,env,*,leases=None):
    env.pop('NATSUM_WORKSPACE_SANDBOX', None)
    env.pop('NATSUM_FILE_TOOLS_ONLY', None)
    env.pop('NATSUM_DSH_JOB_GRANT', None)
    env.pop('NATSUM_WINDOWS_SANDBOX_PREFIX', None)
    permission='read-only' if context.get('planMode') else context.get('permission')
    if permission=='danger-full-access':
        return command
    writable=permission=='workspace-write' or (permission=='read-only' and context.get('manualApproval') is True
                                                and not context.get('planMode') and not context.get('parentWorkflowSession'))
    if sys.platform=='darwin' and env.get('TMPDIR'):
        # BSD mktemp otherwise ignores the process's private TMPDIR. Place
        # only our immutable launcher on PATH, never a writable temp folder.
        helpers=BACKEND/'natsum-service/macos-bin'
        env['PATH']=os.pathsep.join((str(helpers),env.get('PATH') or os.defpath))
    if executor=='dsh':
        if sys.platform=='win32' and writable:
            # Keep the SDK unsandboxed, just like DSH. Its shell provider
            # uses our revocable ACL lease instead of a standing workspace
            # ACE. The original runner handles hard read-only calls.
            from native_windows import acl_launcher
            private=Path(env['TMPDIR']).resolve(strict=True)
            workspace=Path(context['workspace']).resolve(strict=True)
            if leases is not None and acl_launcher([private,workspace],private,env,leases):
                env['NATSUM_DSH_JOB_GRANT']='1'
            else:
                env['NATSUM_FILE_TOOLS_ONLY']='1'
        if sys.platform=='linux' and not env.get('NATSUM_DSH_CLI'):
            # An installed bwrap may lack namespaces. Older Landlock ABIs
            # may miss truncate. Probe the available runners, but let DSH
            # launch its own command, without an outer nested sandbox.
            if _linux_launcher([],env) is None:
                env['NATSUM_FILE_TOOLS_ONLY']='1'
        return command
    if executor=='codex' and sys.platform!='win32' and (sys.platform!='linux' or not _codex_namespace_blocked(env)):
        return command
    # The Windows unelevated sandbox refuses split writable roots. Use the
    # same per-session DSH restricted token for the app-server and children.
    # Codex switches to externalSandbox only after the ACL probe succeeds.
    # Some distributions allow Electron's sandbox but deny bwrap a
    # namespace or a private loopback. Use the same tested OS write scope
    # as the other kernels for the whole app-server and its descendants.
    # These values come only from start_native. Keep Unix sockets short and
    # session-owned, even for a worktree with a long absolute path.
    temporary=Path(env['TMPDIR']).resolve(strict=True)
    profile=Path(env['NATSUM_NATIVE_PROFILE']).resolve(strict=True)
    roots=[profile,temporary]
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
    # 手动模式由各内核在工具执行前逐项审批。批准的操作仍限于该工作区。
    # 计划及普通硬只读进程始终没有工作区写权限。
    if writable:
        roots.append(Path(context['workspace']).resolve(strict=True))
    roots=list(dict.fromkeys(roots))
    if any(path==Path(path.anchor) or not path.is_dir() for path in roots):
        raise ValueError('Native write scope requires a non-root directory')
    if sys.platform!='darwin':
        launcher = None
        if sys.platform=='linux':
            launcher=_linux_launcher(roots,env)
        elif sys.platform=='win32' and leases is not None:
            from native_windows import acl_launcher
            launcher=acl_launcher(roots,temporary,env,leases)
        if launcher:
            env['NATSUM_WORKSPACE_SANDBOX']='1'
            if (sys.platform=='win32' and executor=='loop' and len(command)==2
                    and command[0]==sys.executable
                    and Path(command[1])==BACKEND/'natsum-loop/main.py'
                    and Path(command[1]).resolve(strict=True)==BACKEND/'natsum-loop/main.py'):
                # The signed-in user must create Loop's private lock files.
                # The trusted transport does that before putting the actual
                # Rust runtime and all its subprocesses inside the ACL job.
                env['NATSUM_WINDOWS_SANDBOX_PREFIX']=json.dumps(launcher,separators=(',',':'))
                return command
            if (sys.platform=='win32' and executor in ('pi','claude','codex','opencode','zcode')
                    and len(command)>1 and Path(command[0]).name.lower() in ('node','node.exe')):
                # libuv cannot open named pipes inside a WRITE_RESTRICTED
                # token. Keep the trusted transport outside and have it
                # create stdio for the confined CLI before spawning it.
                env['NATSUM_WINDOWS_SANDBOX_PREFIX']=json.dumps(launcher,separators=(',',':'))
                return command
            return [*launcher,*command]
        # If neither kernel mechanism is usable, keep native file and search
        # tools, but do not present an unbounded command as a workspace action.
        env['NATSUM_FILE_TOOLS_ONLY']='1'
        return command
    # Pass canonical paths as SBPL parameters, not as executable source.
    env['NATSUM_WORKSPACE_SANDBOX']='1'
    args=['/usr/bin/sandbox-exec']
    rules=['(version 1)','(allow default)','(deny file-write*)',
           '(allow file-write* (literal "/dev/null"))']
    for n,path in enumerate(roots):
        key=f'ROOT_{n}'
        args.extend(['-D',f'{key}={path}'])
        rules.append(f'(allow file-write* (subpath (param "{key}")))')
    return [*args,'-p','\n'.join(rules),*command]
