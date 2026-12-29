"""Exercise a packaged backend using *only* its own runtime on a clean profile."""
import argparse
import hashlib
import http.client
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import zipfile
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
                           process.stderr.decode('utf-8', 'replace')[-4600:])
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


def verify_document_kit(code, node, env, project):
    """Run DSH's real native converter with one synthetic, offline document."""
    module = code/'backend/natsum-dsh'
    if WINDOWS:
        notice = code/'licenses/microsoft/windows-vc-runtime.json'
        lock = json.loads(notice.read_bytes())
        vendor = module/'node_modules/@deepseek-ai'
        places = [node.parent, vendor/'libreoffice-kit-win32-x64/bin',
                  vendor/'libreoffice-kit/frame-forwarding/prebuilds/win32-x64']
        assert len(lock['dlls']) == 6
        for directory in places:
            for name, digest in lock['dlls'].items():
                assert Path(name).name == name and name.endswith('.dll')
                assert hashlib.sha256((directory/name).read_bytes()).hexdigest() == digest, name
        # CI runners often also have a system CRT. Explicitly check the
        # signature and hash of the private copies supplied to the app.
        system = Path(os.environ['SYSTEMROOT'])/'System32'
        check = """
$ErrorActionPreference = 'Stop'
$files = @(Get-ChildItem -LiteralPath $env:NATSUM_VERIFY_BIN -Filter '*140*.dll')
if ($files.Count -ne 6) { throw 'VC runtime count' }
foreach ($file in $files) {
  $s = Get-AuthenticodeSignature -LiteralPath $file.FullName
  if ($s.Status -ne 'Valid' -or $s.SignerCertificate.Subject -notmatch 'O=Microsoft Corporation,') {
    throw ('VC signature: ' + $file.Name + ' ' + $s.Status)
  }
}
"""
        # Windows PowerShell can fall back to a relative ModuleAnalysisCache
        # under a clean test profile. Keep its writes outside the installed app
        # and let the upgrade check reject every unowned installation file.
        cache = Path(env['LOCALAPPDATA']) / 'Microsoft/Windows/PowerShell'
        cache.mkdir(parents=True, exist_ok=True)
        check_env = dict(env, NATSUM_VERIFY_BIN=str(node.parent.resolve()),
                         PSModuleAnalysisCachePath=str(cache / 'ModuleAnalysisCache'))
        run_checked([system/'WindowsPowerShell/v1.0/powershell.exe', '-NoLogo', '-NoProfile',
                     '-NonInteractive', '-Command', check], check_env, timeout=120, cwd=project.parent)
        print('Six app-local Microsoft runtime signatures and all private hashes verified', flush=True)
    document = project/'验收 文件.docx'
    output = document.with_suffix('.pdf')
    with zipfile.ZipFile(document, 'x') as package:
        package.writestr('[Content_Types].xml', (
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.'
            'wordprocessingml.document.main+xml"/></Types>'))
        package.writestr('_rels/.rels', (
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
            'officeDocument" Target="word/document.xml"/></Relationships>'))
        package.writestr('word/document.xml', (
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:body><w:p><w:r><w:t>Natsum document verification</w:t></w:r></w:p></w:body></w:document>'))
    program = """
import { createConverter } from '@deepseek-ai/libreoffice-kit';
import { createRequire } from 'node:module';
if(process.platform==='win32'){
  createRequire(import.meta.url)('./node_modules/@deepseek-ai/libreoffice-kit/frame-forwarding/prebuilds/win32-x64/frame-forwarding.node');
}
const converter=await createConverter({timeoutMs:90000});
try{
  const result=await converter.render({inputPath:process.argv[1], outputPath:process.argv[2]});
  if(result.backend!=='native'||result.pageCount!==1)throw Error('Unexpected document backend or page count');
} finally {await converter.dispose()}
"""
    run_checked([node, '--input-type=module', '-e', program, document, output], env, timeout=140, cwd=module)
    data = output.read_bytes()
    assert data.startswith(b'%PDF-') and b'%%EOF' in data[-128:]
    print('DSH converted one DOCX page to PDF in a private workspace', len(data), flush=True)


def small_pdf():
    stream = b'BT /F1 16 Tf 32 185 Td (Beacon Tulip 31415) Tj ET\n'
    entries = [b'<< /Type /Catalog /Pages 2 0 R >>',
               b'<< /Type /Pages /Count 1 /Kids [3 0 R] >>',
               b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 300] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
               b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
               b'<< /Length %d >>\nstream\n' % len(stream) + stream + b'endstream']
    data = b'%PDF-1.4\n'
    offsets = []
    for num, entry in enumerate(entries, 1):
        offsets.append(b'%010d 00000 n \n' % len(data))
        data += b'%d 0 obj\n' % num + entry + b'\nendobj\n'
    return data + b'xref\n0 6\n0000000000 65535 f \n' + b''.join(offsets) + (
        b'trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n' % len(data))


def verify_shelf(origin):
    import base64
    def shelf(op, **kwargs):
        return call(origin, 'natsum/knowledge', dict(op=op, **kwargs))
    book = shelf('create', name='本机验收')['id']
    source = shelf('note', book=book, name='航海', text='第一章 星盘\n船长从灯塔带回了三枚黄铜螺钉。')
    shelf('note', book=book, name='插曲', text='雪后，猫睡在壁炉旁。')
    first = shelf('search', book=book, query='黄铜螺钉')['items'][0]
    assert '三枚' in first['body']
    assert '三枚' in str(shelf('read', source=source['id'], seq=0))
    raw = small_pdf()
    upload=shelf('beginUpload',book=book,name='手册.pdf',size=len(raw))['upload']
    shelf('appendUpload',upload=upload,offset=0,data=base64.b64encode(raw).decode())
    job=shelf('endUpload',upload=upload)['job']
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        receipt=shelf('job',job=job)
        if receipt['state'] not in ('waiting','running'):break
        time.sleep(.25)
    assert receipt['state']=='completed',receipt
    assert '31415' in shelf('search',book=book,query='Beacon Tulip')['items'][0]['body']
    assert not shelf('browser')['enabled']
    note=shelf('note',book=book,name='守塔日志',
               text='第一章 记录\n风起时，值班员在门上挂起一盏旧灯。小舟停靠后，灯便熄了。\n第二章 归航\n钟声停息，山路很静。')
    selected=[note['id']]
    evidence=shelf('search',book=book,sources=selected,start=1,end=1,mode='style',query='',
                   draft='黄昏时，值班员在门上挂起一盏旧灯。小舟已在岸边。')
    assert 'craft' in evidence['methods'] and evidence['craft']['sampledSections']==1
    overlap=evidence['craft']['overlap']['matches'][0]
    assert '值班员' in overlap['excerpt'] and '第二章' not in str(evidence)
    position=shelf('read',book=book,ref=overlap['ref'],before=0,after=0)
    assert position['items'][0]['chapter']==1
    unknown=shelf('search',book=book,mode='explore',query='比较不同发动机的喷气推力')
    assert not unknown['synthesis']['evidence']
    other=shelf('note',book=book,name='靠岸',text='风起时，船工会挂起一盏旧灯。旅客循着灯光找到栈桥。')
    study=shelf('search',book=book,mode='explore',query='风起时挂起一盏旧灯',sources=[note['id'],other['id']])
    assert 'synthesis' in study['methods']
    assert {p['source'] for p in study['synthesis']['evidence']}=={note['id'],other['id']}
    raw=('{"chapter":1,"text":"青铜门上刻着海堤的名字。"}\n'
         '{"chapter":2,"text":"渔网内有三枚贝壳。"}\n').encode()
    upload=shelf('beginUpload',book=book,name='清册.jsonl',size=len(raw))['upload']
    shelf('appendUpload',upload=upload,offset=0,data=base64.b64encode(raw).decode())
    job=shelf('endUpload',upload=upload)['job']
    deadline=time.monotonic()+45
    while time.monotonic()<deadline:
        receipt=shelf('job',job=job)
        if receipt['state'] not in ('waiting','running'):break
        time.sleep(.2)
    assert receipt['state']=='completed',receipt
    hit=shelf('search',book=book,mode='quote',query='渔网内有三枚贝壳')
    assert 'shards' in hit['methods'] and hit['items'][0]['chapter']==2
    assert '渔网内' in shelf('read',book=book,cid=hit['items'][0]['cid'],before=0,after=0)['items'][0]['body']
    print('Local knowledge passed including PDF, JSONL, chapter scope, draft comparison and evidence',flush=True)


def check(resources, root, prepared_host=None, retrieval_assets=None):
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
    if prepared_host is not None:
        assert WINDOWS and os.environ.get('RUNNER_ENVIRONMENT')=='github-hosted'
        git = prepared_host/'runtime/deps/git/cmd/git.exe'
        env['PATH'] = os.pathsep.join([str(node.parent), str(git.parent),
                                      str(prepared_host/'runtime/deps/git/usr/bin'),env['PATH']])
        probe = Path(__file__).resolve().with_name('natsum-host-native.cjs')
        try:
            print(run_checked([node,probe,prepared_host,git,root],env,timeout=120,
                              cwd=prepared_host,test_report=True).strip(),flush=True)
        finally:
            verify_document_kit(prepared_host,node,env,project)
        return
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
        version = record['version']
        code = data / 'versions' / (version[:16] if WINDOWS else version)
        if WINDOWS:
            digests = ''.join((resources/(name+'.sha256')).read_text().split()[0] for name in ('core','kernels'))
            assert version == hashlib.sha256(digests.encode()).hexdigest()
            assert json.loads((code/'.natsum-runtime.json').read_bytes()) == {'version':version}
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
        receipt = json.loads((home/'.natsum/features/source-owner.json').read_bytes())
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
        if WINDOWS:
            verify_document_kit(code, node, env, project)
        bins = [*code.glob('backend/natsum-codex/node_modules/@openai/codex-*/vendor/*/bin/codex'+SUFFIX),
                *code.glob('runtime/deps/loop/loop-*/loop'+SUFFIX),
                code/'runtime/deps/opencode'/('opencode'+SUFFIX),
                code/'runtime/deps/file-tools'/('fd'+SUFFIX)]
        assert len(bins) == 4, [p.name for p in bins]
        if WINDOWS:
            vendor = bins[0].parents[1]
            bins.append(vendor/'codex-path/rg.exe')
            for helper in [*bins, vendor/'codex-resources/codex-windows-sandbox-setup.exe',
                           vendor/'codex-resources/codex-command-runner.exe']:
                assert helper.is_file() and len(str(helper).encode('utf-16-le')) < 520, helper.name
        for binary in bins:
            print('Check private command', binary.name, flush=True)
            value = run_checked([binary,'--version'], env, timeout=50, cwd=project)
            print(binary.name, value.strip()[:90], flush=True)
        failures = []
        def probe(name, fn):
            try:
                value = fn()
                if value:
                    print(value.strip(), flush=True)
            except Exception as exc:
                print(f'FAIL {name}: {exc}', file=sys.stderr, flush=True)
                failures.append(exc)
        probe('knowledge', lambda: verify_shelf(origin))
        probe('Pocket', lambda: run_checked([python, '-I', '-B', '-X', 'utf8',
            Path(__file__).with_name('packaged_pocket.py'), code, node], env, timeout=60, cwd=code))
        if WINDOWS and os.getenv('RUNNER_ENVIRONMENT') == 'github-hosted':
            probe('Windows UI Automation', lambda: run_checked([python, '-I', '-B', '-X', 'utf8',
                Path(__file__).with_name('live_computer_control.py'), code],
                dict(env, GITHUB_ACTIONS=os.environ['GITHUB_ACTIONS']), timeout=90, cwd=code))
        if retrieval_assets is not None:
            probe('optional E5 plugin', lambda: run_checked([python, '-I', '-B', '-X', 'utf8',
                Path(__file__).with_name('packaged_retrieval.py'), code, node, retrieval_assets],
                env, timeout=210, cwd=code))
        if failures:
            raise ExceptionGroup('Packaged service failures', failures)
        print('PASS packaged desktop backend', flush=True)
    except BaseException:
        if (data/'desktop.log').is_file():
            print((data/'desktop.log').read_bytes()[-1800:].decode('utf8','replace'), file=sys.stderr)
        raise
    finally:
        if launch and launch.get('owner'):
            if token:
                print('Releasing disposable desktop owner',flush=True)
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
    args.add_argument('--prepared-host', type=Path, help=argparse.SUPPRESS)
    args.add_argument('--retrieval-assets', type=Path, help='Optional pinned E5 and platform packages')
    values = args.parse_args()
    assets = values.retrieval_assets.resolve(strict=True) if values.retrieval_assets else None
    if values.work:
        check(values.resources.resolve(strict=True), values.work.resolve(strict=True),values.prepared_host,assets)
    else:
        with tempfile.TemporaryDirectory(prefix='natsum-test-') as tmp:
            check(values.resources.resolve(strict=True), Path(tmp).resolve(strict=True),values.prepared_host,assets)
