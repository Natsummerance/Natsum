"""Pinned RC47 read-only identity policy for BFF catalog and paid-result GETs.

Only the caller-selected dedicated New API database is opened. A fresh read-only
snapshot checks token/user metadata and the noncredential setups.version field;
passwords, dashboard credentials, conversations, logs, and balances are not read.
Billable requests still go through New API TokenAuth/BillingSession.
"""
from __future__ import annotations

import hmac
import ipaddress
from pathlib import Path
import re
import sqlite3
import time

SUPPORTED_VERSIONS = frozenset({
    "v1.0.0-rc.47",
    "v1.0.0-rc.47-deeksuck-loopback.1",
})

# GORM column spellings/types from the fixed model.Token/model.User/model.Setup
# and glebarez/sqlite v1.11.0. Additional unrelated columns are never selected.
_COLUMN_TYPES = {
    "tokens": {
        "id": "INTEGER", "user_id": "INTEGER", "key": "VARCHAR(128)",
        # ExpiredTime's upstream tag is `gorm:"bigint;default:-1"`, not
        # `type:bigint`; the pinned SQLite dialect therefore emits INTEGER.
        "status": "INTEGER", "expired_time": "INTEGER",
        "model_limits_enabled": "NUMERIC", "model_limits": "TEXT",
        "allow_ips": "TEXT", "allow_user_quota_query": "NUMERIC",
        "deleted_at": "DATETIME",
    },
    "users": {"id": "INTEGER", "status": "INTEGER", "deleted_at": "DATETIME"},
    "setups": {"version": "VARCHAR(50)"},
}
_KEY = re.compile(r"[A-Za-z0-9]{48}\Z")


class TokenPolicyError(Exception):
    """Stable BFF error interface, compatible with CoreError's public fields."""

    def __init__(self, message, status=401, code="invalid_api_key"):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code


def _unavailable():
    return TokenPolicyError("无法核对 API Key 状态", 503, "key_verification_unavailable")


def _authorize(action, first, second, database, _source):
    """A second guard against writes or accidentally selecting private fields."""
    if database not in (None, "main"):
        return sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_SELECT:
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_READ:
        if first in _COLUMN_TYPES and second in _COLUMN_TYPES[first]:
            return sqlite3.SQLITE_OK
        if first in {"sqlite_master", "sqlite_schema"} and second in {"name", "type"}:
            return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_PRAGMA:
        if first == "table_info" and second in _COLUMN_TYPES:
            return sqlite3.SQLITE_OK
        if first == "query_only" and second is None:
            return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_TRANSACTION and first in {"BEGIN", "ROLLBACK"}:
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def _verify_schema(connection):
    tables = connection.execute(
        "SELECT name, type FROM sqlite_schema "
        "WHERE name IN ('tokens', 'users', 'setups')"
    ).fetchall()
    if {row["name"]: row["type"] for row in tables} != {
        "tokens": "table", "users": "table", "setups": "table",
    }:
        raise _unavailable()
    for table, expected in _COLUMN_TYPES.items():
        # table is a fixed internal constant, never a caller-supplied name.
        columns = {row["name"]: row for row in connection.execute(
            'PRAGMA table_info("' + table + '")'
        ).fetchall()}
        for name, declared_type in expected.items():
            if name not in columns or "".join(columns[name]["type"].upper().split()) != declared_type:
                raise _unavailable()
        if table in {"tokens", "users"} and columns["id"]["pk"] != 1:
            raise _unavailable()
    versions = connection.execute("SELECT version FROM setups LIMIT 2").fetchall()
    if len(versions) != 1 or versions[0]["version"] not in SUPPORTED_VERSIONS:
        raise _unavailable()


def _canonical_ip(address):
    if not isinstance(address, str) or "%" in address:
        raise ValueError("unsupported IP")
    parsed = ipaddress.ip_address(address)
    if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped is not None:
        return parsed.ipv4_mapped
    return parsed


def _ip_allowed(raw_allow_ips, client_ip):
    # RC47 GetIpLimits removes ASCII spaces globally, splits on newlines,
    # trims each entry, then removes commas (commas are NOT separators).
    if raw_allow_ips is None:
        return True
    if not isinstance(raw_allow_ips, str):
        raise _unavailable()
    if any(ord(char) > 127 or ord(char) < 32 and char not in "\t\n\r\v\f"
           for char in raw_allow_ips):
        return False
    entries = [line.strip().replace(",", "")
               for line in raw_allow_ips.replace(" ", "").split("\n")]
    entries = [entry for entry in entries if entry]
    if not entries:
        return True
    # Go net.ParseIP has no scoped-zone syntax. Nonstandard control/Unicode
    # whitespace in a configured list is conservatively denied, not normalized
    # into a broader allow rule than the native gateway would understand.
    try:
        address = _canonical_ip(client_ip)
    except ValueError:
        return False
    for entry in entries:
        try:
            if "/" not in entry:
                if address == _canonical_ip(entry):
                    return True
                continue
            if "%" in entry:
                continue
            network = ipaddress.ip_network(entry, strict=False)
            if (isinstance(network, ipaddress.IPv6Network)
                    and network.network_address.ipv4_mapped is not None):
                network = ipaddress.IPv4Network(
                    (network.network_address.ipv4_mapped, network.prefixlen - 96), strict=False)
            if address.version == network.version and address in network:
                return True
        except ValueError:
            # Native IsIpInCIDRList ignores unparseable entries too.
            continue
    return False


