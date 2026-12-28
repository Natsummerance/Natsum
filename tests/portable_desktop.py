"""Exercise a packaged backend using *only* its own runtime on a clean profile."""
import argparse
import http.client
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit

WINDOWS = os.name == 'nt'
SUFFIX = '.exe' if WINDOWS else ''


def run_checked(command, env, timeout=30, cwd=None, *, test_report=False):
    process = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True,
                             timeout=timeout, env=env, cwd=cwd)
    if process.returncode:
        # Only the disposable Host probe emits the node:test failure to stdout.
        # Normal launcher stdout can contain workspace metadata.
        if test_report:
            print(process.stdout.decode('utf-8', 'replace')[-3200:], flush=True)
        raise RuntimeError(f'{Path(command[0]).name}: {process.returncode} ' +
                           process.stderr.decode('utf-8', 'replace')[-1400:])
    return process.stdout.decode('utf-8', 'replace')


def call(origin, path, params, capability=None):
    client = http.client.HTTPConnection('127.0.0.1', urlsplit(origin).port, timeout=60)
    headers = {'Origin': origin, 'X-Natsum-Intent': '1', 'Content-Type': 'application/json'}
    if capability:
        headers['X-Natsum-Local-Capability'] = capability
    try:
        client.request('POST', '/natsum-files/v1/' + path, json.dumps(params), headers)
        response = client.getresponse()
        body = json.load(response)
        if response.status != 200:
            raise RuntimeError((path, response.status, body.get('error', {}).get('code')))
        return body['value']
    finally:
        client.close()


