"""Verify distributable inputs and archives without starting an app or loading a model."""
import argparse
import ast
import hashlib
import json
from pathlib import Path
import tarfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / '.release'
CORE_REQUIRED = (
    'backend/native-runtime.mjs', 'backend/native-cc-switch.mjs', 'backend/natsum-service/service.py',
    'backend/natsum-service/native.py', 'backend/natsum-service/executors.py',
    'backend/natsum-service/kernel_install.py', 'backend/natsum-service/kernel_archive.py',
    'backend/natsum-service/runs.py', 'backend/natsum-core/src/runs-jsonl.mjs',
    'backend/natsum-service/remote.py', 'backend/natsum-service/native_actors.py',
    'backend/natsum-service/auxiliary.py', 'backend/natsum-service/pi_config.py',
    'backend/natsum-service/cc_switch.py', 'backend/natsum-service/native_browser.py',
    'backend/natsum-service/native_app_input.py', 'backend/natsum-service/native_sampling.py',
    'backend/natsum-service/native_attachments.py', 'backend/natsum-service/native_subagent_rows.py',
    'backend/natsum-service/native_projection.py', 'backend/natsum-service/native_interactions.py',
    'backend/natsum-service/native_usage.py', 'backend/natsum-service/native_control.py',
    'backend/natsum-service/zcode_home.py', 'backend/natsum-service/native_sandbox.py',
    'backend/natsum-service/native_windows.py', 'backend/natsum-service/file_approval.py',
    'backend/natsum-loop/win_runtime.py', 'backend/natsum-dsh/sandbox-pipes.mjs',
    'backend/natsum-workflow/workflow-isolate.mjs', 'backend/natsum-workflow/isolated-cell.mjs',
    'backend/natsum-core/src/native-terminal.mjs', 'backend/natsum-core/src/native-desktop.mjs',
    'backend/natsum-electron/update-feed.mjs', 'backend/natsum-electron/update-controller.mjs',
    'backend/natsum-electron/update-download.mjs', 'backend/natsum-electron/host-platform.mjs',
    'docs/desktop-assets-lock.json',
    'backend/natsum-mcp/pi-web/local-web-core.mjs', 'backend/natsum-mcp/pi-web/public-network.mjs',
    'backend/natsum-service/thread_goals.py', 'backend/natsum-service/workflow_commands.py',
    'backend/natsum-service/queue_commands.py', 'backend/natsum-service/native_turn_commands.py',
    'backend/natsum-claude/tool-calls.mjs', 'backend/natsum-codex/requests.mjs',
    'backend/natsum-codex/session-controls.mjs', 'backend/natsum-opencode/goals.mjs',
    'backend/natsum-service/titles.py', 'backend/natsum-pi/quality-compaction.ts',
    'backend/natsum-pi/compaction-extension.ts', 'backend/natsum-dsh/compaction.mjs',
    'backend/natsum-dsh/local-compactor/index.mjs',
    'backend/natsum-dsh/local-compactor/diagnostics.mjs', 'docs/compaction-source-lock.json',
    'backend/natsum-core/src/automation-accounts.mjs',
    'backend/natsum-core/src/local-dispatch.mjs', 'backend/natsum-core/src/upstream-services.mjs',
    'backend/natsum-pi/native-runner.mjs', 'backend/natsum-pi/permission-extension.ts',
    'backend/natsum-codex/run.mjs', 'backend/natsum-dsh/runner.mjs',
    'backend/natsum-opencode/runner.mjs', 'backend/natsum-loop/main.py',
    'backend/natsum-zcode/runner.mjs', 'backend/natsum-zcode/plugin-path.cjs', 'backend/natsum-claude/run.mjs',
    'backend/natsum-pocket/dist/main.mjs', 'backend/natsum-pocket/assets/apple-touch-icon.png',
    'backend/natsum-pocket/assets/icon-192.png', 'backend/natsum-pocket/assets/icon-512.png',
    'backend/natsum-pocket/LICENSE', 'backend/natsum-pocket/upstream.json',
    'frontend/gloom-app/natsum-web-dist/natsum.html',
    'docs/file-tools-lock.json', 'docs/zcode-runtime-lock.json',
    'docs/chisel-runtime-lock.json', 'docs/zcode-linux-native-lock.json',
)


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def check_core():
    archive = OUT / 'core.zip'
    expected = (OUT / 'core.sha256').read_text().split()[0]
    if sha(archive) != expected:
        raise ValueError('core.zip SHA-256 mismatch')
    with zipfile.ZipFile(archive) as bundle:
        names = set(bundle.namelist())
        required=set(CORE_REQUIRED)
        source_manifest=json.loads((ROOT/'packaging/source-manifest.json').read_text())
        required.update(name for name in source_manifest['required'] if name.startswith('backend/natsum-')
                        and not name.startswith('backend/natsum-deeksuck/') and name.endswith(('.py','.ts','.mjs')))
        for row in json.loads((ROOT/'docs/compaction-source-lock.json').read_text())['sources']:
            if row.get('destinationSha256') and sha(ROOT/row['destination'])!=row['destinationSha256']:
                raise ValueError('Compactor differs from local source record: '+row['destination'])
        syntax=ast.parse((ROOT/'backend/natsum-service/native.py').read_text())
        for node in syntax.body:
            if not (isinstance(node,ast.Assign) and any(isinstance(target,ast.Name) and target.id=='WORKERS' for target in node.targets)):
                continue
            for key,value in zip(node.value.keys,node.value.values):
                if isinstance(key,ast.Constant) and isinstance(value,(ast.Tuple,ast.List)) and isinstance(value.elts[1],ast.Constant):
                    required.add('backend/natsum-'+key.value+'/'+value.elts[1].value)
        for name in required:
            if name not in names:
                raise ValueError('Missing core entry: ' + name)
            if bundle.read(name) != (ROOT / name).read_bytes():
                raise ValueError('Stale core entry: ' + name)
        for name in names:
            if Path(name).is_absolute() or '..' in Path(name).parts:
                raise ValueError('Unsafe core entry: ' + name)
            if Path(name).name == '.env' or name.startswith(('runtime/', 'sessions/', 'credentials/')):
                raise ValueError('Private state in core archive: ' + name)
    return {'archive': str(archive.relative_to(ROOT)), 'files': len(names), 'required': len(required)}