def verify_token(db_path, issued_key_id, expected_owner_id, supplied_full_key, *, client_ip=None) -> dict:
    """Verify a platform-issued key for a BFF read without a quota requirement.

    Returns token_id/user_id, enabled account and token state, Unix expires_at
    (0 only for stored -1), model_limits policy, and read_only=True. Raises
    TokenPolicyError(.message/.status/.code); no credential or password is
    returned. db_path must come from trusted dedicated-platform configuration.
    Each call opens a new mode=ro/query_only snapshot, with no positive-auth cache.
    """
    invalid = TokenPolicyError("API Key 无效或已撤销")
    if (type(issued_key_id) is not int or issued_key_id <= 0
            or type(expected_owner_id) is not int or expected_owner_id <= 0
            or not isinstance(supplied_full_key, str)):
        raise invalid
    supplied = supplied_full_key.strip()
    if supplied.startswith("sk-"):
        supplied = supplied[3:]
    if not _KEY.fullmatch(supplied):
        raise invalid

    connection = None
    try:
        selected = Path(db_path).expanduser()
        if selected.is_symlink():
            raise _unavailable()
        selected = selected.resolve(strict=True)
        if not selected.is_file():
            raise _unavailable()
        # as_uri escapes ?, # and non-ASCII filename characters before adding
        # our fixed query, so no caller path can inject mode=rw/ATTACH options.
        connection = sqlite3.connect(selected.as_uri() + "?mode=ro", uri=True, timeout=1)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only=ON")
        if connection.execute("PRAGMA query_only").fetchone()[0] != 1:
            raise _unavailable()
        connection.execute("PRAGMA trusted_schema=OFF")
        connection.set_authorizer(_authorize)
        connection.execute("BEGIN")
        _verify_schema(connection)
        rows = connection.execute(
            'SELECT t.id AS token_id, t.user_id AS token_owner_id, t."key" AS stored_key, '
            't.status AS token_status, t.expired_time, t.model_limits_enabled, '
            't.model_limits, t.allow_ips, t.allow_user_quota_query, '
            't.deleted_at AS token_deleted_at, u.id AS user_id, '
            'u.status AS user_status, u.deleted_at AS user_deleted_at '
            'FROM tokens AS t JOIN users AS u ON u.id = t.user_id '
            'WHERE t.id = ? LIMIT 2',
            (issued_key_id,),
        ).fetchall()
        if len(rows) != 1:
            raise invalid
        row = rows[0]
        for field in ["token_id", "token_owner_id", "user_id", "token_status",
                      "user_status", "expired_time", "model_limits_enabled",
                      "allow_user_quota_query"]:
            if type(row[field]) is not int:
                raise _unavailable()
        if any(row[field] not in (0, 1) for field in ["model_limits_enabled", "allow_user_quota_query"]):
            raise _unavailable()
        stored = row["stored_key"]
        if not isinstance(stored, str) or not _KEY.fullmatch(stored):
            raise _unavailable()
        key_matches = hmac.compare_digest(supplied.encode("ascii"), stored.encode("ascii"))
        if (not key_matches or row["token_id"] != issued_key_id
                or row["token_owner_id"] != expected_owner_id
                or row["user_id"] != expected_owner_id
                or row["token_deleted_at"] is not None or row["user_deleted_at"] is not None):
            raise invalid
        if row["user_status"] != 1:
            raise TokenPolicyError("账号已停用", 403, "account_disabled")
        # Status4 is exhausted, not revoked: already-paid reads remain allowed.
        # Status3 is rejected even if its timestamp was subsequently extended.
        if row["token_status"] == 3:
            raise TokenPolicyError("API Key 已到期", 401, "expired_api_key")
        if row["token_status"] not in (1, 4):
            raise invalid
        expires = row["expired_time"]
        if expires != -1 and expires < int(time.time()):
            raise TokenPolicyError("API Key 已到期", 401, "expired_api_key")
        if not _ip_allowed(row["allow_ips"], client_ip):
            raise TokenPolicyError("此 API Key 不允许从该 IP 访问", 403, "api_key_ip_not_allowed")
        limits = row["model_limits"]
        if limits is None:
            limits = ""  # Native Go string zero value for a nullable legacy row.
        if not isinstance(limits, str):
            raise _unavailable()
        return {
            "token_id": row["token_id"], "user_id": row["user_id"],
            "token_status": row["token_status"], "user_status": row["user_status"],
            "expires_at": 0 if expires == -1 else expires,
            "model_limits_enabled": bool(row["model_limits_enabled"]),
            "model_limits": {name: True for name in limits.split(",")} if limits else {},
            "allow_user_quota_query": bool(row["allow_user_quota_query"]),
            "read_only": True,
        }
    except TokenPolicyError:
        raise
    except (OSError, sqlite3.Error, TypeError, ValueError):
        raise _unavailable() from None
    finally:
        if connection is not None:
            connection.close()