def check(resources, root):
    home = root / 'desktop-user'
    project = home / '工程 空间'
    project.mkdir(parents=True, exist_ok=False)
    (project / '说明.txt').write_bytes('本机测试\n'.encode('utf-8'))
    (project / '换行.txt').write_bytes('保留换行\r\n'.encode('utf-8'))
    env = {k: v for k, v in os.environ.items() if k.upper() in {
        'SYSTEMROOT', 'COMSPEC', 'WINDIR', 'SYSTEMDRIVE', 'USERDOMAIN',
        'USERNAME', 'PROCESSOR_ARCHITECTURE', 'PATHEXT', 'NUMBER_OF_PROCESSORS',
        'PROGRAMFILES', 'PROGRAMDATA', 'TMP', 'TEMP', 'TMPDIR'}}
    env.update(HOME=str(home), USERPROFILE=str(home), LOCALAPPDATA=str(home/'Local'),
               APPDATA=str(home/'Roaming'), XDG_DATA_HOME=str(home/'Data'), LANG='en_US.UTF-8',
               PYTHONDONTWRITEBYTECODE='1', PYTHONUTF8='1', PYTHONIOENCODING='utf-8')
    env['PATH'] = (str(Path(os.environ['SYSTEMROOT']) / 'System32') if WINDOWS else '/usr/bin:/bin')
    data = home / ('Local' if WINDOWS else 'Library/Application Support' if sys.platform == 'darwin' else 'Data') / 'Natsum'
    data.mkdir(parents=True, mode=0o700)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    (data/'desktop.json').write_text(json.dumps({'port': port, 'workspace': str(project)}))
    python = resources / ('python/python.exe' if WINDOWS else 'python/bin/python3.13')
    node = resources / 'bin' / ('node' + SUFFIX)
    print('Private runtime', run_checked([node, '-p', 'process.version+" "+process.platform+"-"+process.arch'], env).strip())
    assert python.resolve() == Path(sys.executable).resolve()
    launcher = [python, '-I', '-B', '-X', 'utf8', resources/'desktop.py', '--json']
    launch = None
    token = None
    start = time.monotonic()
    try:
        launch = json.loads(run_checked(launcher, env, timeout=600, cwd=resources))
        assert launch['owner'] and launch['url'] == f'http://127.0.0.1:{port}'
        origin = launch['url']
        print('Started private service in', round(time.monotonic()-start, 2), 's', flush=True)
        record = json.loads((data/'process.json').read_bytes())
        code = data / 'versions' / record['version']
        assert code.is_dir() and record['pid'] == launch['pid']
        info = call(origin, 'workspace/info', {})
        assert Path(info['root']).samefile(project) and info['historyEnabled']
        kernels = {r['id']: r['ready'] for r in info['executors']}
        print('Installed kernels', kernels, flush=True)
        assert all(kernels[name] for name in ('pi', 'zcode', 'codex', 'loop', 'opencode', 'dsh'))
        assert next(r for r in info['executors'] if r['id'] == 'claude')['installable']
        names = call(origin, 'files/readdir', {'path': '.'})
        assert any(item['name'] == '说明.txt' for item in names)
        result = call(origin, 'files/read-text', {'path': '说明.txt'})
        assert result['content'] == '本机测试\n', repr(result['content'])
        assert call(origin, 'files/read-text', {'path':'换行.txt'})['content'] == '保留换行\r\n'
        runtime = call(origin, 'natsum/gloom', {'service':'runtime','method':'describe','args':[]})
        assert runtime
        receipt = json.loads((data/'features/source-owner.json').read_bytes())
        assert receipt['ownerPid'] == launch['pid']
        token = receipt['capability']
        owner = call(origin, 'natsum/sourceApiControl', {'method':'status'}, token)
        assert owner['ownerPid'] == launch['pid']
        second = json.loads(run_checked(launcher, env, timeout=30, cwd=resources))
        assert not second['owner'] and second['pid'] == launch['pid']
        print('Workspace, UTF-8, Gloom, owner and relaunch passed', flush=True)
        git = code / 'runtime/deps/git' / ('cmd/git.exe' if WINDOWS else 'bin/git')
        env['PATH'] = os.pathsep.join([str(node.parent), str(git.parent),
                                      str(code/'runtime/deps/git/usr/bin'), env['PATH']])
        run_checked([git,'init','-q'], env, cwd=project)
        print('Private Git', run_checked([git, '--version'], env).strip())
        probe = Path(__file__).resolve().parent / 'natsum-host-native.cjs'
        print(run_checked([node, probe, code, git, root], env, timeout=120, cwd=code, test_report=True).strip(), flush=True)
        print('Original modules', run_checked([node, '-e',
            "require('node-pty'); require('sharp'); console.log('node-pty + sharp')"],
            env, cwd=code/'backend/natsum-dsh').strip())
        bins = [*code.glob('backend/natsum-codex/node_modules/@openai/codex-*/vendor/*/bin/codex'+SUFFIX),
                *code.glob('runtime/deps/loop/loop-*/loop'+SUFFIX),
                code/'runtime/deps/opencode'/('opencode'+SUFFIX),
                code/'runtime/deps/file-tools'/('fd'+SUFFIX)]
        assert len(bins) == 4
        for binary in bins:
            value = run_checked([binary,'--version'], env, timeout=50, cwd=project)
            print(binary.name, value.strip()[:90], flush=True)
        print('PASS packaged desktop backend', flush=True)
    except BaseException:
        if (data/'desktop.log').is_file():
            print((data/'desktop.log').read_bytes()[-1800:].decode('utf8','replace'), file=sys.stderr)
        raise
    finally:
        if launch and launch.get('owner'):
            if token:
                call(launch['url'], 'natsum/sourceApiControl', {'method':'releaseDesktop',
                     'params': {'ownerPid':launch['pid']}}, token)
            elif WINDOWS:
                subprocess.run([str(Path(os.environ['SYSTEMROOT'])/'System32/taskkill.exe'),
                    '/pid', str(launch['pid']), '/T', '/F'], capture_output=True)
            else:
                os.kill(launch['pid'], 15)
            for _ in range(100):
                try:
                    with socket.create_connection(('127.0.0.1',port),timeout=.2):
                        time.sleep(.1)
                except OSError:
                    break
            time.sleep(1)


if __name__ == '__main__':
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument('resources', type=Path)
    args.add_argument('--work', type=Path, help='Private test directory, created by the caller')
    values = args.parse_args()
    if values.work:
        check(values.resources.resolve(strict=True), values.work.resolve(strict=True))
    else:
        with tempfile.TemporaryDirectory(prefix='natsum-test-') as tmp:
            check(values.resources.resolve(strict=True), Path(tmp))
