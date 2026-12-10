"""Private per-user content files. Public URLs never contain filesystem paths."""
import json
import os
from pathlib import Path
import re
import secrets

KINDS = {'text': 'chat', 'chat': 'chat', 'image': 'image', 'music': 'music',
         'video': 'video', 'tts': 'tts', 'asr': 'asr', 'speech': 'speech', 'audio': 'audio'}
SAFE = re.compile(r'[A-Za-z0-9_-]{1,128}\Z')


def kind_name(value):
    if value not in KINDS:
        raise ValueError('invalid_content_kind')
    return KINDS[value]


def private_json(path, value):
    temporary = path.with_name(path.name + '.' + secrets.token_hex(8) + '.tmp')
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, 'w') as handle:
            json.dump(value, handle, ensure_ascii=False, separators=(',', ':'))
            handle.write('\n')
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        path.chmod(0o600)
    finally:
        temporary.unlink(missing_ok=True)


class UserFiles:
    def __init__(self, root):
        if Path(root).is_symlink():
            raise ValueError('unsafe_user_directory')
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.root.resolve() != self.root:
            raise ValueError('unsafe_user_directory')
        self.root.chmod(0o700)

    def directory(self, user_id, kind, group):
        if type(user_id) is not int or user_id <= 0 or group not in {'conversations', 'requests', 'tasks', 'uploads', 'works'}:
            raise ValueError('invalid_user_directory')
        target = self.root / str(user_id) / kind_name(kind) / group
        if target.resolve() != target:
            raise ValueError('unsafe_user_directory')
        target.mkdir(parents=True, exist_ok=True, mode=0o700)
        for path in (target, target.parent, target.parent.parent):
            path.chmod(0o700)
        return target

    def path(self, user_id, kind, group, ident, suffix='.json'):
        if not isinstance(ident, str) or not SAFE.fullmatch(ident) or suffix not in {'.json', ''}:
            raise ValueError('invalid_content_id')
        target = self.directory(user_id, kind, group) / (ident + suffix)
        if target.resolve() != target:
            raise ValueError('unsafe_content_file')
        return target

    def write(self, user_id, kind, group, ident, value):
        path = self.path(user_id, kind, group, ident)
        private_json(path, value)
        return str(path.relative_to(self.root))

    def read(self, reference):
        path = self.root / reference
        if path.resolve() != path or not path.is_relative_to(self.root) or path.suffix != '.json':
            raise ValueError('unsafe_content_file')
        return json.loads(path.read_text())

    def remove(self, user_id, kind, group, ident):
        path = self.path(user_id, kind, group, ident)
        size = path.stat().st_size if path.is_file() else 0
        path.unlink(missing_ok=True)
        return size
