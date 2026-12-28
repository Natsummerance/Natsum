"""Manual native release checks on ephemeral public GitHub-hosted runners only.

This driver never supplies a system interpreter, package manager or CLI to
Natsum. The test scripts used by the product run under the packaged runtime.
"""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
import urllib.request as http


if (os.getenv('GITHUB_ACTIONS') != 'true' or os.getenv('RUNNER_ENVIRONMENT') != 'github-hosted'
        or os.getenv('GITHUB_EVENT_NAME') != 'workflow_dispatch' or os.getenv('GITHUB_REF') != 'refs/heads/main'):
    raise SystemExit('Use manual verification on a GitHub-hosted runner')

TARGET = os.environ['NATSUM_VERIFY_TARGET']
VERSION = os.environ['NATSUM_VERIFY_VERSION']
ID = os.environ['NATSUM_VERIFY_ID']
SHA = os.environ['NATSUM_VERIFY_SHA256']
REPO = os.environ['GITHUB_REPOSITORY']
if not (re.fullmatch(r'\d+\.\d+\.\d+',VERSION) and re.fullmatch(r'[1-9][0-9]+',ID)
        and re.fullmatch('[0-9a-f]{64}',SHA) and re.fullmatch(r'[\w.-]+/[\w.-]+',REPO)):
    raise SystemExit('Invalid asset request')
SUFFIX = dict(windows='Windows-x64-Setup.exe', linux='linux-amd64.deb',
              portable='linux-amd64.tar.gz', intel='macOS-x64.dmg', silicon='macOS-arm64.dmg')
ROOT = Path(os.environ['RUNNER_TEMP']).resolve(strict=True)
ASSET = ROOT / ('Natsum-'+VERSION+'-'+SUFFIX[TARGET])
TESTS = Path(__file__).resolve().parent
IS_WIN = TARGET == 'windows'
IS_MAC = TARGET in ('intel','silicon')
if IS_WIN:
    LOCAL = Path(os.environ['LOCALAPPDATA'])
    APP = LOCAL/'Programs/Natsum'
    STATE = LOCAL/'Natsum/retain-this-session.txt'
    UNINSTALL = r'Software\Microsoft\Windows\CurrentVersion\Uninstall\Natsum'
elif IS_MAC:
    APP = ROOT / 'Natsum Test.app/Contents'
else:
    APP = Path('/opt/natsum') if TARGET=='linux' else ROOT/'Natsum'
RESOURCES = APP / ('Resources' if IS_MAC else 'resources')
PYTHON = RESOURCES / ('python/python.exe' if IS_WIN else 'python/bin/python3.13')
NODE = RESOURCES / ('bin/node.exe' if IS_WIN else 'bin/node')


class NoRedirect(http.HTTPRedirectHandler):
    def redirect_request(self,*_):
        return None


def download():
    url = 'https://api.github.com/repos/'+REPO+'/releases/assets/'+ID
    headers = {'User-Agent':'Natsum-native-verify','Authorization':'Bearer '+os.environ.pop('GH_TOKEN')}
    client = http.build_opener(NoRedirect)
    try:
        with client.open(http.Request(url, headers=headers), timeout=30) as response:
            asset = json.load(response)
    except HTTPError as error:
        print('Asset metadata status',error.code,'remaining',error.headers.get('X-RateLimit-Remaining'),
              'request id',error.headers.get('X-GitHub-Request-Id'),flush=True)
        raise
    if (asset['id']!=int(ID) or asset['state']!='uploaded' or asset['name']!=ASSET.name
            or asset['digest']!='sha256:'+SHA or not (0<asset['size']<2**31)):
        raise RuntimeError('Release metadata mismatch')
    fetch_asset(client,headers,asset,ASSET)
    if tuple(map(int,VERSION.split('.'))) < (0,2,20):return
    # Download the two *separate* pinned optional assets to this temporary
    # runner only. Never pass the GitHub token to the installed application.
    endpoint='https://api.github.com/repos/'+REPO+'/releases?per_page=20'
    with client.open(http.Request(endpoint,headers=headers),timeout=30) as response:
        releases=json.load(response)
    release=next(r for r in releases if r['tag_name']=='v'+VERSION and
                 any(str(a['id'])==ID for a in r['assets']))
    system={'windows':'win32-x64','intel':'darwin-x64','silicon':'darwin-arm64'}.get(TARGET,'linux-x64')
    for part in (system,'e5-fp32'):
        name='Natsum-Retrieval-1-'+part+'.zip'
        row=next(a for a in release['assets'] if a['name']==name)
        if row['state']!='uploaded' or not 0<row['size']<600*1024**2:
            raise ValueError('Invalid retrieval asset')
        fetch_asset(client,headers,row,ROOT/name)


