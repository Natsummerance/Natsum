"""Per-user Windows desktop storage. Only the packaged launcher calls this.

The tiny pointer stays in LocalAppData. The four independently owned trees
are siblings by default. An update replaces only the application tree.
"""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
import time

# The packaged storage process runs with -I; the existing bootstrap is not
# imported here. Resolve only the helper packaged beside this script.
if __name__=='__main__':
    sys.path.insert(0,str(Path(__file__).resolve().parent))

from host_platform import WINDOWS, alive, lock_exclusive, profile_link

APP_KEY = r'Software\Microsoft\Windows\CurrentVersion\Uninstall\Natsum'
PRODUCT = 'io.github.natsummerance.natsum'
KEYS = ('application', 'runtime', 'data', 'plugins')
LOCAL = Path(os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData/Local')
CONTROL = LOCAL / 'Natsum.Desktop'
CURRENT = CONTROL / 'locations.json'
PENDING = CONTROL / 'pending.json'
CLEANUP = CONTROL / 'previous.json'
APP = Path(__file__).resolve().parent.parent
MOUNTS = {'kernel-homes/zcode/plugins': 'zcode', 'github-skill-sources': 'github-skill-sources'}


def linked(path):
    return path.is_symlink() or WINDOWS and bool(
        path.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def safe(path, *, local=True):
    path = Path(path)
    if not path.is_absolute() or '..' in path.parts or path.parent == path:
        raise ValueError('请选择本地文件夹')
    if WINDOWS:
        if (not re.fullmatch('[a-zA-Z]:', path.drive) or any(
                re.search(r'[\0-\x1f<>:"|?*]|[ .]$', p) or os.path.isreserved(p)
                for p in path.parts[1:])):
            raise ValueError('目录名称无效')
        if local:
            import ctypes
            drive = ctypes.windll.kernel32.GetDriveTypeW(str(path.anchor))
            if drive not in (2, 3):
                raise ValueError('请连接本地磁盘')
    for p in (*reversed(path.parents), path):
        if os.path.lexists(p) and (linked(p) or not p.is_dir()):
            raise ValueError('请选择实际目录')
    return path


def private(path):
    safe(path)
    for folder in (*reversed(path.parents), path):
        if not folder.exists():
            folder.mkdir(mode=0o700)
    return safe(path)


def read(path, default=None):
    if not os.path.lexists(path):
        return default
    if linked(path) or not path.is_file() or path.stat().st_size > 65536:
        raise ValueError('目录配置无效')
    return json.loads(path.read_bytes())


def save(path, doc):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        name = Path(stream.name)
        stream.write(json.dumps(doc).encode())
        stream.flush()
        os.fsync(stream.fileno())
    try:
        os.replace(name, path)
    finally:
        name.unlink(missing_ok=True)


def text_paths(paths):
    return {key: str(paths[key]) for key in KEYS}


def checked(paths):
    if set(paths) != set(KEYS):
        raise ValueError('目录配置不完整')
    result = {}
    for key in KEYS:
        path = safe(paths[key])
        for parent in (*result.values(), CONTROL):
            if path.is_relative_to(parent) or parent.is_relative_to(path):
                raise ValueError('请选择相互独立的目录')
        result[key] = path
    return result


def base_for(app):
    return app.parent if app.name.lower() == 'app' and app.parent.name.lower() == 'natsum' else app.with_name(app.name + ' Data')


def initial(app):
    app = safe(app)
    base = base_for(app)
    old = LOCAL / 'Natsum'
    home = Path.home() / '.natsum'
    legacy = app == LOCAL / 'Programs/Natsum' and old.is_dir()
    # Do not split an existing SQLite family across volumes. Existing users
    # can use the checked cross-volume move from settings after the upgrade.
    runtime = old if legacy or (old/'natsum.sqlite').is_file() else base/'Runtime'
    personal = home if (home.is_dir() and (home.drive==runtime.drive or not (runtime/'natsum.sqlite').exists())) or legacy and home.drive == runtime.drive else (
        runtime.parent/'Natsum Home'/'.natsum' if runtime == old else base/'.natsum')
    return checked(dict(application=app, runtime=runtime, data=personal, plugins=base/'Plugins'))


@contextmanager
def lease():
    private(CONTROL)
    with (CONTROL/'launcher.lock').open('a+b') as stream:
        lock_exclusive(stream)
        yield


def layout(app=None, install=False):
    app = APP if app is None else app
    current = read(CURRENT)
    if not install:
        # Script mode (including an isolated portable launch) must not attach
        # to another installed copy or create global settings by itself.
        if not current or Path(current['application']) != app:
            return None
        return checked(current)
    with lease():
        current = read(CURRENT)
        if current:
            current['application'] = str(app)
            paths = checked(current)
        else:
            paths = initial(app)
            for name in ('runtime','data','plugins'):
                folder = paths[name]
                if (folder not in (LOCAL/'Natsum',Path.home()/'.natsum') and
                        folder.is_dir() and any(folder.iterdir())):
                    raise ValueError('数据目录已被占用')
        for name in ('runtime','data','plugins'):
            private(paths[name])
        save(CURRENT, text_paths(paths))
        return paths


def plan(paths, choices):
    if not isinstance(choices, dict) or not set(choices) <= {'application','plugins','data'}:
        raise ValueError('请选择目录')
    result = dict(paths)
    for key, selected in choices.items():
        if not isinstance(selected,str) or not selected:
            raise ValueError('目录无效')
        directory = Path(selected)
        if directory != Path(directory.anchor):
            directory = safe(directory)
        if not directory.is_dir() or not directory.is_absolute():
            raise ValueError('目录不存在')
        if key == 'application':
            base = directory if directory.name.lower() == 'natsum' else directory/'Natsum'
            result.update(application=base/'App', runtime=base/'Runtime')
            for child, name in [('data','.natsum'),('plugins','Plugins')]:
                if child not in choices and paths[child] == base_for(paths['application'])/name:
                    result[child] = base/name
        elif key == 'data':
            result[key] = directory if directory.name.lower() == '.natsum' else directory/'.natsum'
        else:
            result[key] = directory if directory.name.lower() in ('plugins','natsum plugins') else directory/'Natsum Plugins'
    checked(result)
    for key, dest in result.items():
        if paths[key] == dest:
            continue
        if any(dest.is_relative_to(p) or p.is_relative_to(dest) for p in paths.values()):
            raise ValueError('新旧目录不能嵌套')
        if os.path.lexists(dest):
            if (key not in choices or dest!=Path(choices[key]) or not dest.is_dir()
                    or linked(dest) or any(dest.iterdir())):
                raise ValueError('目标目录已存在，请另选位置')
        if WINDOWS and len(str(dest)) > (94 if key in ('runtime','application') else 150):
            raise ValueError('请选择更短的目录')
        nearest = next(p for p in dest.parents if p.exists())
        with tempfile.TemporaryDirectory(dir=nearest):
            pass
    return result


def junction(target, entry):
    if WINDOWS:
        import _winapi
        _winapi.CreateJunction(str(target), str(entry))
    else:  # filesystem tests on the build host
        entry.symlink_to(target, target_is_directory=True)


def unlink_mount(entry):
    entry.rmdir() if WINDOWS else entry.unlink()


def mount_target(entry):
    if WINDOWS and not entry.is_junction():
        raise ValueError('插件链接类型无效')
    return Path(os.readlink(entry).removeprefix('\\\\?\\'))


def files_in(folder, *, skip=()):
    for base, dirs, names in os.walk(folder, followlinks=False, onerror=fail):
        parent = Path(base)
        if parent == folder and skip:
            dirs[:] = [d for d in dirs if d not in skip]
            names = [n for n in names if n not in skip]
        for name in sorted(dirs + names):
            path = parent / name
            if linked(path):
                if name in dirs:
                    dirs.remove(name)
                yield path, 'link'
            elif path.is_dir():
                yield path, 'dir'
            elif path.is_file():
                yield path, 'file'
            else:
                raise ValueError('目录包含特殊文件')


def fail(error):
    raise error


def digest(file):
    with file.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def copy_file(source, target):
    fingerprint = digest(source)
    with source.open('rb') as file, target.open('xb') as out:
        shutil.copyfileobj(file, out, 1024*1024)
        out.flush()
        os.fsync(out.fileno())
    if digest(target) != fingerprint:
        raise ValueError('文件校验失败')
    shutil.copystat(source, target)
    return fingerprint


def attach_plugins(paths):
    """Keep ZCode's original folder names even on a second volume."""
    data = private(paths['data'])
    home = private(paths['plugins'])
    for rel, target in MOUNTS.items():
        path = data / rel
        folder = home / target
        private(path.parent)
        if os.path.lexists(path) and linked(path):
            if mount_target(path) != folder:
                raise ValueError('插件目录指向未知位置')
            safe(folder)
            if not folder.is_dir():
                raise ValueError('请连接插件磁盘')
            continue
        if path.exists() and not path.is_dir():
            raise ValueError('插件目录不可用')
        if path.exists() and any(path.iterdir()):
            if folder.exists() and any(folder.iterdir()):
                raise ValueError('新旧插件目录都有文件')
            # Upgrades normally keep the same volume. For data on a different
            # drive, copy with verification before detaching the old tree.
            safe(path)
            if folder.exists():
                safe(folder).rmdir()
            if path.stat().st_dev == home.stat().st_dev:
                path.rename(folder)
            else:
                receipt = copy_tree(path, folder, 'plugins', paths, paths)
                if inventory(path, 'plugins', paths) != receipt:
                    raise ValueError('原插件目录发生变化')
                remove_tree(path)
        else:
            if path.exists():
                path.rmdir()
            private(folder)
        junction(folder, path)


def validate_link(key, rel, path, paths):
    if key != 'data':
        raise ValueError('发现未知目录链接')
    if rel.as_posix() in MOUNTS:
        dest = paths['plugins']/MOUNTS[rel.as_posix()]
    elif profile_link(rel):
        dest = paths['data']/'kernel-homes/zcode/plugins'
    else:
        raise ValueError('未知会话链接')
    if mount_target(path) != dest:
        raise ValueError('会话链接已改变')
    return dest


def entries(folder, key):
    skip = ('versions','launcher.lock','process.json') if key=='runtime' else ()
    for path, kind in files_in(folder,skip=skip):
        relative = path.relative_to(folder)
        yield path, relative, kind


def inventory(folder, key, paths):
    rows = {}
    for path, rel, kind in entries(folder, key):
        if kind == 'link':
            value = str(validate_link(key, rel, path, paths))
        elif kind == 'file':
            value = digest(path)
        else:
            value = None
        rows[rel.as_posix()] = [kind, value]
    return rows


def copy_tree(source, target, key, old, new, created=None):
    private(target.parent)
    target.mkdir(mode=0o700)
    if created is not None:
        created.append(target)
    rows = {}
    hardlinks = {}
    mounts = []
    for path, rel, kind in entries(source, key):
        dest = target/rel
        if kind == 'dir':
            dest.mkdir(mode=0o700)
            value = None
        elif kind == 'link':
            value = str(validate_link(key, rel, path, old))
            mounts.append(rel)
        else:
            info = path.stat()
            identity = (info.st_dev, info.st_ino)
            if info.st_nlink > 1 and identity in hardlinks:
                previous, value = hardlinks[identity]
                os.link(previous, dest)
            else:
                value = copy_file(path, dest)
                if info.st_nlink > 1:
                    hardlinks[identity] = (dest, value)
        rows[rel.as_posix()] = [kind, value]
    for rel in sorted(mounts, key=lambda r: len(r.parts)):
        dest = (new['plugins']/MOUNTS[rel.as_posix()] if rel.as_posix() in MOUNTS
                else new['data']/'kernel-homes/zcode/plugins')
        junction(dest, target/rel)
    return rows


def switch_plugins(old, new):
    for rel, target in MOUNTS.items():
        path = old['data']/rel
        if mount_target(path) == new['plugins']/target:
            continue
        if mount_target(path) != old['plugins']/target:
            raise ValueError('插件链接已改变')
        unlink_mount(path)
        try:
            junction(new['plugins']/target, path)
        except BaseException:
            junction(old['plugins']/target, path)
            raise


def registry(before, after):
    if not WINDOWS or before == after:
        return
    import winreg
    access = winreg.KEY_WRITE | winreg.KEY_READ | winreg.KEY_WOW64_64KEY
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, APP_KEY, 0, access) as key:
        if Path(winreg.QueryValueEx(key,'InstallLocation')[0]) not in (before,after):
            raise ValueError('应用登记位置已改变')
        for name, value in {
            'DisplayIcon': str(after/'Natsum.exe')+',0',
            'UninstallString': '"'+str(after/'Uninstall.exe')+'"',
            'QuietUninstallString': '"'+str(after/'Uninstall.exe')+'" /S',
            'InstallLocation': str(after),
        }.items():
            winreg.SetValueEx(key,name,0,winreg.REG_SZ,value)
        winreg.FlushKey(key)


def guard_product(app):
    safe(app)
    marker = app / '.natsum-install'
    if (not marker.is_file() or linked(marker) or marker.stat().st_size > 128 or
            not marker.read_bytes().startswith((PRODUCT+'\n').encode()) or
            not (app/'Natsum.exe').is_file() or not (app/'Uninstall.exe').is_file()):
        raise ValueError('未找到原安装程序')


def check_install(app, reference):
    """An installer may replace product files, never a user's adjacent data."""
    app=safe(app)
    if not app.is_dir() or not any(app.iterdir()):
        return
    if (app/'Windows.ps1').is_file() and not (app/'.natsum-install').exists():
        # The old per-user WSL launcher was a PowerShell wrapper. It never
        # owned workspaces in this directory.
        expected={'Windows.ps1','uninstall.ps1','Natsum.ico','Natsum.exe','Natsum.lnk',
                  'Natsum.cmd','install-windows.ps1','Natsum.png','Uninstall.exe'}
    else:
        guard_product(app)
        receipt=app/'resources/distribution.json'
        if not receipt.exists():
            # The initial standalone release predates file receipts. Allow
            # only files still shipped by the incoming verified distribution.
            if app==reference:
                raise ValueError('安装清单不存在')
            receipt=reference/'resources/distribution.json'
        safe(receipt.parent)
        if linked(receipt) or not receipt.is_file() or receipt.stat().st_size>8*1024*1024:
            raise ValueError('安装清单无效')
        items=json.loads(receipt.read_bytes())['files']
        if not isinstance(items,list) or 'Natsum.exe' not in items:
            raise ValueError('安装清单不完整')
        expected=set(items)|{'resources/distribution.json','Uninstall.exe'}
    for path, kind in files_in(app):
        if kind=='link' or path.relative_to(app).as_posix() not in expected:
            raise ValueError('安装目录包含其他文件')


def remove_tree(root):
    # Read-only attributes on private Git objects and packaged files must
    # not block cleanup. Never chmod the destination of a junction.
    def retry(fn, path, exc):
        if not WINDOWS or not isinstance(exc,PermissionError) or fn not in (os.unlink,os.remove,os.rmdir):
            raise exc
        entry=Path(path)
        if linked(entry):
            raise exc
        entry.chmod(stat.S_IWRITE|stat.S_IREAD)
        fn(path)
    shutil.rmtree(root,onexc=retry)


def stamp(rows):
    return hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()


def retire(old, new, finished):
    # Never delete a tree on the strength of a pathname. The manifest
    # covers every original file, empty directory and allowed junction.
    for key in ('application', 'runtime', 'data', 'plugins'):
        if key not in finished or old[key] == new[key]:
            continue
        root = old[key]
        if not root.is_dir():
            continue
        safe(root)
        expected = finished[key]
        if stamp(inventory(root, key, old)) != expected:
            raise ValueError('旧目录已发生变化，已保留')
        if key == 'application':
            guard_product(root)
        if key == 'runtime':
            # Keep only unrecognized content in the old version cache.
            versions = root / 'versions'
            if versions.is_dir() and not linked(versions):
                for folder in versions.iterdir():
                    if (not re.fullmatch('[a-f0-9]{16}',folder.name) or linked(folder) or
                            not folder.is_dir()):
                        continue
                    identity = read(folder/'.natsum-runtime.json',{}).get('version','')
                    if re.fullmatch('[a-f0-9]{64}',identity) and identity.startswith(folder.name):
                        remove_tree(folder)
                if not any(versions.iterdir()):
                    versions.rmdir()
            for name in ('launcher.lock', 'process.json'):
                (root/name).unlink(missing_ok=True)
            if versions.exists():
                continue
        remove_tree(root)


def stopped(paths):
    record = read(paths['runtime']/'process.json',{})
    for name in ('pid','desktopPid'):
        pid = record.get(name)
        if isinstance(pid,int) and pid > 1 and alive(pid):
            raise ValueError('请等待上次任务结束')


def storage_space(old, new):
    sizes = {}
    for key in KEYS:
        if old[key] == new[key]:
            continue
        root = next(p for p in new[key].parents if p.is_dir())
        size = sum(path.stat().st_size for path, rel, kind in entries(old[key],key) if kind=='file')
        if key == 'runtime':
            # The runtime regenerates from the signed package instead of
            # bringing stale absolute interpreter paths across drives.
            size += sum(p.stat().st_size for p,k in files_in(old[key]/'versions') if k=='file') if (
                old[key]/'versions').is_dir() else 0
        drive = root.stat().st_dev
        sizes[drive] = sizes.get(drive,0) + size
        if shutil.disk_usage(root).free < sizes[drive] + 128*1024*1024:
            raise ValueError('目标磁盘空间不足')


def transfer(old, new, choices=None):
    guard_product(old['application'])
    stopped(old)
    storage_space(old, new)
    completed = {}
    created = []
    selected_empty = []
    same_data = old['data'] == new['data']
    swap = same_data and old['plugins'] != new['plugins']
    try:
        for key in ('application','runtime','plugins','data'):
            if old[key] == new[key]:
                continue
            dest = new[key]
            if os.path.lexists(dest):
                if not choices or key not in choices or dest!=Path(choices[key]) or linked(dest):
                    raise ValueError('目标目录已存在')
                # rmdir is an atomic emptiness check before taking ownership.
                dest.rmdir()
                selected_empty.append(dest)
            receipt = copy_tree(old[key], dest, key, old, new, created)
            completed[key] = stamp(receipt)
            if stamp(inventory(old[key],key,old)) != completed[key]:
                raise ValueError('原文件发生变化')
        if not same_data or old['plugins']!=new['plugins']:
            from host_platform import relink_profiles
            relink_profiles(old['data'],new['data'],old['plugins'],new['plugins'])
        if swap:
            switch_plugins(old,new)
        guard_product(new['application'])
        stopped(old)
        save(CLEANUP, dict(old=text_paths(old), new=text_paths(new), completed=completed))
        registry(old['application'], new['application'])
        save(CURRENT, text_paths(new))
    except BaseException:
        if not same_data and old['plugins']==new['plugins']:
            from host_platform import relink_profiles
            relink_profiles(new['data'],old['data'],new['plugins'],old['plugins'])
        if swap:
            switch_plugins(new,old)
        if CLEANUP.exists():
            registry(new['application'], old['application'])
            CLEANUP.unlink()
        for dest in reversed(created):
            if dest.is_dir() and not linked(dest):
                remove_tree(dest)
        for dest in selected_empty:
            if not os.path.lexists(dest):
                dest.mkdir(mode=0o700)
        raise


def process(op, selections):
    with lease():
        current = layout()
        if not current:
            return {'available':False}
        view = dict(available=True, current=text_paths(current))
        if op == 'finish':
            receipt = read(CLEANUP)
            if receipt and receipt['new'] == view['current']:
                old = checked(receipt['old'])
                retire(old, current, receipt['completed'])
                CLEANUP.unlink()
            return view
        if op == 'get':
            return view
        if op == 'apply':
            pending = read(PENDING)
            if pending and pending['old']==view['current']:
                if CLEANUP.exists():
                    raise ValueError('上次移动尚未完成')
                dest = plan(current,pending['choices'])
                if text_paths(dest) != pending['dest']:
                    raise ValueError('所选目录已改变')
                if dest != current:
                    with (current['runtime']/'launcher.lock').open('a+b') as lock:
                        lock_exclusive(lock,blocking=False)
                        transfer(current,dest,pending['choices'])
                    view.update(current=text_paths(dest), moved=True)
            PENDING.unlink(missing_ok=True)
            return view
        if op=='cancel':
            PENDING.unlink(missing_ok=True)
            return view
        if op not in ('preview','queue'):
            raise ValueError('命令无效')
        target = plan(current,selections)
        view.update(next=text_paths(target))
        if op=='queue':
            guard_product(APP)
            if CLEANUP.exists():
                raise ValueError('正在整理旧目录')
            save(PENDING,dict(old=view['current'],dest=view['next'],choices=selections))
        return view


if __name__ == '__main__':
    try:
        command = sys.argv[1]
        if command == 'check-install':
            check_install(Path(sys.argv[2]) if len(sys.argv)>2 else APP,APP)
            sys.exit(0)
        choices = json.loads(sys.stdin.buffer.read(32768) or b'{}')
        print(json.dumps(process(command,choices)))
    except (OSError,ValueError,KeyError,TypeError) as exc:
        if command == 'check-install':
            sys.exit(4)
        if command == 'apply':
            PENDING.unlink(missing_ok=True)
        message = str(exc) if type(exc) is ValueError else '目录不可用，请检查权限和空间'
        print(json.dumps({'error':message}))
