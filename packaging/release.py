"""Build the native Natsum desktop installers from already verified inputs.

Use the canonical Electron core on every OS. Build tools run on the publisher's
machine, never from an installer on the customer's computer.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile

from desktop_assets import ROOT, asset
from desktop_bundle import digest, extract

PKG = ROOT / 'packaging'
OUT = ROOT / '.release'
RELEASE = OUT / 'artifacts'
APP_VERSION = json.loads((ROOT/'backend/natsum-version.json').read_text())
VERSION = APP_VERSION['version']
BUILD = APP_VERSION['build']
PRODUCT = f'Natsum-{VERSION}-'
RUNTIME = ('bin', 'lib', 'python', 'LICENSE-Node', 'kernels.sha256', 'kernels.tgz')


def run(*args, **kwargs):
    subprocess.run([str(x) for x in args], check=True, **kwargs)


def icon():
    run('node', PKG/'render-logo.mjs')
    sizes = OUT/'Natsum.iconset'
    sizes.mkdir(exist_ok=True)
    for size in (16, 32, 128, 256, 512):
        for scale in (1, 2):
            suffix = '@2x' if scale == 2 else ''
            run('magick', '-background', 'none', OUT/'logo-master.png',
                '-resize', f'{size*scale}x{size*scale}', sizes/f'icon_{size}x{size}{suffix}.png')
    run('iconutil', '-c', 'icns', sizes, '-o', OUT/'Natsum.icns')
    run('magick', sizes/'icon_256x256.png', '-define', 'icon:auto-resize=256,64,48,32,16', OUT/'Natsum.ico')


def copy_resource(source, destination):
    if source.is_symlink():
        raise ValueError('External resource link: ' + source.name)
    if source.is_dir():
        shutil.copytree(source, destination, symlinks=True)
    else:
        shutil.copy2(source, destination)


def stage(target, dest, core):
    if target not in ('win32-x64', 'linux-x64'):
        raise ValueError('Use the Mac packager for app bundles')
    win = target.startswith('win32')
    portable = OUT / 'desktop' / target
    for directory, name, suffix in [(portable, 'kernels', 'tgz'), (core, 'core', 'zip')]:
        if digest(directory/(name+'.'+suffix)) != (directory/(name+'.sha256')).read_text().split()[0]:
            raise ValueError('Invalid archive: ' + name)
    extract(asset(target+'/electron'), dest,
            lambda p: None if str(p) == 'resources/default_app.asar' else p)
    resources = dest/'resources'
    app = resources/'app'
    app.mkdir(parents=True)
    executable = 'Natsum.exe' if win else 'natsum'
    (dest/('electron.exe' if win else 'electron')).rename(dest/executable)
    (dest/executable).chmod(0o755)
    (app/'package.json').write_text(json.dumps({
        'name':'natsum','productName':'Natsum','version':VERSION,
        'main':'main.mjs','private':True,'type':'module'})+'\n')
    shutil.copy2(ROOT/'backend/natsum-electron/packaged-entry.mjs', app/'main.mjs')
    for name in RUNTIME:
        copy_resource(portable/name, resources/name)
    for item in (core/'core.zip', core/'core.sha256', PKG/'desktop.py',
                 ROOT/'backend/natsum-service/host_platform.py'):
        copy_resource(item, resources/item.name)
    if win:
        copy_resource(PKG/'windows_locations.py', resources/'windows_locations.py')
        copy_resource(ROOT/'backend/natsum-electron/windows-storage.mjs', app/'windows-storage.mjs')
    for icon_name in ('icon.png', 'icon_windows.png' if win else 'icon_512x512.png'):
        shutil.copy2(OUT/'Natsum.iconset/icon_512x512.png', resources/icon_name)
    if not win:
        for filename in ('chrome-sandbox', 'chrome_crashpad_handler'):
            (dest / filename).chmod(0o755)
        shutil.copy2(OUT/'Natsum.iconset/icon_256x256.png', dest/'natsum.png')
        (dest/'natsum.desktop').write_text(
            '[Desktop Entry]\nVersion=1.0\nName=Natsum\nType=Application\n'
            'Comment=Natsum coding workspace\nComment[zh_CN]=Natsum 编程工作区\n'
            'Exec=/opt/natsum/natsum %U\nIcon=natsum\nTerminal=false\n'
            'StartupNotify=true\nStartupWMClass=natsum\nCategories=Development;IDE;\n')
    return dest


def owned_distribution(app):
    # Never claim a user's project or data folder when installing an update.
    files=sorted(p.relative_to(app).as_posix() for p in app.rglob('*'))
    (app/'resources/distribution.json').write_text(json.dumps({'version':VERSION,'files':files}))


def tar_tree(directory, out, *, prefix='.', installed=False):
    def normalize(entry):
        entry.uid = entry.gid = 0
        entry.uname = entry.gname = 'root'
        if entry.issym() and (entry.linkname.startswith('/') or
                               not (directory / Path(entry.name).relative_to(prefix)).resolve().is_relative_to(directory.resolve())):
            raise ValueError('External runtime link: ' + entry.name)
        if installed:
            # Staged runtimes may be private to the builder (0700/0600).
            # dpkg installs as root, but the desktop runs as a normal user.
            if entry.isdir():
                entry.mode = 0o755
            elif entry.isfile() or entry.islnk():
                entry.mode = 0o755 if entry.mode & 0o111 else 0o644
                if entry.isfile() and entry.name.removeprefix('./') == 'opt/natsum/chrome-sandbox':
                    entry.mode = 0o4755  # Chromium's root-owned helper in the .deb only.
        return entry
    # dpkg rejects POSIX pax type 'x' during installation, including extended
    # headers emitted for long module paths. GNU long names are supported.
    with tarfile.open(out, 'w:gz', compresslevel=5, format=tarfile.GNU_FORMAT, dereference=False) as archive:
        for p in sorted(directory.rglob('*')):
            archive.add(p, arcname=prefix+'/'+p.relative_to(directory).as_posix(),
                        recursive=False, filter=normalize)


def debian_ar(path, files):
    with path.open('wb') as out:
        out.write(b'!<arch>\n')
        for file in files:
            size = file.stat().st_size
            out.write(f"{file.name+'/':16s}{0:<12}{0:<6}{0:<6}{'100644':<8}{size:<10}".encode()+b'\x60\n')
            with file.open('rb') as src:
                shutil.copyfileobj(src, out, length=1024*1024)
            if size % 2:
                out.write(b'\n')


def linux(work, core, outputs):
    data, control = work/'data', work/'control'
    control.mkdir()
    app = stage('linux-x64', data/'opt/natsum', core)
    # Portable users extract a normal folder. No setuid, root shell, or
    # automatic system changes. Chromium uses the kernel user-namespace sandbox.
    if 'portable' in outputs:
        portable = work / (PRODUCT+'linux-amd64.tar.gz')
        marker = app/'resources/portable-linux'
        marker.write_text(VERSION+'\n')
        launch = app/'natsum.desktop'
        desktop = launch.read_bytes()
        launch.unlink()
        owned_distribution(app)
        tar_tree(app, portable, prefix='Natsum')
        (app/'resources/distribution.json').unlink()
        launch.write_bytes(desktop)
        marker.unlink()
        portable.replace(RELEASE/portable.name)
    if 'deb' not in outputs:
        return
    for d in ('usr/bin', 'usr/share/applications', 'usr/share/icons/hicolor/256x256/apps'):
        (data/d).mkdir(parents=True)
    (data/'usr/bin/natsum').symlink_to('../../opt/natsum/natsum')
    shutil.copy2(app/'natsum.desktop', data/'usr/share/applications/natsum.desktop')
    shutil.copy2(app/'natsum.png', data/'usr/share/icons/hicolor/256x256/apps/natsum.png')
    kb = sum(p.stat().st_size for p in app.rglob('*') if p.is_file()) // 1024 + 256
    (control/'control').write_text(
        f'Package: natsum\nVersion: {VERSION}\nArchitecture: amd64\n'
        'Maintainer: Natsummerance <Natsummerance@users.noreply.github.com>\n'
        f'Installed-Size: {kb}\n'
        'Depends: libc6 (>= 2.35), libstdc++6 (>= 11), libgtk-3-0 | libgtk-3-0t64, '
        'libnss3, libcurl4 | libcurl4t64, libasound2 | libasound2t64, libx11-6, libxcomposite1, libxdamage1, '
        'libxfixes3, libxkbcommon0, libxrandr2, libgbm1, libdrm2, libatk-bridge2.0-0 | '
        'libatk-bridge2.0-0t64, libatspi2.0-0 | libatspi2.0-0t64, libdbus-1-3, '
        'libcups2 | libcups2t64, ca-certificates, xdg-utils\n'
        'Section: devel\nPriority: optional\nDescription: Natsum desktop coding workspace\n')
    (work/'debian-binary').write_bytes(b'2.0\n')
    tar_tree(control, work/'control.tar.gz')
    tar_tree(data, work/'data.tar.gz', installed=True)
    package = work / (PRODUCT+'linux-amd64.deb')
    debian_ar(package, [work/'debian-binary',work/'control.tar.gz',work/'data.tar.gz'])
    package.replace(RELEASE/package.name)


def windows(work, core, wine):
    app = stage('win32-x64', work/'Natsum', core)
    (app/'.natsum-install').write_text('io.github.natsummerance.natsum\n'+VERSION+'\n')
    iconfile = OUT / 'Natsum.ico'
    nsis = work / 'nsis'
    run('7z', 'x', '-bd', '-y', '-o'+str(nsis), asset('nsis'), stdout=subprocess.DEVNULL)
    run('7z', 'x', '-bd', '-y', '-o'+str(work), asset('winCodeSign'),
        'rcedit-x64.exe', stdout=subprocess.DEVNULL)
    editor = work/'rcedit-x64.exe'
    shutil.copy2(iconfile, app/'Natsum.ico')
    shutil.copy2(iconfile, app/'resources/tray_icon.ico')
    # Only the release machine needs a PE resource editor. No PowerShell,
    # compiler, registry setup scripts or external interpreters on the target.
    run(*([wine] if os.name != 'nt' else []), editor, 'Natsum.exe',
        '--set-icon', 'Natsum.ico', '--set-version-string', 'ProductName', 'Natsum',
        '--set-version-string', 'FileDescription', 'Natsum',
        '--set-version-string', 'InternalName', 'Natsum',
        '--set-version-string', 'OriginalFilename', 'Natsum.exe',
        '--set-version-string', 'CompanyName', 'Natsummerance',
        '--set-file-version', VERSION+'.'+BUILD, '--set-product-version', VERSION,
        cwd=app)
    owned_distribution(app)
    size = sum(p.stat().st_size for p in app.rglob('*') if p.is_file()) // 1024
    compiler = nsis / {'darwin':'mac/makensis', 'linux':'linux/makensis', 'win32':'Bin/makensis.exe'}[sys.platform]
    package = work / (PRODUCT+'Windows-x64-Setup.exe')
    run(compiler, '-V2', '-INPUTCHARSET', 'UTF8', '-DVERSION='+VERSION, '-DBUILD='+BUILD,
        '-DOUTPUT='+str(package), '-DICON='+str(iconfile), '-DPAYLOAD='+str(app),
        '-DSIZEKB='+str(size), PKG/'windows.nsi', env={**os.environ, 'NSISDIR':str(nsis)})
    package.replace(RELEASE/package.name)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('targets', nargs='+', choices=('icons','mac','mac-intel','windows','linux','portable','deb','other'))
    cli.add_argument('--wine', type=Path, help='Isolated Wine wrapper for the PE editor on non-Windows builders')
    cli.add_argument('--core', type=Path, default=OUT)
    cli.add_argument('--web-dist', type=Path)
    args = cli.parse_args()
    targets = set(args.targets)
    RELEASE.mkdir(exist_ok=True, parents=True)
    if 'icons' in targets:
        icon()
        targets.remove('icons')
    if not targets:
        return
    core = args.core.resolve(strict=True)
    import core as pack
    verify = ['--electron', '--verify', '--core-dir', str(core)]
    if args.web_dist:
        verify.extend(['--web-dist', str(args.web_dist)])
    pack.main(verify)
    if 'other' in targets:
        targets.update(('windows','linux'))
    if 'linux' in targets:
        targets.update(('deb', 'portable'))
    if 'windows' in targets:
        if not args.wine and os.name != 'nt':
            raise ValueError('Choose an isolated build-time Wine launcher (--wine)')
        with tempfile.TemporaryDirectory(dir=OUT) as tmp:
            windows(Path(tmp), core, args.wine.resolve() if args.wine else None)
    if targets & {'deb','portable'}:
        with tempfile.TemporaryDirectory(dir=OUT) as tmp:
            linux(Path(tmp), core, targets)
    for name, arch in [('mac', 'arm64'), ('mac-intel', 'x64')]:
        if name in targets:
            if core != OUT:
                raise ValueError('Stage the canonical Mac core first')
            run('node', PKG/'electron-mac.mjs', '--arch', arch, '--dmg')


if __name__ == '__main__':
    main()