def fetch_asset(client, headers, asset, dest):
    if type(asset['id'])!=int or not re.fullmatch(r'sha256:[a-f0-9]{64}',asset['digest']):
        raise ValueError('Invalid release identity')
    url='https://api.github.com/repos/'+REPO+'/releases/assets/'+str(asset['id'])
    headers={**headers,'Accept':'application/octet-stream'}
    try:
        response = client.open(http.Request(url,headers=headers),timeout=240)
    except HTTPError as err:
        if err.code != 302:
            raise
        redirect = err.headers['Location']
        target = urlsplit(redirect)
        if (target.scheme!='https' or target.hostname not in {'release-assets.githubusercontent.com',
                'objects.githubusercontent.com'} or target.username or target.password):
            raise RuntimeError('Unexpected release origin')
        # A new unauthenticated request. Never forward a repository token.
        response = client.open(http.Request(redirect),timeout=300)
    h = hashlib.sha256()
    with closing(response), dest.open('xb') as f:
        while block := response.read(1024*1024):
            if f.tell()+len(block)>asset['size']:
                raise RuntimeError('Oversized asset')
            f.write(block)
            h.update(block)
    if 'sha256:'+h.hexdigest()!=asset['digest'] or dest.stat().st_size!=asset['size']:
        raise RuntimeError('Truncated or incorrect asset')
    print(dest.name, asset['size'], h.hexdigest(), flush=True)


def run(*cmd, timeout=900):
    subprocess.run([str(s) for s in cmd], check=True, timeout=timeout, stdin=subprocess.DEVNULL)


def verify_start_link(app):
    # Ask the Windows shell for the Unicode path that Start will launch.
    # WScript.Shell's automation wrapper can return an ANSI or 8.3 path.
    output = subprocess.check_output(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command',
        "$ErrorActionPreference='Stop';[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
        "$dir=[Environment]::GetFolderPath('Programs');"
        "$item=(New-Object -ComObject Shell.Application).NameSpace($dir).ParseName('Natsum.lnk');"
        "if (!$item -or !$item.IsLink) {throw 'Start menu shortcut missing'};"
        "$dst=$item.GetLink;"
        "ConvertTo-Json -Compress -InputObject @([string]$dst.Path,[string]$dst.Arguments,[string]$dst.WorkingDirectory)"])
    target, args, cwd = json.loads(output.decode('utf-8-sig'))
    print('Shell link:', ascii(target), 'cwd:', ascii(cwd), flush=True)
    assert target and Path(target).is_file() and Path(target).samefile(app/'Natsum.exe'), (target, app)
    assert not args and (not cwd or Path(cwd).samefile(app)), (args, cwd)


def verify_receipt(app):
    """Check exactly the same tree the updater will be asked to replace."""
    res=app/'resources'
    run(res/'python/python.exe','-I','-B','-X','utf8','-c',
        """import json,sys
from pathlib import Path
app=Path(sys.argv[1])
sys.path.insert(0,str(app/'resources'))
import windows_locations as loc
try:
    loc.check_install(app,app)
except Exception:
    receipt=app/'resources/distribution.json'
    if receipt.is_file():
        known=set(json.loads(receipt.read_bytes())['files'])|{'resources/distribution.json','Uninstall.exe'}
        extra=sorted(p.relative_to(app).as_posix() for p in app.rglob('*')
                     if p.relative_to(app).as_posix() not in known)
        print('Unexpected packaged paths:',len(extra),ascii(extra[:15]),flush=True)
    raise
print('Install inventory verified for upgrade',flush=True)
""",app,timeout=120)


def verify_windows():
    import winreg
    if not (APP/'.natsum-install').is_file() or (APP/'Windows.ps1').exists():
        raise RuntimeError('Legacy launcher survived')
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, UNINSTALL, 0, winreg.KEY_READ|winreg.KEY_WOW64_64KEY) as key:
        assert winreg.QueryValueEx(key,'DisplayVersion')[0]==VERSION
        assert Path(winreg.QueryValueEx(key,'InstallLocation')[0]).samefile(APP)
    assert STATE.read_text()=='preserve'
    verify_start_link(APP)
    verify_receipt(APP)


