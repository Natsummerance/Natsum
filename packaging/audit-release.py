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
    'backend/natsum-service/runs.py', 'backend/natsum-core/src/runs-jsonl.mjs',
    'backend/natsum-service/remote.py', 'backend/natsum-service/native_actors.py',
    'backend/natsum-service/auxiliary.py', 'backend/natsum-service/pi_config.py',
    'backend/natsum-service/cc_switch.py', 'backend/natsum-service/native_browser.py',
    'backend/natsum-service/native_app_input.py', 'backend/natsum-service/native_sampling.py',
    'backend/natsum-service/native_attachments.py', 'backend/natsum-service/native_subagent_rows.py',
    'backend/natsum-service/native_projection.py', 'backend/natsum-service/native_interactions.py',
    'backend/natsum-service/native_usage.py', 'backend/natsum-service/native_control.py',
    'backend/natsum-service/zcode_home.py',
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


def check_kernel(platform):
    archive = OUT / 'cache' / ('kernels-' + platform + '.tgz')
    if sha(archive) != archive.with_suffix('.sha256').read_text().strip():
        raise ValueError('Kernel SHA-256 mismatch: ' + platform)
    triple = 'aarch64-apple-darwin' if platform == 'darwin-arm64' else 'x86_64-unknown-linux-musl'
    pi = 'backend/natsum-pi/node_modules/'
    required = [pi + '@earendil-works/pi-coding-agent/dist/bundle/cli.js',
                pi + 'quickjs-wasi/quickjs.wasm', pi + '@silvia-odwyer/photon-node/photon_rs_bg.wasm',
                'runtime/deps/file-tools/fd', 'runtime/deps/file-tools/LICENSE-MIT',
                'runtime/deps/file-tools/LICENSE-APACHE', 'runtime/deps/zcode/zcode.cjs',
                'runtime/deps/chisel/chisel', 'runtime/deps/chisel/LICENSE',
                'runtime/deps/new-api/new-api',
                'runtime/deps/zcode/provider/zcode-builtin.json', 'runtime/deps/zcode/SOURCE.json',
                'runtime/deps/zcode/LICENSE',
                f'backend/natsum-codex/node_modules/@openai/codex-{platform}/vendor/{triple}/codex-path/rg',
                'backend/natsum-dsh/node_modules/@deepseek-ai/dsh/lib/bin.js']
    native = ('darwin/prebuilds/darwin-arm64/darwin-platform.node' if platform == 'darwin-arm64'
              else 'linux/prebuilds/linux-x64/linux-platform-x11.node')
    required.append(pi + '@earendil-works/pi-tui/native/' + native)
    if platform=='linux-x64':
        required.append('runtime/deps/zcode/LINUX-NATIVE-SOURCE.json')
        for plugin in ('node-repl-host','browser-use-plugin','zcode-cua-plugin'):
            required.extend('runtime/deps/zcode/packages/'+plugin+'/node_modules/'+name for name in (
                '@img/sharp-linux-x64/lib/sharp-linux-x64.node',
                '@img/sharp-libvips-linux-x64/lib/libvips-cpp.so.8.17.3'))
    expected={pi+name:digest for name,digest in json.loads((ROOT/'docs/pi-runtime-lock.json').read_text())['sha256'].items()}
    zcode=json.loads((ROOT/'docs/zcode-runtime-lock.json').read_text())
    expected.update({'runtime/deps/zcode/zcode.cjs':zcode['entry_sha256'],
                     'runtime/deps/zcode/provider/zcode-builtin.json':zcode['provider_sha256'],
                     'runtime/deps/chisel/chisel':sha(ROOT/'runtime/deps/chisel'/platform/'chisel'),
                     'runtime/deps/file-tools/fd':sha(ROOT/'runtime/deps/file-tools'/platform/'fd')})
    if platform=='darwin-arm64':
        from dsh_sharp import BASE, locked_files
        images = {BASE+name: digest for name, digest in locked_files().items()}
        required.extend(images)
        expected.update(images)
    if platform=='linux-x64':
        pty=json.loads((ROOT/'docs/linux-terminal-lock.json').read_text())
        locked=json.loads((ROOT/pty['source']).read_text())['packages']['node_modules/node-pty']
        if locked['version']!=pty['version']:
            raise ValueError('Linux node-pty lock does not match the DSH dependency')
        required.extend(pty['sha256'])
        expected.update(pty['sha256'])
        for name in required:
            if name.startswith('runtime/deps/zcode/packages/'):
                expected[name]=sha(ROOT/'runtime/deps/zcode-linux'/name.removeprefix('runtime/deps/zcode/'))
    with tarfile.open(archive) as bundle:
        members = {entry.name: entry for entry in bundle}
        for name in required:
            entry = members.get(name)
            if entry is None or not entry.isfile() or not entry.size:
                raise ValueError('Missing kernel entry: ' + name)
        for name in ('runtime/deps/new-api/new-api','runtime/deps/chisel/chisel','runtime/deps/file-tools/fd'):
            if not members[name].mode & 0o111:raise ValueError('Kernel executable mode missing: '+name)
        for name, entry in members.items():
            if (Path(name).is_absolute() or '..' in Path(name).parts
                    or not (entry.isfile() or entry.isdir())):
                raise ValueError('Unsafe kernel entry: ' + name)
            if '@anthropic-ai/claude-agent-sdk' in name:
                raise ValueError('Proprietary optional Claude runtime in kernel package')
        for name,digest in sorted(expected.items(),key=lambda item:members[item[0]].offset_data):
            with bundle.extractfile(members[name]) as stream:actual=hashlib.file_digest(stream,'sha256').hexdigest()
            if actual!=digest:raise ValueError('Stale or mismatched kernel entry: '+name)
    return {'platform': platform, 'files': len(members), 'required': len(required),'file_hashes':len(expected)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--core', action='store_true')
    parser.add_argument('--kernel', choices=['darwin-arm64', 'linux-x64'], action='append', default=[])
    args = parser.parse_args()
    if not args.core and not args.kernel:
        parser.error('Choose --core and/or --kernel PLATFORM')
    results = ([check_core()] if args.core else []) + [check_kernel(platform) for platform in args.kernel]
    print(json.dumps({'checked': results, 'model_requests': 0}))


if __name__ == '__main__':
    main()