def runtime_digest(base):
    """Canonical content digest of Node, Python, helpers, libraries and notices."""
    rows=[]
    for path in sorted(base.rglob('*')):
        key=path.relative_to(base).as_posix()
        if key in ('kernels.tgz','kernels.sha256'):continue
        if path.is_symlink():
            if not path.resolve(strict=True).is_relative_to(base):
                raise ValueError('Unexpected external runtime link: '+key)
            value='link:'+path.readlink().as_posix()
        elif path.is_dir():value='dir'
        elif path.is_file():value=sha(path)
        else:raise ValueError('Unexpected runtime file: '+key)
        rows.append([key,value])
    return hashlib.sha256(json.dumps(rows,ensure_ascii=True,separators=(',',':')).encode()).hexdigest()


def verified_runtime(base, platform, digest):
    lock=json.loads((ROOT/'docs/desktop-runtimes-lock.json').read_bytes())
    entry=lock['platforms'][platform]
    if lock['desktopAssets']!=sha(ROOT/'docs/desktop-assets-lock.json'):
        raise ValueError('Upstream runtime assets have changed; rebuild and audit from source')
    if entry['kernels']!=digest or entry['runtime']!=runtime_digest(base):
        raise ValueError('Runtime differs from the verified release: '+platform)
    return entry