def install():
    print(platform.system(),platform.release(),platform.machine(),flush=True)
    if IS_WIN:
        import winreg
        # Reproduce only the previous release's product markers in this VM.
        APP.mkdir(parents=True,exist_ok=False)
        STATE.parent.mkdir(exist_ok=False)
        STATE.write_text('preserve')
        for old in ('Windows.ps1','uninstall.ps1'):
            (APP/old).touch()
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER,UNINSTALL,0,winreg.KEY_WRITE|winreg.KEY_WOW64_64KEY) as key:
            winreg.SetValueEx(key,'DisplayName',0,winreg.REG_SZ,'Natsum')
        run(ASSET,'/S')
        verify_windows()
    elif IS_MAC:
        assert platform.machine() == ('x86_64' if TARGET=='intel' else 'arm64')
        mount = ROOT / 'Natsum-DMG'
        mount.mkdir()
        run('hdiutil','attach','-quiet','-readonly','-nobrowse','-mountpoint',mount,ASSET)
        try:
            run('ditto',mount/'Natsum.app',APP.parent)
        finally:
            run('hdiutil','detach',mount)
        run('codesign','--verify','--strict','--deep',APP.parent)
    elif TARGET=='linux':
        run('sudo','-n','dpkg','-i',ASSET)
        assert Path('/usr/bin/natsum').samefile(APP/'natsum')
        helper = (APP/'chrome-sandbox').stat()
        assert helper.st_uid==0 and helper.st_mode & 0o4000
        assert Path('/usr/share/applications/natsum.desktop').is_file()
    else:
        run('tar','-xzf',ASSET,'-C',ROOT)
        assert (RESOURCES/'portable-linux').read_text().strip()==VERSION
        assert not (APP/'chrome-sandbox').stat().st_mode & 0o4000
    for executable in (PYTHON,NODE):
        assert executable.is_file()
    assert json.loads((RESOURCES/'app/package.json').read_bytes())['version']==VERSION
    print('Installed',TARGET,VERSION)


def host():
    if not IS_WIN:
        raise ValueError('Choose Windows for the installed Host probe')
    verify_windows()
    identity = ''.join((RESOURCES/(name+'.sha256')).read_text().split()[0] for name in ('core','kernels'))
    version = hashlib.sha256(identity.encode()).hexdigest()
    code = STATE.parent/'versions'/version[:16]
    assert json.loads((code/'.natsum-runtime.json').read_bytes()) == {'version':version}
    assert code.is_dir() and not code.is_symlink()
    print('Test installed Windows modules only. No release verdict.',flush=True)
    run(PYTHON,'-I','-B','-u','-X','utf8',TESTS/'portable_desktop.py',RESOURCES,'--prepared-host',code,timeout=400)


def adapters():
    print('Source adapters only. No packaged application verdict.', flush=True)
    run(PYTHON,'-I','-B','-u','-X','utf8',TESTS/'portable_matrix.py','--from-source',RESOURCES,timeout=2200)


def service():
    check_plugin=['--retrieval-assets',ROOT] if tuple(map(int,VERSION.split('.')))>=(0,2,20) else []
    run(PYTHON,'-I','-B','-u','-X','utf8',TESTS/'portable_desktop.py',RESOURCES,*check_plugin,timeout=1200)
    if TARGET=='portable':
        # Exercise the updater loaded from the installed zip with the actual
        # verified tarball. Keep the app used for the next UI step untouched.
        run(PYTHON,'-I','-B','-X','utf8','-c',
            """import sys,tempfile
from pathlib import Path
res,asset=map(Path,sys.argv[1:3])
version=sys.argv[3]
sys.path[:0]=[str(res/'core.zip/backend/natsum-service'),sys.argv[4]]
from install_cached import portable_identity,upgrade_portable
from test_install_cached import example
assert portable_identity(res.parent)==version
with tempfile.TemporaryDirectory(dir=res.parent.parent) as work:
    data=Path(work)/'data'
    data.mkdir()
    (data/'local').write_bytes(b'keep')
    app=Path(work)/'Portable Natsum'
    example(app,'0.0.1')
    assert upgrade_portable(app,data,asset,version)
    assert portable_identity(app)==version and (data/'local').read_bytes()==b'keep'
    assert not upgrade_portable(app,data,asset,version)
print('Verified native portable upgrade',version)
""",RESOURCES,ASSET,VERSION,TESTS,timeout=300)


