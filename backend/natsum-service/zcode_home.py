"""Natsum-owned ZCode user configuration, separate from session ledgers.

Only this application's state is migrated. Standalone ZCode's HOME is never read.
The one shared storage link has an exact path and target so deletion owners can
unlink it without following or charging another session for the shared bytes.
"""
import hashlib
import json
import os
import host_fs as fs
from pathlib import Path
import shutil
import threading
from uuid import uuid4
from omlx import ModelError

_lock = threading.RLock()
# Match the immutable official identity, never a command prefix or a user's
# similarly named package from a different marketplace.
SITE_PLUGIN = 'zcode-site@zcode-plugins-official'


def official_sites(item):
    if not isinstance(item, dict):
        return False
    return (item.get('pluginId') == SITE_PLUGIN or item.get('id') == SITE_PLUGIN or
            (item.get('marketplace') == 'zcode-plugins-official'
             and (item.get('name') == 'zcode-site' or item.get('pluginName') == 'zcode-site')))


def plugin_catalog(value):
    # The CLI still offers a suppressed built-in as a restore candidate.
    if not isinstance(value, dict):
        return value
    return {key: [item for item in rows if not official_sites(item)]
            if key in ('plugins', 'availablePlugins', 'installedPlugins', 'restorableBuiltins', 'skills')
            and isinstance(rows, list) else rows for key, rows in value.items()}


def _local_plugins(config):
    # This path has been validated beneath Natsum's private HOME. Suppression
    # is the upstream CLI's own switch for discovery, skills and MCP startup.
    # Never touch the standalone CLI HOME or remove plugin files.
    if not config.exists():
        _write(config, {'features': {'mcp': True}, 'plugins': {'suppressedBuiltins': [SITE_PLUGIN]}})
        return
    original = config.read_bytes()
    try:
        data = json.loads(original)
        plugins = data.setdefault('plugins', {})
        suppressed = plugins.setdefault('suppressedBuiltins', [])
        enabled = plugins.get('enabledPlugins', {})
        if not isinstance(suppressed, list) or not isinstance(enabled, dict):
            raise TypeError
    except (ValueError, TypeError, AttributeError) as error:
        raise ModelError(409, 'zcode_plugin_config', '请检查 Natsum 的 ZCode 插件配置，原文件已保留') from error
    if SITE_PLUGIN in suppressed and enabled.get(SITE_PLUGIN) is not True:
        return
    if SITE_PLUGIN not in suppressed:
        suppressed.append(SITE_PLUGIN)
    if enabled.get(SITE_PLUGIN) is True:
        enabled[SITE_PLUGIN] = False
    if config.is_symlink() or config.read_bytes() != original:
        raise ModelError(409, 'zcode_plugin_changed', '插件配置已更新，请重试')
    _write(config, data)


def _linked(path):
    return path.is_symlink() or (fs.WINDOWS and path.is_junction())


def _directory(root, path):
    root, path = Path(root).absolute(), Path(path).absolute()
    if not path.is_relative_to(root):
        raise ModelError(409, 'zcode_home_path', 'ZCode 用户配置目录不属于本应用')
    current = root
    for part in ('', *path.relative_to(root).parts):
        if part:
            current /= part
        if _linked(current):
            raise ModelError(409, 'storage_symlink', 'ZCode 配置目录包含未知链接')
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def _write(path, value):
    temporary = path.with_name(path.name + '.' + uuid4().hex + '.tmp')
    try:
        with os.fdopen(fs.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | fs.O_NOFOLLOW, 0o600), 'w') as stream:
            json.dump(value, stream, ensure_ascii=False, separators=(',', ':'))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def shared_plugin_link(data_root, path):
    """Return a link's CAS identity only for the exact app-owned plugin link."""
    base, path = Path(data_root).absolute(), Path(path).absolute()
    if not path.is_relative_to(base):
        return None
    parts = path.relative_to(base).parts
    # Native profile is native-sessions/<workspace>/<sid>/zcode/native-state/<authority>.
    session = (len(parts) == 9 and parts[0] == 'native-sessions' and
               parts[3:5] == ('zcode', 'native-state') and parts[6:] == ('storage', 'cli', 'plugins'))
    control = parts == ('native-controls', 'zcode', 'storage', 'cli', 'plugins')
    target = base / 'kernel-homes' / 'zcode' / 'plugins'
    if not (session or control) or not _linked(path):
        return None
    current = base
    for part in (*path.parent.relative_to(base).parts,):
        if _linked(current):
            return None
        current /= part
    if _linked(current) or _linked(target) or not target.is_dir():
        return None
    if (path.resolve(strict=True) != target if fs.WINDOWS else os.readlink(path) != str(target)):
        return None
    current = base
    for part in target.relative_to(base).parts:
        if _linked(current):
            return None
        current /= part
    info = path.lstat()
    return {'target': str(target), 'device': info.st_dev, 'inode': info.st_ino,
            'mtimeNs': info.st_mtime_ns}


