"""Private platform state. Never imports existing local chat or media histories."""
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
import threading
import time
from uuid import UUID, uuid5

from .user_files import UserFiles


def stamp():
    return datetime.now(timezone.utc).isoformat()


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def chat_media_id(request_id):
    return str(uuid5(UUID(request_id), 'chat-media'))


class Store:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.directory.chmod(0o700)
        self.path = self.directory / "platform.sqlite3"
        self.lock = threading.RLock()
        self.files = UserFiles(self.directory.parent / 'users')
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS sessions (
                  sid TEXT PRIMARY KEY, user_id INTEGER NOT NULL, csrf TEXT NOT NULL,
                  payload TEXT NOT NULL, expires REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS issued_keys (
                  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, key_hash TEXT UNIQUE NOT NULL,
                  name TEXT NOT NULL, masked_key TEXT NOT NULL, created_at TEXT NOT NULL,
                  internal INTEGER NOT NULL DEFAULT 0, secret_value TEXT);
                CREATE TABLE IF NOT EXISTS uploads (
                  id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, name TEXT NOT NULL,
                  path TEXT NOT NULL, mime TEXT NOT NULL, size INTEGER NOT NULL, created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS content (
                  id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, kind TEXT NOT NULL,
                  model TEXT NOT NULL, created_at TEXT NOT NULL, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS operations (
                  id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, fingerprint TEXT NOT NULL,
                  status TEXT NOT NULL, response TEXT, created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS tasks (
                  id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, native_id TEXT NOT NULL,
                  payload TEXT NOT NULL, created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS recharge_orders (
                  id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, week_start TEXT NOT NULL,
                  order_code TEXT NOT NULL UNIQUE, plan TEXT NOT NULL, amount_fen INTEGER NOT NULL,
                  credits INTEGER NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL,
                  transaction_ref TEXT, payment_date TEXT, reviewer_id INTEGER, credited_at TEXT,
                  UNIQUE(user_id, week_start));
                CREATE TABLE IF NOT EXISTS key_blocks (
                  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, blocked_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS conversations (
                  id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, title TEXT NOT NULL,
                  model TEXT NOT NULL, messages TEXT NOT NULL, active_request_id TEXT,
                  created_at TEXT NOT NULL, updated_at TEXT NOT NULL, deleted_at TEXT);
                CREATE TABLE IF NOT EXISTS composer_metrics (
                  receipt TEXT PRIMARY KEY, conversation TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                  cohort INTEGER NOT NULL, attempted INTEGER NOT NULL DEFAULT 0, offered INTEGER NOT NULL DEFAULT 0,
                  shown INTEGER NOT NULL DEFAULT 0, accepted INTEGER NOT NULL DEFAULT 0, done_turns INTEGER);
                CREATE TABLE IF NOT EXISTS content_tombstones (
                  id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, kind TEXT NOT NULL, deleted_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS invitations (
                  id TEXT PRIMARY KEY, code_hash TEXT UNIQUE NOT NULL, masked_code TEXT NOT NULL,
                  label TEXT NOT NULL, creator_id INTEGER NOT NULL, created_at TEXT NOT NULL,
                  expires_at REAL NOT NULL, status TEXT NOT NULL, username TEXT, user_id INTEGER);
                CREATE TABLE IF NOT EXISTS personas (
                  id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, definition TEXT NOT NULL,
                  avatar BLOB, version INTEGER NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS personas_by_owner ON personas(user_id,created_at);
                CREATE TABLE IF NOT EXISTS persona_distributions (
                  campaign TEXT NOT NULL, user_id INTEGER NOT NULL, persona_id TEXT NOT NULL UNIQUE,
                  created_at TEXT NOT NULL, PRIMARY KEY(campaign,user_id));
                CREATE TABLE IF NOT EXISTS key_personas (
                  key_id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, persona_id TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS conversation_personas (
                  conversation_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, snapshot TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS conversation_speech (
                  id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL, user_id INTEGER NOT NULL,
                  fingerprint TEXT NOT NULL, voice_model TEXT NOT NULL, voice TEXT NOT NULL,
                  status TEXT NOT NULL, milliseconds INTEGER, quota INTEGER, created_at TEXT NOT NULL,
                  UNIQUE(conversation_id,fingerprint));
                CREATE TABLE IF NOT EXISTS conversation_speech_requests (
                  id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL, user_id INTEGER NOT NULL,
                  message_index INTEGER NOT NULL, clip_id TEXT NOT NULL, cached INTEGER NOT NULL,
                  error_code TEXT, error_message TEXT);
                CREATE TABLE IF NOT EXISTS user_memories (
                  user_id INTEGER PRIMARY KEY, memory TEXT NOT NULL DEFAULT '',
                  pending_rounds INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL DEFAULT '',
                  model_id TEXT NOT NULL DEFAULT '');
                CREATE TABLE IF NOT EXISTS group_chats (
                  id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, preset_key TEXT,
                  title TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
                  scenario TEXT NOT NULL DEFAULT '', config TEXT NOT NULL,
                  members TEXT NOT NULL, messages TEXT NOT NULL DEFAULT '[]',
                  rounds_used INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'idle',
                  created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                  UNIQUE(user_id, preset_key));
                CREATE INDEX IF NOT EXISTS group_chats_by_user ON group_chats(user_id, updated_at);
                CREATE INDEX IF NOT EXISTS speech_requests_by_conversation ON conversation_speech_requests(conversation_id,user_id);
                CREATE INDEX IF NOT EXISTS content_by_user_date ON content(user_id,created_at);
                CREATE INDEX IF NOT EXISTS conversations_by_user_date ON conversations(user_id,updated_at);
                CREATE INDEX IF NOT EXISTS tasks_by_user_date ON tasks(user_id,created_at);
                CREATE INDEX IF NOT EXISTS uploads_by_user_date ON uploads(user_id,created_at);
            """)
            if 'selected_request_id' not in {row['name'] for row in db.execute('PRAGMA table_info(conversations)')}:
                db.execute('ALTER TABLE conversations ADD COLUMN selected_request_id TEXT')
            mem_cols = {row['name'] for row in db.execute('PRAGMA table_info(user_memories)')}
            if 'items' not in mem_cols:
                db.execute("ALTER TABLE user_memories ADD COLUMN items TEXT NOT NULL DEFAULT '[]'")
            if 'instructions' not in mem_cols:
                db.execute("ALTER TABLE user_memories ADD COLUMN instructions TEXT NOT NULL DEFAULT ''")
            if 'instructions_enabled' not in mem_cols:
                db.execute('ALTER TABLE user_memories ADD COLUMN instructions_enabled INTEGER NOT NULL DEFAULT 1')
            if 'memory_enabled' not in mem_cols:
                db.execute('ALTER TABLE user_memories ADD COLUMN memory_enabled INTEGER NOT NULL DEFAULT 1')
            metric_cols = {row['name'] for row in db.execute('PRAGMA table_info(composer_metrics)')}
            if 'suggestion' not in metric_cols:
                db.execute("ALTER TABLE composer_metrics ADD COLUMN suggestion TEXT NOT NULL DEFAULT ''")
            if 'dismissed' not in metric_cols:
                db.execute('ALTER TABLE composer_metrics ADD COLUMN dismissed INTEGER NOT NULL DEFAULT 0')
        self.path.chmod(0o600)

    def _content_index(self, ident, user_id, kind, payload):
        reference = self.files.write(int(user_id), kind, 'requests', ident, payload)
        first = payload.get('prompt') or next((m.get('content', '') for m in payload.get('messages', [])
                                               if m.get('role') == 'user'), '')
        title = first[:80] if isinstance(first, str) else '[图文对话]'
        result = {key: payload[key] for key in ('conversation_id', 'branch_group', 'turn_index', 'workflow') if key in payload}
        completion = payload.get('completion', {})
        if completion:
            result['completion'] = {key: completion[key] for key in ('status', 'usage') if key in completion}
        return {**result, '_file': reference, 'title': title}

    def _payload(self, value):
        parsed = json.loads(value) if isinstance(value, str) else value
        return self.files.read(parsed['_file']) if isinstance(parsed, dict) and '_file' in parsed else parsed

    def _archive_conversation(self, db, ident):
        row = db.execute('SELECT * FROM conversations WHERE id=?', (ident,)).fetchone()
        value = dict(row)
        value['messages'] = self._messages(value['messages'])
        reference = self.files.write(int(row['user_id']), 'text', 'conversations', ident, value)
        db.execute('UPDATE conversations SET messages=? WHERE id=?',
                   (json.dumps({'_file': reference}), ident))

    def _messages(self, raw):
        parsed = self._payload(raw)
        return parsed['messages'] if isinstance(parsed, dict) and 'messages' in parsed else parsed

    def _task_payload(self, raw):
        parsed = self._payload(raw)
        return parsed['payload'] if isinstance(parsed, dict) and 'payload' in parsed else parsed

    def archive_existing(self):
        """Run only under the gateway runtime lock; no content is returned/logged."""
        counts = {'conversations': 0, 'requests': 0, 'tasks': 0}
        with self.db() as db:
            for row in db.execute('SELECT id,user_id,kind,payload FROM content').fetchall():
                if '_file' not in json.loads(row['payload']):
                    index = self._content_index(row['id'], row['user_id'], row['kind'], json.loads(row['payload']))
                    db.execute('UPDATE content SET payload=? WHERE id=?', (json.dumps(index, ensure_ascii=False), row['id']))
                    counts['requests'] += 1
            for row in db.execute('SELECT id,messages FROM conversations').fetchall():
                if not isinstance(json.loads(row['messages']), dict):
                    self._archive_conversation(db, row['id']); counts['conversations'] += 1
            for row in db.execute('SELECT * FROM tasks').fetchall():
                if '_file' not in json.loads(row['payload']):
                    payload = json.loads(row['payload'])
                    reference = self.files.write(int(row['user_id']), payload.get('type', 'speech'), 'tasks', row['id'], dict(row) | {'payload': payload})
                    db.execute('UPDATE tasks SET payload=? WHERE id=?',
                        (json.dumps({'_file': reference, 'status': payload.get('status')}), row['id']))
                    counts['tasks'] += 1
        return counts

    @contextmanager
    def db(self):
        with self.lock:
            db = sqlite3.connect(self.path, timeout=15)
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA secure_delete=ON")
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise
            finally:
                db.close()
                for suffix in ("", "-wal", "-shm"):
                    p = Path(str(self.path) + suffix)
                    if p.exists():
                        p.chmod(0o600)

    def create_session(self, payload):
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
        expires = time.time() + 7 * 86400
        with self.db() as db:
            db.execute("DELETE FROM sessions WHERE expires < ?", (time.time(),))
            db.execute("INSERT INTO sessions VALUES (?,?,?,?,?)", (
                digest(token), int(payload["user"]["id"]), csrf,
                json.dumps(payload, ensure_ascii=False), expires))
        return token, csrf

    def session(self, token):
        if not token:
            return None
        with self.db() as db:
            row = db.execute("SELECT * FROM sessions WHERE sid=? AND expires>?",
                             (digest(token), time.time())).fetchone()
        if not row:
            return None
        result = dict(row)
        result["payload"] = json.loads(result["payload"])
        return result

    def save_session(self, session):
        with self.db() as db:
            db.execute("UPDATE sessions SET payload=? WHERE sid=?", (
                json.dumps(session["payload"], ensure_ascii=False), session["sid"]))

    def save_session_user(self, session, user):
        # A slow /self response may carry an old JWT/refresh pair. Merge only
        # user metadata so it cannot undo another request's token rotation.
        with self.db() as db:
            row = db.execute("SELECT payload FROM sessions WHERE sid=?", (session['sid'],)).fetchone()
            if not row:
                return
            payload = json.loads(row['payload'])
            payload['user'] = user
            db.execute("UPDATE sessions SET payload=? WHERE sid=?", (
                json.dumps(payload, ensure_ascii=False), session['sid']))
            session['payload'] = payload

    def content_item(self, ident, user_id):
        with self.db() as db:
            row = db.execute('SELECT * FROM content WHERE id=? AND user_id=?', (ident, int(user_id))).fetchone()
        return dict(row) | {'payload': self._payload(row['payload'])} if row else None

    def conversation(self, ident, user_id, include_deleted=False):
        with self.db() as db:
            row = db.execute('SELECT * FROM conversations WHERE id=? AND user_id=?', (ident, int(user_id))).fetchone()
        if not row or (row['deleted_at'] and not include_deleted):
            return None
        return dict(row) | {'messages': self._messages(row['messages'])}

    def conversations(self, user_id):
        with self.db() as db:
            rows = db.execute('SELECT id,title,model,active_request_id,selected_request_id,created_at,updated_at FROM conversations '
                'WHERE user_id=? AND deleted_at IS NULL ORDER BY updated_at DESC LIMIT 200', (int(user_id),)).fetchall()
        return [dict(row) for row in rows]

    def create_conversation(self, ident, user_id, model, title='新对话', *, persona=None):
        now = stamp()
        with self.db() as db:
            db.execute('INSERT INTO conversations (id,user_id,title,model,messages,active_request_id,created_at,updated_at,deleted_at,selected_request_id) VALUES (?,?,?,?,?,?,?,?,?,?)',
                       (ident, int(user_id), title, model, '[]', None, now, now, None, None))
            db.execute('INSERT INTO conversation_personas VALUES (?,?,?)', (ident, int(user_id), json.dumps(persona, ensure_ascii=False)))
            self._archive_conversation(db, ident)
        return self.conversation(ident, user_id)

    def rename_conversation(self, ident, user_id, title):
        with self.db() as db:
            db.execute('UPDATE conversations SET title=?,updated_at=? WHERE id=? AND user_id=? AND deleted_at IS NULL',
                       (title, stamp(), ident, int(user_id)))
            self._archive_conversation(db, ident)

    def rename_conversation_if_current(self, ident, user_id, request_id, fallback, title):
        with self.db() as db:
            changed = db.execute('UPDATE conversations SET title=? WHERE id=? AND user_id=? AND selected_request_id=? '
                'AND title=? AND active_request_id IS NULL AND deleted_at IS NULL', (title, ident, user_id, request_id, fallback))
            if changed.rowcount:
                self._archive_conversation(db, ident)

    def remove_conversation(self, ident, user_id):
        with self.db() as db:
            db.execute('UPDATE conversations SET deleted_at=? WHERE id=? AND user_id=?', (stamp(), ident, int(user_id)))
            self._archive_conversation(db, ident)

    def restore_conversation(self, ident, user_id):
        with self.db() as db:
            db.execute('UPDATE conversations SET deleted_at=NULL WHERE id=? AND user_id=?', (ident, int(user_id)))
            self._archive_conversation(db, ident)

    def claim_conversation(self, ident, user_id, request_id, model, messages):
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM conversations WHERE id=? AND user_id=? AND deleted_at IS NULL',
                             (ident, int(user_id))).fetchone()
            if not row:
                raise ValueError('conversation_not_found')
            if row['active_request_id']:
                raise ValueError('conversation_busy')
            first = next((m.get('content', '') for m in messages if m.get('role') == 'user'), '')
            if isinstance(first, list):
                first = ' '.join(p.get('text', '') for p in first if isinstance(p, dict) and p.get('type') == 'text')
            title = row['title']
            if title == '新对话' and isinstance(first, str) and first.strip():
                title = ' '.join(first.strip().split())[:32]
            db.execute('UPDATE conversations SET model=?,title=?,messages=?,active_request_id=?,selected_request_id=?,updated_at=? WHERE id=?',
                (model, title, json.dumps(messages, ensure_ascii=False), request_id, request_id, stamp(), ident))
            self._archive_conversation(db, ident)

    def finish_conversation(self, ident, user_id, request_id, messages, completion, merge_last=False):
        final = list(messages)
        completion_message = {'role': 'assistant', 'content': completion.get('content', ''),
                              **({'reasoning_content': completion['reasoning_content']} if completion.get('reasoning_content') else {}),
                              **({'sources': completion['sources']} if completion.get('sources') else {}),
                              **({'media': completion['media']} if completion.get('media') else {})}
        if completion.get('content') or completion.get('reasoning_content') or completion.get('media'):
            if merge_last and final and final[-1].get('role') == 'assistant':
                # “继续生成”：把本轮增量并回上一条回复，而不是另起一条助手消息
                base = final[-1]
                merged = dict(base)
                merged['content'] = (base.get('content') or '') + (completion_message['content'] or '')
                if base.get('reasoning_content') or completion_message.get('reasoning_content'):
                    merged['reasoning_content'] = (base.get('reasoning_content') or '') + (completion_message.get('reasoning_content') or '')
                for key in ('sources', 'media'):
                    if completion_message.get(key) and not base.get(key):
                        merged[key] = completion_message[key]
                final[-1] = merged
            else:
                final.append(completion_message)
        with self.db() as db:
            db.execute('UPDATE conversations SET messages=?,active_request_id=?,selected_request_id=?,updated_at=? '
                'WHERE id=? AND user_id=? AND active_request_id=?',
                (json.dumps(final, ensure_ascii=False), request_id if completion['status'] == 'unknown' else None,
                 request_id, stamp(), ident, int(user_id), request_id))
            self._archive_conversation(db, ident)

    def conversation_branches(self, ident, user_id):
        with self.db() as db:
            rows = db.execute("SELECT id AS request_id,model,created_at,"
                "json_extract(payload,'$.branch_group') AS branch_group,"
                "json_extract(payload,'$.turn_index') AS turn_index,"
                "json_extract(payload,'$.completion.status') AS status FROM content "
                "WHERE user_id=? AND kind='text' AND json_extract(payload,'$.conversation_id')=? "
                "ORDER BY created_at ASC LIMIT 100", (int(user_id), ident)).fetchall()
        return [dict(row) for row in rows]

    def select_conversation_branch(self, ident, user_id, snapshot):
        payload = snapshot['payload']
        completion = payload['completion']
        messages = list(payload['messages'])
        if completion.get('content') or completion.get('reasoning_content') or completion.get('media'):
            messages.append({'role': 'assistant', 'content': completion.get('content', ''),
                **({'reasoning_content': completion['reasoning_content']} if completion.get('reasoning_content') else {}),
                **({'sources': completion['sources']} if completion.get('sources') else {}),
                **({'media': completion['media']} if completion.get('media') else {})})
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT active_request_id FROM conversations WHERE id=? AND user_id=? AND deleted_at IS NULL',
                             (ident, int(user_id))).fetchone()
            if not row:
                raise ValueError('conversation_not_found')
            if row['active_request_id']:
                raise ValueError('conversation_busy')
            db.execute('UPDATE conversations SET messages=?,model=?,selected_request_id=?,updated_at=? WHERE id=? AND user_id=?',
                       (json.dumps(messages, ensure_ascii=False), snapshot['model'], snapshot['id'], stamp(), ident, int(user_id)))
            self._archive_conversation(db, ident)

    def session_by_hash(self, sid):
        with self.db() as db:
            row = db.execute("SELECT * FROM sessions WHERE sid=? AND expires>?", (sid, time.time())).fetchone()
        if not row:
            return None
        return dict(row) | {"payload": json.loads(row["payload"])}

    def delete_session(self, token):
        with self.db() as db:
            db.execute("DELETE FROM sessions WHERE sid=?", (digest(token),))

    def record_key(self, item, key, user_id, internal=False):
        mask = key[:7] + "…" + key[-4:]
        with self.db() as db:
            db.execute("INSERT OR REPLACE INTO issued_keys VALUES (?,?,?,?,?,?,?,?)", (
                int(item["id"]), int(user_id), digest(key), item.get("name", ""), mask,
                stamp(), int(internal), key if internal else None))

    def key_owner(self, key):
        with self.db() as db:
            row = db.execute("SELECT id,user_id,name,internal FROM issued_keys WHERE key_hash=? AND id NOT IN (SELECT id FROM key_blocks)",
                             (digest(key),)).fetchone()
        return dict(row) if row else None

    def internal_key(self, user_id):
        with self.db() as db:
            row = db.execute("SELECT * FROM issued_keys WHERE user_id=? AND internal=1",
                             (int(user_id),)).fetchone()
        return dict(row) if row else None

    def remove_key(self, key_id, user_id):
        with self.db() as db:
            db.execute('DELETE FROM key_personas WHERE key_id=? AND user_id=?', (int(key_id), int(user_id)))
            db.execute("DELETE FROM issued_keys WHERE id=? AND user_id=?",
                       (int(key_id), int(user_id)))

    def forget_member_keys(self, user_id):
        """Drop the platform-side registry for a deleted member; core already revoked the keys."""
        with self.db() as db:
            db.execute('DELETE FROM key_personas WHERE user_id=?', (int(user_id),))
            db.execute('DELETE FROM key_blocks WHERE user_id=?', (int(user_id),))
            db.execute('DELETE FROM issued_keys WHERE user_id=?', (int(user_id),))

    def key_metadata(self, user_id):
        with self.db() as db:
            rows = db.execute("SELECT id,name,masked_key,created_at,internal,(SELECT blocked_at FROM key_blocks WHERE key_blocks.id=issued_keys.id) AS revoked_at FROM issued_keys WHERE user_id=?",
                              (int(user_id),)).fetchall()
        return {row["id"]: dict(row) for row in rows}

    def administered_keys(self):
        with self.db() as db:
            rows = db.execute('SELECT id,user_id,name,masked_key,created_at,'
                '(SELECT blocked_at FROM key_blocks WHERE key_blocks.id=issued_keys.id) AS revoked_at '
                'FROM issued_keys WHERE internal=0 ORDER BY created_at DESC').fetchall()
        return [dict(row) for row in rows]

    def block_key(self, key_id):
        with self.db() as db:
            row = db.execute('SELECT id,user_id FROM issued_keys WHERE id=? AND internal=0', (int(key_id),)).fetchone()
            if not row:
                return False
            db.execute('INSERT OR IGNORE INTO key_blocks VALUES (?,?,?)', (row['id'], row['user_id'], stamp()))
        return True

    def setting(self, name, default):
        with self.db() as db:
            row = db.execute("SELECT value FROM settings WHERE name=?", (name,)).fetchone()
        return json.loads(row[0]) if row else default

    def set_setting(self, name, value):
        with self.db() as db:
            db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)",
                       (name, json.dumps(value, ensure_ascii=False)))

    def user_memory(self, user_id):
        with self.db() as db:
            row = db.execute(
                'SELECT memory,items,pending_rounds,updated_at,model_id,instructions,instructions_enabled,memory_enabled '
                'FROM user_memories WHERE user_id=?',
                (int(user_id),),
            ).fetchone()
        raw_items = row['items'] if row else '[]'
        try:
            items = json.loads(raw_items) if raw_items else []
        except ValueError:
            items = []
        if not isinstance(items, list):
            items = []
        return {
            'memory': row['memory'] if row else '',
            'items': items,
            'pending_rounds': row['pending_rounds'] if row else 0,
            'updated_at': row['updated_at'] if row else '',
            'model_id': row['model_id'] if row else '',
            'instructions': row['instructions'] if row else '',
            'instructions_enabled': bool(row['instructions_enabled']) if row else True,
            'memory_enabled': bool(row['memory_enabled']) if row else True,
        }

    def bump_user_memory(self, user_id, rounds=1):
        with self.db() as db:
            db.execute('INSERT INTO user_memories(user_id,memory,items,pending_rounds,updated_at,model_id) '
                       'VALUES(?,"","[]",?,?,?) ON CONFLICT(user_id) DO UPDATE SET pending_rounds=pending_rounds+excluded.pending_rounds',
                       (int(user_id), int(rounds), stamp(), ''))
            return db.execute('SELECT pending_rounds FROM user_memories WHERE user_id=?', (int(user_id),)).fetchone()['pending_rounds']

    def save_user_memory(self, user_id, memory, model_id, items=None):
        encoded_items = json.dumps(items if items is not None else [], ensure_ascii=False)
        with self.db() as db:
            db.execute('INSERT INTO user_memories(user_id,memory,items,pending_rounds,updated_at,model_id) VALUES(?,?,?,0,?,?) '
                       'ON CONFLICT(user_id) DO UPDATE SET memory=excluded.memory,items=excluded.items,pending_rounds=0,'
                       'updated_at=excluded.updated_at,model_id=excluded.model_id',
                       (int(user_id), memory, encoded_items, stamp(), model_id))

    def save_user_memory_settings(self, user_id, *, instructions=None, instructions_enabled=None, memory_enabled=None):
        current = self.user_memory(user_id)
        next_instructions = current['instructions'] if instructions is None else str(instructions).strip()[:1200]
        next_inst_on = current['instructions_enabled'] if instructions_enabled is None else bool(instructions_enabled)
        next_mem_on = current['memory_enabled'] if memory_enabled is None else bool(memory_enabled)
        with self.db() as db:
            db.execute(
                'INSERT INTO user_memories(user_id,memory,items,pending_rounds,updated_at,model_id,'
                'instructions,instructions_enabled,memory_enabled) VALUES(?,"","[]",0,"","",?,?,?) '
                'ON CONFLICT(user_id) DO UPDATE SET instructions=excluded.instructions,'
                'instructions_enabled=excluded.instructions_enabled,memory_enabled=excluded.memory_enabled',
                (int(user_id), next_instructions, int(next_inst_on), int(next_mem_on)),
            )

    def save_content(self, ident, user_id, kind, model, payload):
        with self.db() as db:
            if db.execute('SELECT 1 FROM content_tombstones WHERE id=?', (ident,)).fetchone():
                return
            index = self._content_index(ident, user_id, kind, payload)
            db.execute("INSERT OR REPLACE INTO content VALUES (?,?,?,?,?,?)", (
                ident, int(user_id), kind, model, stamp(), json.dumps(index, ensure_ascii=False)))

    def mark_interrupted_requests(self):
        # Called only after the BFF's exclusive runtime lock is held. Existing
        # model processes are never touched and no uncertain request is replayed.
        error = json.dumps({'code': 'generation_interrupted', 'message': '服务重启前的请求结果待核对，请勿重复提交'}, ensure_ascii=False)
        with self.db() as db:
            rows = db.execute("SELECT * FROM content WHERE kind='text' AND json_extract(payload,'$.completion.status')='running'").fetchall()
            for row in rows:
                payload = self._payload(row['payload'])
                payload['completion'].update(status='unknown', error=json.loads(error))
                index = self._content_index(row['id'], row['user_id'], row['kind'], payload)
                db.execute('UPDATE content SET payload=? WHERE id=?', (json.dumps(index, ensure_ascii=False), row['id']))

    def content(self, user_id=None, limit=100):
        with self.db() as db:
            if user_id is None:
                rows = db.execute("SELECT * FROM content ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
            else:
                rows = db.execute("SELECT * FROM content WHERE user_id=? ORDER BY created_at DESC LIMIT ?",
                                  (int(user_id), limit)).fetchall()
        return [dict(row) | {"payload": self._payload(row["payload"])} for row in rows]

    def begin_operation(self, ident, user_id, payload):
        fingerprint = digest(json.dumps(payload, sort_keys=True, ensure_ascii=False))
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM operations WHERE id=?", (ident,)).fetchone()
            if row:
                if row["user_id"] != int(user_id) or row["fingerprint"] != fingerprint:
                    raise ValueError("idempotency_conflict")
                return dict(row)
            db.execute("INSERT INTO operations VALUES (?,?,?,?,?,?)", (
                ident, int(user_id), fingerprint, "pending", None, stamp()))
        return None

    def finish_operation(self, ident, response):
        with self.db() as db:
            db.execute("UPDATE operations SET status='complete',response=? WHERE id=?", (
                json.dumps(response, ensure_ascii=False), ident))

    def save_task(self, ident, user_id, native_id, payload):
        with self.db() as db:
            if db.execute('SELECT 1 FROM content_tombstones WHERE id=?', (ident,)).fetchone():
                return
            reference = self.files.write(int(user_id), payload.get('type', 'speech'), 'tasks', ident,
                {'id': ident, 'user_id': int(user_id), 'native_id': native_id, 'payload': payload})
            index = {'_file': reference, 'status': payload.get('status')}
            conversation = payload.get('_private', {}).get('conversation_id')
            if conversation:
                index['conversation_id'] = conversation
            db.execute("INSERT OR REPLACE INTO tasks VALUES (?,?,?,?,?)", (
                ident, int(user_id), native_id, json.dumps(index), stamp()))

    def conversation_media_tasks(self, db, ident, owner):
        # Older chat tasks have a deterministic ID but no stored conversation ID.
        legacy_ids = [chat_media_id(row['id']) for row in db.execute(
            "SELECT id FROM content WHERE user_id=? AND kind='text' AND json_extract(payload,'$.conversation_id')=?",
            (owner, ident))]
        rows = db.execute("""SELECT * FROM tasks WHERE user_id=? AND
            (json_extract(payload,'$.conversation_id')=? OR id IN (SELECT value FROM json_each(?)))""",
            (owner, ident, json.dumps(legacy_ids))).fetchall()
        tasks = [dict(row) | {'payload': self._task_payload(row['payload'])} for row in rows]
        return [task for task in tasks if task['payload'].get('_private', {}).get('chat_media')]

    def tasks(self, user_id=None):
        with self.db() as db:
            rows = (db.execute("SELECT * FROM tasks ORDER BY created_at DESC LIMIT 100").fetchall()
                    if user_id is None else db.execute(
                        "SELECT * FROM tasks WHERE user_id=? ORDER BY created_at DESC LIMIT 100",
                        (int(user_id),)).fetchall())
        return [dict(row) | {"payload": self._task_payload(row["payload"])} for row in rows]

    def task(self, ident, user_id, administrator=False):
        with self.db() as db:
            row = db.execute("SELECT * FROM tasks WHERE id=?", (ident,)).fetchone()
        if not row or (row["user_id"] != int(user_id) and not administrator):
            return None
        return dict(row) | {"payload": self._task_payload(row["payload"])}

    def record_upload(self, ident, user_id, name, path, mime, size):
        with self.db() as db:
            db.execute("INSERT INTO uploads VALUES (?,?,?,?,?,?,?)", (
                ident, int(user_id), name, str(path), mime, int(size), stamp()))

    def upload(self, ident, user_id):
        with self.db() as db:
            row = db.execute("SELECT * FROM uploads WHERE id=? AND user_id=?",
                             (ident, int(user_id))).fetchone()
        return dict(row) if row else None

    def content_listing(self, user_id=None, limit=200):
        return self.content_page(user_id, limit=limit)['items']

    def content_page(self, user_id=None, *, kind='', query='', limit=50, offset=0):
        """Globally paginated metadata, without reading any archived body/file."""
        if (type(limit) is not int or not 1 <= limit <= 200 or type(offset) is not int or offset < 0
                or kind not in {'', 'text', 'image', 'speech', 'music', 'video', 'audio', 'tts', 'asr'}
                or not isinstance(query, str) or len(query) > 100):
            raise ValueError('invalid_content_filter')
        source = """SELECT id,user_id,title,model,created_at,updated_at,deleted_at,'conversation' category,'text' type,
            CASE WHEN active_request_id IS NULL THEN 1 ELSE 0 END can_delete FROM conversations
          UNION ALL SELECT id,user_id,coalesce(json_extract(payload,'$.title'),json_extract(payload,'$.workflow'),'生成内容'),
            model,created_at,created_at,NULL,'content',kind,
            CASE WHEN json_extract(payload,'$.completion.status') IN ('running','unknown') THEN 0 ELSE 1 END
            FROM content WHERE json_extract(payload,'$.conversation_id') IS NULL
          UNION ALL SELECT id,user_id,name,'',created_at,created_at,NULL,'upload',substr(mime,1,instr(mime,'/')-1),1 FROM uploads"""
        conditions, params = [], []
        if user_id is not None:
            conditions.append('user_id=?'); params.append(int(user_id))
        if kind:
            conditions.append("type IN ('speech','tts','asr','audio')" if kind == 'speech' else 'type=?')
            if kind != 'speech':
                params.append(kind)
        if query.strip():
            conditions.append("instr(lower(title || ' ' || model || ' ' || id),lower(?))>0")
            params.append(query.strip())
        filtered = 'SELECT * FROM (' + source + ')' + (' WHERE ' + ' AND '.join(conditions) if conditions else '')
        with self.db() as db:
            total = db.execute('SELECT count(*) FROM (' + filtered + ')', params).fetchone()[0]
            rows = db.execute(filtered + ' ORDER BY updated_at DESC,id DESC LIMIT ? OFFSET ?', params + [limit, offset]).fetchall()
        return {'items': [dict(row) | {'can_delete': bool(row['can_delete'])} for row in rows],
                'total': total, 'offset': offset, 'limit': limit}

    def upload_in_use(self, ident, user_id, *, active_only=False, db=None):
        if db is None:
            with self.db() as connection:
                return self.upload_in_use(ident, user_id, active_only=active_only, db=connection)
        rows = db.execute('SELECT payload FROM tasks WHERE user_id=?', (int(user_id),)).fetchall()
        for row in rows:
            payload = self._task_payload(row['payload'])
            if active_only and payload.get('status') in {'completed', 'failed', 'cancelled'}:
                continue
            if ident in json.dumps(payload.get('inputs', {})):
                return True
        return False

    def delete_content(self, ident, user_id, category='content'):
        """Caller checks active native jobs first. Keep only tombstones/ledger."""
        user_id = int(user_id)
        removed = 0
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            if category == 'upload':
                row = db.execute('SELECT * FROM uploads WHERE id=? AND user_id=?', (ident, user_id)).fetchone()
                if not row:
                    raise ValueError('content_not_found')
                if self.upload_in_use(ident, user_id):
                    raise ValueError('upload_in_use')
                path = Path(row['path'])
                if path.resolve() != path or not path.is_relative_to(self.files.root):
                    raise ValueError('unsafe_content_file')
                removed += path.stat().st_size if path.is_file() else 0
                path.unlink(missing_ok=True)
                db.execute('DELETE FROM uploads WHERE id=?', (ident,))
                return removed
            if category == 'conversation':
                conversation = db.execute('SELECT * FROM conversations WHERE id=? AND user_id=?', (ident, user_id)).fetchone()
                if not conversation:
                    raise ValueError('content_not_found')
                if conversation['active_request_id']:
                    raise ValueError('content_busy')
                tasks = self.conversation_media_tasks(db, ident, user_id)
                task_ids = json.dumps([task['id'] for task in tasks])
                records = db.execute("""SELECT * FROM content WHERE user_id=? AND
                    (json_extract(payload,'$.conversation_id')=? OR id IN (SELECT value FROM json_each(?)))""",
                    (user_id, ident, task_ids)).fetchall()
            else:
                records = db.execute('SELECT * FROM content WHERE id=? AND user_id=?', (ident, user_id)).fetchall()
                if not records:
                    raise ValueError('content_not_found')
                if json.loads(records[0]['payload']).get('conversation_id'):
                    raise ValueError('delete_conversation_instead')
                task = db.execute('SELECT * FROM tasks WHERE id=? AND user_id=?', (ident, user_id)).fetchone()
                tasks = [dict(task) | {'payload': self._task_payload(task['payload'])}] if task else []
            for row in records:
                status = json.loads(row['payload']).get('completion', {}).get('status')
                if status in {'running', 'unknown'}:
                    raise ValueError('content_busy')
            if any(task['payload'].get('status') not in {'completed', 'failed', 'cancelled'} for task in tasks):
                raise ValueError('content_busy')
            for row in records:
                removed += self.files.remove(user_id, row['kind'], 'requests', row['id'])
                db.execute('INSERT OR IGNORE INTO content_tombstones VALUES (?,?,?,?)',
                           (row['id'], user_id, row['kind'], stamp()))
                db.execute('DELETE FROM content WHERE id=?', (row['id'],))
            for task in tasks:
                task_id, kind = task['id'], task['payload']['type']
                removed += self.files.remove(user_id, kind, 'tasks', task_id)
                db.execute('INSERT OR IGNORE INTO content_tombstones VALUES (?,?,?,?)',
                           (task_id, user_id, kind, stamp()))
                db.execute('DELETE FROM tasks WHERE id=?', (task_id,))
                db.execute('UPDATE operations SET response=? WHERE id=?', (json.dumps({
                    'error': {'code': 'content_deleted', 'message': '此任务内容已删除，不会重复生成'}, '_http_status': 410}), task_id))
            if category == 'conversation':
                for task in tasks:
                    payload = task['payload']
                    if payload.get('workflow') != 'ltx25.i2v':
                        continue
                    asset = payload.get('inputs', {}).get('first_frame_id')
                    upload = db.execute('SELECT path FROM uploads WHERE id=? AND user_id=?', (asset, user_id)).fetchone()
                    if upload and not self.upload_in_use(asset, user_id, db=db):
                        path = self.files.path(user_id, 'image', 'uploads', asset, suffix='')
                        if path == Path(upload['path']):
                            removed += path.stat().st_size if path.is_file() else 0
                            path.unlink(missing_ok=True)
                            db.execute('DELETE FROM uploads WHERE id=? AND user_id=?', (asset, user_id))
                from .chat_speech import clip_path
                clips = db.execute('SELECT id FROM conversation_speech WHERE conversation_id=? AND user_id=?', (ident, user_id)).fetchall()
                for clip in clips:
                    path = clip_path(self, user_id, ident, clip['id'])
                    removed += path.stat().st_size if path.is_file() else 0
                    path.unlink(missing_ok=True)
                db.execute('DELETE FROM conversation_speech_requests WHERE conversation_id=? AND user_id=?', (ident, user_id))
                db.execute('DELETE FROM conversation_speech WHERE conversation_id=? AND user_id=?', (ident, user_id))
                removed += self.files.remove(user_id, 'text', 'conversations', ident + '-compaction')
                removed += self.files.remove(user_id, 'text', 'conversations', ident)
                db.execute('DELETE FROM conversation_personas WHERE conversation_id=? AND user_id=?', (ident, user_id))
                db.execute('DELETE FROM conversations WHERE id=?', (ident,))
        return removed

    def prune_transients(self, now=None):
        """Only expired sessions and abandoned 24h reference uploads, never works."""
        now = time.time() if now is None else now
        removed = 0
        with self.db() as db:
            db.execute('DELETE FROM sessions WHERE expires<?', (now,))
            rows = db.execute('SELECT * FROM uploads').fetchall()
            for row in rows:
                created = datetime.fromisoformat(row['created_at']).timestamp()
                if created > now - 86400 or self.upload_in_use(row['id'], row['user_id']):
                    continue
                path = Path(row['path'])
                if path.resolve() != path or not path.is_relative_to(self.files.root):
                    continue
                removed += path.stat().st_size if path.is_file() else 0
                path.unlink(missing_ok=True)
                db.execute('DELETE FROM uploads WHERE id=?', (row['id'],))
        return removed

    def create_invitation(self, creator_id, label, expires_at):
        from uuid import uuid4
        ident, code = str(uuid4()), 'DS-' + secrets.token_urlsafe(24)
        with self.db() as db:
            db.execute('INSERT INTO invitations VALUES (?,?,?,?,?,?,?,?,?,?)',
                (ident, digest(code), code[:6] + '…' + code[-4:], label, int(creator_id), stamp(), expires_at, 'unused', None, None))
        return code, ident

    def invitations(self):
        with self.db() as db:
            rows = db.execute('SELECT id,masked_code,label,creator_id,created_at,expires_at,status,username,user_id '
                              'FROM invitations ORDER BY created_at DESC LIMIT 100').fetchall()
        return [dict(row) | {'status': 'expired' if row['status'] == 'unused' and row['expires_at'] < time.time() else row['status']} for row in rows]

    def claim_invitation(self, code, username):
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM invitations WHERE code_hash=?', (digest(code),)).fetchone()
            if not row or row['status'] != 'unused' or row['expires_at'] <= time.time():
                raise ValueError('invalid_invitation')
            db.execute("UPDATE invitations SET status='pending',username=? WHERE id=?", (username, row['id']))
        return dict(row)

    def finish_invitation(self, ident, user_id=None, *, rejected=False):
        with self.db() as db:
            db.execute("UPDATE invitations SET status=?,user_id=?,username=CASE WHEN ? THEN NULL ELSE username END "
                       "WHERE id=? AND status='pending'", ('unused' if rejected else 'used', user_id, int(rejected), ident))

    def revoke_invitation(self, ident):
        with self.db() as db:
            return db.execute("UPDATE invitations SET status='revoked' WHERE id=? AND status='unused'", (ident,)).rowcount == 1