def ui():
    prefix = (['xvfb-run','-a'] if TARGET in ('linux','portable') else [])
    run(*prefix,NODE,TESTS/'portable_ui.cjs',RESOURCES,'--kernel-suite',timeout=2650)


def relocate_windows():
    """Move an installed copy, re-prepare in place and install the same verified update."""
    import winreg

    def location(app, action, choices=None):
        resources=app/'resources'
        result=subprocess.run([resources/'python/python.exe','-I','-B','-X','utf8',
                               resources/'windows_locations.py',action],check=True,
                              input=json.dumps(choices or {}).encode(),stdout=subprocess.PIPE,timeout=850)
        output=json.loads(result.stdout)
        if 'error' in output:
            raise RuntimeError(action+': '+output['error'])
        assert output['available']
        return output

    previous=location(APP,'get')['current']
    assert Path(previous['application'])==APP and Path(previous['runtime'])==STATE.parent
    run(PYTHON,'-I','-B','-X','utf8','-c',
        'import sys;sys.path.insert(0,sys.argv[1]);import windows_locations as w;w.attach_plugins(w.layout())',RESOURCES)
    for key in ['plugins','data']:
        folder=Path(previous[key])
        (folder/'proof.txt').write_text('keep '+key)
    sample=Path(previous['data'])/'kernel-homes/zcode/plugins/owned-skill'
    sample.write_bytes(b'skill')
    choices={k: str(ROOT/folder) for k,folder in (('application','安装 目录'),('plugins','扩展'),('data','会话'))}
    for directory in choices.values():
        Path(directory).mkdir()
    expected=location(APP,'preview',choices)['next']
    assert location(APP,'queue',choices)['next']==expected
    assert location(APP,'get')['current']==previous
    result=location(APP,'apply')
    assert result['moved'] and result['current']==expected
    dest=Path(expected['application'])
    assert dest==ROOT/'安装 目录/Natsum/App'
    assert Path(expected['data'])==ROOT/'会话/.natsum'
    assert Path(expected['plugins'])==ROOT/'扩展/Natsum Plugins'
    verify_receipt(dest)
    res=dest/'resources'
    run(res/'python/python.exe','-I','-B','-X','utf8',res/'desktop.py','--prepare')
    assert location(dest,'finish')['current']==expected
    assert not APP.exists()
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, UNINSTALL, 0, winreg.KEY_READ|winreg.KEY_WOW64_64KEY) as key:
        assert Path(winreg.QueryValueEx(key,'InstallLocation')[0])==dest
    run(ASSET,'/S')
    assert location(dest,'get')['current']==expected
    verify_start_link(dest)

    def retained():
        assert (Path(expected['runtime'])/STATE.name).read_text()=='preserve'
        for key in ['plugins','data']:
            assert (Path(expected[key])/'proof.txt').read_text()=='keep '+key
        assert (Path(expected['data'])/'kernel-homes/zcode/plugins/owned-skill').read_bytes()==b'skill'
        assert (Path(expected['plugins'])/'zcode/owned-skill').read_bytes()==b'skill'

    retained()
    print('Relocated application, runtime, private state and plugin store survived upgrade',flush=True)
    return dest,retained


def uninstall():
    if IS_WIN and (APP/'.natsum-install').is_file():
        verify_receipt(APP)
        with subprocess.Popen([sys.executable,'-I','-c','import time;time.sleep(4)']) as previous:
            run(ASSET,'/S','/NATSUM_UPDATE_PID='+str(previous.pid))
            assert previous.poll()==0
        verify_windows()
        app,retained=relocate_windows()
        run(app/'Uninstall.exe','/S')
        for _ in range(180):
            if not app.exists():
                break
            time.sleep(.5)
        assert not app.exists()
        retained()
        print('Upgrade and uninstall retained local profile')


if __name__=='__main__':
    action = sys.argv[1]
    if action!='download' and ('GH_TOKEN' in os.environ or 'GITHUB_TOKEN' in os.environ):
        raise SystemExit('Refuse to give repository credentials to the product')
    {'download':download,'install':install,'host':host,'adapters':adapters,'service':service,'ui':ui,'uninstall':uninstall}[action]()