def check_kernel(platform, *, locked=False):
    import gzip
    import tempfile
    from desktop_assets import CACHE, FILES, asset
    from desktop_bundle import PLUGINS, TRIPLES, extract, checked_name

    base = OUT / 'desktop' / platform
    archive = base/'kernels.tgz'
    digest=sha(archive)
    if digest != archive.with_suffix('.sha256').read_text().strip():
        raise ValueError('Kernel SHA-256 mismatch: ' + platform)
    receipt=verified_runtime(base,platform,digest) if locked else None
    win = platform == 'win32-x64'
    ext = '.exe' if win else ''
    pi, dsh = ('backend/natsum-'+name+'/node_modules/' for name in ('pi','dsh'))
    triple = {'win32-x64':'x86_64-pc-windows-msvc','linux-x64':'x86_64-unknown-linux-musl'}.get(platform,TRIPLES[platform])
    codex = f'backend/natsum-codex/node_modules/@openai/codex-{platform}/vendor/{triple}/'
    loop = 'runtime/deps/loop/loop-' + TRIPLES[platform] + '/loop' + ext
    pty = dsh+'node-pty/prebuilds/'+platform+'/'
    git = 'runtime/deps/git/'
    cli = [codex+'bin/codex'+ext, codex+'codex-path/rg'+ext, loop,
           git+('cmd/git.exe' if win else 'bin/git'),
           *('runtime/deps/'+s+ext for s in ('new-api/new-api','chisel/chisel','file-tools/fd','opencode/opencode'))]
    required = {pi+'@earendil-works/pi-coding-agent/dist/bundle/cli.js',
                pi+'quickjs-wasi/quickjs.wasm', pi+'@silvia-odwyer/photon-node/photon_rs_bg.wasm',
                'runtime/deps/file-tools/LICENSE-MIT', 'runtime/deps/file-tools/LICENSE-APACHE',
                'runtime/deps/chisel/LICENSE', 'runtime/deps/zcode/SOURCE.json', 'runtime/deps/zcode/LICENSE',
                'runtime/py-services/'+platform+'-cp313/certifi/cacert.pem',
                dsh+'@deepseek-ai/dsh/lib/bin.js', dsh+'@deepseek-ai/dsh-sandbox-windows-acl/package.json',
                pty+('conpty.node' if win else 'pty.node'),
                'runtime/deps/zcode/packages/zcode-cua-plugin/node_modules/koffi/build/koffi/'+
                platform.replace('-','_')+'/koffi.node'}
    if win:
        cli.extend([codex+'codex-resources/codex-command-runner.exe',
                    codex+'codex-resources/codex-windows-sandbox-setup.exe',
                    git+'usr/bin/sh.exe',git+'usr/bin/bash.exe'])
        required.update({pty+'conpty/conpty.dll', pty+'conpty/OpenConsole.exe'})
    else:
        required.add(git+'links.json')
    expected = {pi+name:digest for name,digest in json.loads((ROOT/'docs/pi-runtime-lock.json').read_bytes())['sha256'].items()
                if 'prebuilds/' not in name or '/'+platform+'/' in name}
    zcode = json.loads((ROOT/'docs/zcode-runtime-lock.json').read_bytes())
    expected.update({'runtime/deps/zcode/zcode.cjs':zcode['entry_sha256'],
                     'runtime/deps/zcode/provider/zcode-builtin.json':zcode['provider_sha256'],
                     'runtime/deps/desktop-assets-lock.json':sha(ROOT/'docs/desktop-assets-lock.json'),
                     'runtime/deps/new-api/new-api'+ext:receipt['newApi'] if locked else sha(CACHE/('new-api-'+platform))})
    for file in (ROOT/'packaging/licenses').iterdir():
        if file.is_file():
            expected['licenses/git/'+file.name]=sha(file)
    if win:
        expected[loop]=receipt['loop'] if locked else sha(CACHE/'loop-win32-x64.exe')
        from desktop_assets import VC_LOCK, VC_RUNTIME
        from desktop_bundle import VC_CLIENTS, DSH_OFFICE_DIR
        from windows_office import PATCHED
        expected.update({DSH_OFFICE_DIR + '/lib/' + name: check for name, check in PATCHED.items()})
        for file in (VC_LOCK, VC_LOCK.with_suffix('.txt')):
            expected['licenses/microsoft/' + file.name] = sha(file)
        for client, executable in VC_CLIENTS.items():
            required.add(client + '/' + executable)
            for dll, checksum in VC_RUNTIME['dlls'].items():
                expected[client + '/' + dll] = checksum
        for dll, checksum in VC_RUNTIME['dlls'].items():
            if sha(base/'bin'/dll) != checksum:
                raise ValueError('Stale Visual C++ runtime: ' + dll)
    if platform == 'darwin-arm64':
        from dsh_sharp import BASE, locked_files
        expected.update({BASE+name: digest for name,digest in locked_files().items()})
    if platform == 'linux-x64':
        required.add('runtime/deps/zcode/LINUX-NATIVE-SOURCE.json')
        cli.append(dsh+'@deepseek-ai/node-addon-system-linux-x64/bin/landlock-run')
        terminal = json.loads((ROOT/'docs/linux-terminal-lock.json').read_bytes())
        locked = json.loads((ROOT/terminal['source']).read_bytes())['packages']['node_modules/node-pty']
        if locked['version'] != terminal['version']:
            raise ValueError('Linux terminal and DSH locks disagree')
        expected.update(terminal['sha256'])
    if not locked:
        # Compare native entries directly with the signed-off, hash-locked upstream
        # files rather than just trusting a package version or filename.
        with tempfile.TemporaryDirectory(dir=OUT) as temp:
            checked=Path(temp)
            for key,spec in FILES.items():
                if key.startswith(platform+'/dsh/'):
                    extract(asset(key),checked/dsh/spec['name'],lambda p:p.relative_to('package'))
                elif key.startswith(platform+'/zcode/'):
                    for plugin in PLUGINS:
                        modules=checked/'runtime/deps/zcode/packages'/plugin/'node_modules'
                        extract(asset(key),modules/spec['name'],lambda p:p.relative_to('package'))
            extract(asset(platform+'/pydantic'),checked/'runtime/py-services'/(platform+'-cp313'))
            extract(asset(platform+'/codex'),checked/('backend/natsum-codex/node_modules/@openai/codex-'+platform),
                    lambda p:p.relative_to('package'))
            for key,path in [('fd','runtime/deps/file-tools/fd'+ext),('opencode','runtime/deps/opencode/opencode'+ext),
                             ('chisel','runtime/deps/chisel/chisel'+ext),('loop',loop)]:
                if win and key=='loop':
                    continue
                source=asset(platform+'/'+key)
                if key=='chisel' and not win:
                    with gzip.open(source) as stream:
                        expected[path]=hashlib.file_digest(stream,'sha256').hexdigest()
                else:
                    extract(source,checked,lambda p:path if p.name==key+ext else None)
            for file in checked.rglob('*'):
                if file.is_file() and not file.name.endswith(('.map','.pdb','.pyc')):
                    name=file.relative_to(checked).as_posix()
                    actual=sha(file)
                    if name in expected and actual!=expected[name]:
                        raise ValueError('Inconsistent source locks: '+name)
                    expected[name]=actual
    required.update(cli)
    seen=set()
    with tarfile.open(archive,'r|gz',bufsize=256*1024) as bundle:
        for member in bundle:
            name=member.name
            if (str(checked_name(name))!=name or name in seen or not member.isfile() or
                '@anthropic-ai/claude-agent-sdk' in name):
                raise ValueError('Unexpected or non-redistributable entry: '+name)
            if name in required and not member.size:
                raise ValueError('Missing kernel content: '+name)
            if name in cli and not win and not member.mode&0o111:
                raise ValueError('Missing executable bit: '+name)
            if name in expected:
                with bundle.extractfile(member) as src:
                    if hashlib.file_digest(src,'sha256').hexdigest()!=expected[name]:
                        raise ValueError('Stale or mismatched kernel file: '+name)
            seen.add(name)
    missing=(required|expected.keys())-seen
    if missing:
        raise ValueError('Missing kernel entries: '+', '.join(sorted(missing)[:10]))
    return {'platform':platform,'files':len(seen),'required':len(required),'file_hashes':len(expected),'basis':'release-archive' if locked else 'upstream-cache'}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--core', action='store_true')
    parser.add_argument('--locked-runtime', action='store_true',
                        help='Verify byte-identical previously audited runtime archives plus complete Python/Node trees')
    parser.add_argument('--kernel', choices=['darwin-arm64','darwin-x64','win32-x64','linux-x64'], action='append', default=[])
    args = parser.parse_args()
    if not args.core and not args.kernel:
        parser.error('Choose --core and/or --kernel PLATFORM')
    results = ([check_core()] if args.core else []) + [check_kernel(platform,locked=args.locked_runtime) for platform in args.kernel]
    print(json.dumps({'checked': results, 'model_requests': 0}))


if __name__ == '__main__':
    main()
