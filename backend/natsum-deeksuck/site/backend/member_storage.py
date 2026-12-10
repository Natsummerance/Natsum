"""Account entitlements and owned content storage, measured without opening files."""
import os
import sqlite3

from .core import CoreError

GIB = 1024 ** 3
TIERS = {
    'free': ('免费', 1, 3),
    'plus': ('Plus', 10, 10),
    'pro5x': ('Pro5x', 20, 50),
    'pro10x': ('Pro10x', 20, 100),
    'pro50x': ('Pro50x', 30, 500),
    'ultra': ('Ultra', 50, None),
}

# Group-chat model turn limits by membership tier (None = unlimited).
GROUP_ROUND_LIMITS = {
    'free': 10,
    'plus': 20,
    'pro5x': 100,
    'pro10x': 200,
    'pro50x': 1000,
    'ultra': None,
}


def group_round_limit(tier, *, is_admin=False):
    if is_admin:
        return None
    return GROUP_ROUND_LIMITS.get(tier, 10)


def entitlement(db, owner):
    paid = {row['plan'] for row in db.execute(
        "SELECT DISTINCT plan FROM recharge_orders WHERE user_id=? AND status='credited'", (int(owner),))}
    return next((key for key in reversed(TIERS) if key in paid), 'free')


def tree_bytes(root):
    if root.resolve() != root or not root.is_dir():
        return 0
    pending = [root]
    size = 0
    while pending:
        try:
            with os.scandir(pending.pop()) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            pending.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            size += entry.stat(follow_symlinks=False).st_size
                    except FileNotFoundError:
                        continue  # Atomic writers and deletion may replace a file during the scan.
        except FileNotFoundError:
            continue
    return size


def _status(db, owner, roots):
    owner = int(owner)
    tier = entitlement(db, owner)
    label, capacity, persona_limit = TIERS[tier]
    size = sum(tree_bytes(root / str(owner)) for root in roots)
    size += db.execute('''SELECT
        coalesce((SELECT sum(length(CAST(definition AS BLOB)) + coalesce(length(avatar),0)) FROM personas WHERE user_id=?),0) +
        coalesce((SELECT sum(length(CAST(snapshot AS BLOB))) FROM conversation_personas WHERE user_id=?),0) +
        coalesce((SELECT sum(length(CAST(messages AS BLOB))) FROM conversations WHERE user_id=? AND json_type(messages,'$._file') IS NULL),0) +
        coalesce((SELECT sum(length(CAST(payload AS BLOB))) FROM content WHERE user_id=? AND json_type(payload,'$._file') IS NULL),0) +
        coalesce((SELECT sum(length(CAST(payload AS BLOB))) FROM tasks WHERE user_id=? AND json_type(payload,'$._file') IS NULL),0) +
        coalesce((SELECT length(CAST(value AS BLOB)) FROM settings WHERE name=?),0)''',
        (owner,) * 5 + ('speech:' + str(owner),)).fetchone()[0]
    return {'tier': tier, 'label': label, 'used_bytes': size, 'limit_bytes': capacity * GIB, 'persona_limit': persona_limit}


def storage_status(store, owner, db=None):
    roots = (store.files.root, store.directory.parent.resolve() / 'uploads')
    if db is not None:
        return _status(db, owner, roots)
    with store.db() as connection:
        return _status(connection, owner, roots)


def media_fits(outputs, owner, growth):
    """Check the adapter's already-written output before it becomes a retained work."""
    platform = outputs.parent
    path = platform / 'gateway/platform.sqlite3'
    if not path.is_file():
        return True  # Standalone adapter fixtures have no gateway accounts.
    db = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)
    try:
        db.row_factory = sqlite3.Row
        value = _status(db, owner, (outputs, platform / 'uploads'))
        return value['used_bytes'] + growth <= value['limit_bytes']
    finally:
        db.close()


def batch_status(store, owners):
    """One membership and storage snapshot per owner over a single connection."""
    owners = [int(owner) for owner in owners]
    statuses = {}
    if not owners:
        return statuses
    roots = (store.files.root, store.directory.parent.resolve() / 'uploads')
    with store.db() as connection:
        for owner in owners:
            statuses[owner] = _status(connection, owner, roots)
        marks = connection.execute(
            'SELECT user_id, MAX(credited_at) FROM recharge_orders '
            f"WHERE status='credited' AND user_id IN ({','.join('?' * len(owners))}) GROUP BY user_id",
            owners).fetchall()
    for row in marks:
        statuses[int(row[0])]['last_recharged_at'] = row[1]
    return statuses


def require_storage(store, owner, growth=1, *, db=None):
    if growth <= 0:
        return
    value = storage_status(store, owner, db)
    if value['used_bytes'] + growth > value['limit_bytes']:
        raise CoreError('媒体库空间不足，请在「我的内容」删除一些内容后重试', 409, 'storage_quota_exceeded')
