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
    if not (kernel_install.MANIFEST.parent/kernel_install.BINARY).is_file():
        kernel_install.prepare("claude")
    failures = []
    for name in ('test_native_sandbox_019.py','test_permissions_019.py'):
        print('Checking', name, 'using the packaged runtime', flush=True)
        result = subprocess.run([sys.executable,'-B','-u','-X','utf8',test_dir/name,'-v'],
                                stdin=subprocess.DEVNULL, cwd=code, timeout=1550)
        if result.returncode:
            failures.append(name)
    if failures:
        raise RuntimeError('Native tests failed: ' + ', '.join(failures))


if __name__=='__main__':
    verify(Path(sys.argv[1]),Path(sys.argv[2]))