def prepare_zcode_home(data_root, profile):
    """Initialize shared user config and a per-profile owned plugin link."""
    with _lock:
        base, profile = Path(data_root).absolute(), Path(profile).absolute()
        _directory(base, profile)
        home = _directory(base, base / 'kernel-homes' / 'zcode')
        config_dir = _directory(base, home / '.zcode' / 'cli')
        config = config_dir / 'config.json'
        legacy = profile / '.zcode' / 'cli' / 'config.json'
        sources = home / 'migration-sources.json'
        if config.is_symlink() or legacy.is_symlink() or sources.is_symlink() or any(
                _linked(directory) for directory in (profile / '.zcode', profile / '.zcode' / 'cli')):
            raise ModelError(409, 'storage_symlink', 'ZCode 用户配置不能是链接')
        provenance = json.loads(sources.read_text()) if sources.is_file() else {'version': 1, 'sources': {}}
        if legacy.is_file():
            raw = legacy.read_bytes()
            digest = hashlib.sha256(raw).hexdigest()
            key = str(legacy)
            if provenance['sources'].get(key, {}).get('sha256') != digest:
                if not config.exists():
                    value = json.loads(raw)
                    # Old adapters incorrectly wrote ephemeral MCP URLs here.
                    # Native create/resume now owns those exact per-actor URLs.
                    servers = value.get('mcp', {}).get('servers', {})
                    for name in ('natsum_web', 'natsum_host'):
                        entry = servers.get(name)
                        if isinstance(entry, dict) and str(entry.get('url', '')).startswith('http://127.0.0.1:'):
                            servers.pop(name)
                    _write(config, value)
                    status = 'copied'
                else:
                    status = 'preserved-existing'
                provenance['sources'][key] = {'sha256': digest, 'status': status}
                _write(sources, provenance)
        _local_plugins(config)
        plugins = _directory(base, home / 'plugins')
        instructions = home / '.zcode' / 'AGENTS.md'
        instructions_target = _directory(base, base / 'features' / '.gloom') / 'AGENTS.md'
        if _linked(instructions_target):
            raise ModelError(409, 'storage_symlink', '用户指令目标不能是链接')
        if (fs.WINDOWS and instructions.is_file() and not _linked(instructions)
                and instructions_target.is_file() and os.path.samefile(instructions, instructions_target)):
            pass
        elif _linked(instructions):
            if os.readlink(instructions) != str(instructions_target):
                raise ModelError(409, 'storage_symlink', '用户指令包含未知链接')
        else:
            if instructions.exists():
                if not instructions_target.exists():
                    shutil.copy2(instructions, instructions_target)
                backup = instructions.with_name('AGENTS-before-share-' + uuid4().hex + '.md')
                os.replace(instructions, backup)
                provenance['sources'][str(backup)] = {'status': 'preserved-user-instructions'}
                _write(sources, provenance)
            if fs.WINDOWS:
                # A hard link stays in this private profile and requires
                # neither elevation nor Windows Developer Mode.
                instructions_target.touch(mode=0o600, exist_ok=True)
                os.link(instructions_target, instructions)
            else:
                os.symlink(str(instructions_target), instructions)
        parent = _directory(base, profile / 'storage' / 'cli')
        link = parent / 'plugins'
        if _linked(link):
            if shared_plugin_link(base, link) is None:
                raise ModelError(409, 'storage_symlink', 'ZCode 插件目录包含未知链接')
        else:
            if link.exists():
                # Preserve all legacy data; never overwrite a shared install.
                for directory, subdirs, files in os.walk(link, followlinks=False):
                    if any(_linked(Path(directory) / item) for item in (*subdirs, *files)):
                        raise ModelError(409, 'storage_symlink', '旧 ZCode 插件目录包含未知链接')
                    destination = _directory(base, plugins / Path(directory).relative_to(link))
                    for name in files:
                        source, target = Path(directory) / name, destination / name
                        if not target.exists():
                            # Preserve mode/mtime; secrets never leave owned state.
                            shutil.copy2(source, target)
                backup = link.with_name('plugins-before-share-' + uuid4().hex)
                os.replace(link, backup)
                provenance['sources'][str(backup)] = {'status': 'preserved-plugin-source'}
                _write(sources, provenance)
            if fs.WINDOWS:
                import _winapi
                _winapi.CreateJunction(str(plugins), str(link))
            else:
                os.symlink(str(plugins), link, target_is_directory=True)
        return str(home)
