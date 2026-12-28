"""Exercise the seven real kernel executables inside the GUI smoke test's disposable home."""
import os
from pathlib import Path
import shutil
import subprocess
import sys


def verify(code, resources):
    code = code.resolve(strict=True)
    if not code.is_relative_to(Path.home().resolve(strict=True)) or not Path.home().name.startswith('natsum-ui-'):
        raise ValueError('Refuse to run in a user profile')
    test_dir = code / 'tests'
    test_dir.mkdir()
    for source in Path(__file__).resolve().parent.glob('*.py'):
        shutil.copyfile(source, test_dir/source.name)
    deps = code/'runtime/deps'
    win = sys.platform == 'win32'
    git = deps/'git'
    prefix = [resources/'bin', Path(sys.executable).parent, deps/'file-tools']
    prefix += [git/'cmd',git/'usr/bin'] if win else [git/'bin']
    prefix += list(code.glob('backend/natsum-codex/node_modules/@openai/codex-*/vendor/*/codex-path'))
    os.environ.update(PATH=os.pathsep.join([*(str(p) for p in prefix), os.environ['PATH']]),
                      NATSUM_NODE=str(resources/'bin'/('node.exe' if win else 'node')),
                      NATSUM_GIT=str(git/('cmd/git.exe' if win else 'bin/git')),
                      NATSUM_REQUIRE_SANDBOX='1', PYTHONUTF8='1', PYTHONNOUSERSITE='1',
                      PYTHONDONTWRITEBYTECODE='1', PYTHONIOENCODING='utf-8')
    if win:
        os.environ['CLAUDE_CODE_GIT_BASH_PATH'] = str(git/'usr/bin/bash.exe')
    sys.path.insert(0,str(code/'backend/natsum-service'))
    import kernel_install
    os.environ.update(NATSUM_NPM_CLI=str(resources/'lib/node_modules/npm/bin/npm-cli.js'),
                      NATSUM_KERNEL_HOME=str(code.parent.parent/'kernels'))
    if (os.getenv('NATSUM_TEST_KERNELS','claude')=='claude' and
            not (kernel_install.MANIFEST.parent/kernel_install.BINARY).is_file()):
        kernel_install.prepare("claude")
    failures = []
    suites = ['test_native_sandbox_019.py', 'test_github_skills.py', 'test_permissions_019.py',
              'test_permission_replay_019.py']
    if win:
        # Both the installed application and the source overlay use verify().
        # A missing CLI would otherwise skip the real lock check in unittest.
        from host_platform import LOOP_TRIPLE
        loop = deps / 'loop' / f'loop-{LOOP_TRIPLE}' / 'loop.exe'
        if not loop.is_file():
            raise FileNotFoundError(loop)
        suites.insert(0, 'test_loop_runtime_disconnect.py')
        shell_test = test_dir / 'zcode-windows-shell.mjs'
        shutil.copyfile(Path(__file__).with_name(shell_test.name), shell_test)
        print('Checking Pi and ZCode command transport on native Windows', flush=True)
        if subprocess.run([os.environ['NATSUM_NODE'], '--test', shell_test],
                          cwd=code, stdin=subprocess.DEVNULL, timeout=90).returncode:
            failures.append(shell_test.name)
    for name in suites:
        print('Checking', name, 'using the packaged runtime', flush=True)
        result = subprocess.run([sys.executable,'-B','-u','-X','utf8',test_dir/name,'-v'],
                                stdin=subprocess.DEVNULL, cwd=code, timeout=1550)
        if result.returncode:
            failures.append(name)
    print('Checking isolated dynamic workflows using the packaged runtime',flush=True)
    result = subprocess.run([os.environ['NATSUM_NODE'], Path(__file__).resolve().parent/'natsum-workflow-portable.mjs',code],
                            stdin=subprocess.DEVNULL,cwd=code,timeout=110)
    if result.returncode:
        failures.append('natsum-workflow-portable.mjs')
    if failures:
        raise RuntimeError('Native tests failed: ' + ', '.join(failures))


def from_source(resources):
    """Run adapter changes in a disposable copy. Never patch an installed application."""
    import tempfile
    if (os.getenv('GITHUB_ACTIONS')!='true' or os.getenv('RUNNER_ENVIRONMENT')!='github-hosted'
            or os.getenv('GITHUB_EVENT_NAME')!='workflow_dispatch' or os.getenv('GITHUB_REF')!='refs/heads/main'
            or 'GH_TOKEN' in os.environ or 'GITHUB_TOKEN' in os.environ):
        raise RuntimeError('Source dependency test requires a disposable hosted runner')
    with tempfile.TemporaryDirectory(prefix='natsum-ui-',ignore_cleanup_errors=True) as tmp:
        home=Path(tmp).resolve()
        keep={'SYSTEMROOT','WINDIR','COMSPEC','PATHEXT','SYSTEMDRIVE','PROGRAMFILES','PROGRAMDATA',
              'USERNAME','USERDOMAIN','PROCESSOR_ARCHITECTURE','NUMBER_OF_PROCESSORS','TMP','TEMP','TMPDIR'}
        env={k:v for k,v in os.environ.items() if k.upper() in keep}
        selected=os.getenv('NATSUM_ADAPTER_KERNEL','all')
        if selected not in ('all','dsh','pi','loop','opencode','zcode','codex','claude'):
            raise ValueError('Unexpected kernel')
        os.environ.clear()
        if selected!='all':
            os.environ['NATSUM_TEST_KERNELS']=selected
            print('Source-only permission checks for',selected,flush=True)
        os.environ.update(env,HOME=str(home),USERPROFILE=str(home),CFFIXED_USER_HOME=str(home),
                          APPDATA=str(home/'Roaming'),LOCALAPPDATA=str(home/'Local'),XDG_DATA_HOME=str(home/'data'),
                          PATH=str(Path(env['SYSTEMROOT'])/'System32') if os.name=='nt' else '/usr/bin:/bin')
        sys.path.insert(0,str(resources))
        import desktop
        if not desktop.DATA.resolve().is_relative_to(home):
            raise RuntimeError('Expected a temporary desktop')
        code=desktop.install_code()
        if not code.resolve().is_relative_to(home):
            raise RuntimeError('Refuse to touch other directories')
        root=Path(__file__).resolve().parents[1]/'backend'
        assert (root/'natsum-service/native_sandbox.py').is_file()
        for part in ('','natsum-service','natsum-claude','natsum-codex','natsum-dsh',
                     'natsum-loop','natsum-opencode','natsum-pi','natsum-zcode','natsum-workflow'):
            for src in (root/part).iterdir():
                if src.is_symlink() or not src.is_file() or src.suffix not in ('.py','.mjs','.cjs','.ts','.yml','.json'):
                    continue
                target=code/'backend'/part/src.name
                if target.is_symlink() or not target.resolve().is_relative_to(code):
                    raise RuntimeError('Refuse to replace linked files')
                shutil.copyfile(src,target)
        # install_code imports modules from its temporary extraction tree
        # before the atomic rename. Start the test with fresh module roots.
        subprocess.run([sys.executable,'-I','-B','-u','-X','utf8',Path(__file__).resolve(),code,resources],
                       cwd=code,stdin=subprocess.DEVNULL,check=True,timeout=2050)


if __name__=='__main__':
    if sys.argv[1]=='--from-source':
        from_source(Path(sys.argv[2]))
    else:
        verify(Path(sys.argv[1]),Path(sys.argv[2]))
