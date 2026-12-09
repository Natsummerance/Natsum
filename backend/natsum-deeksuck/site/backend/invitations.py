"""One-use invitations backed by Native accounts, never a second password store."""
import asyncio
import json
import time
from uuid import UUID

import httpx
from fastapi import Request

from .core import CoreError, unpack
from .user_files import private_json

SCOPES = ['user:read', 'user:write']
TOKEN_CONTEXT = {'scopes': SCOPES, 'expires_at': 0}


def credentials(data):
    username, password = data.get('username'), data.get('password')
    if (not isinstance(username, str) or not 1 <= len(username.strip()) <= 20
            or any(char.isspace() or ord(char) < 32 for char in username.strip())
            or not isinstance(password, str) or not 8 <= len(password) <= 128):
        raise CoreError('用户名为 1–20 字且不能含空白，密码为 8–128 字符', 422, 'invalid_member')
    if set(data) - {'username', 'password', 'invitation_code'}:
        raise CoreError('注册参数不正确', 422, 'invalid_registration')
    return username.strip(), password


def register_invitations(app, gateway):
    from .server import body
    path = gateway.state / 'secrets/registration-credential.json'
    provision_lock = asyncio.Lock()

    async def ensure_credential(session, request):
        async with provision_lock:
            if path.is_file():
                return
            if gateway.store.setting('registration_provision_pending', False):
                raise CoreError('注册服务凭证创建结果待核对，请在管理后台核对，勿重复创建', 409, 'registration_provision_unknown')
            # Setup is private and performed once during installation. Creating
            # invitations requires only the already verified admin session/CSRF.
            raise CoreError('注册服务尚未初始化，请联系管理员处理本机服务', 503, 'registration_not_ready')

    async def registration_call(method, endpoint, *, payload=None):
        # A fixed route/field allowlist is narrower than upstream user:write.
        if not path.is_file():
            raise CoreError('邀请码注册尚未启用，请联系管理员', 503, 'registration_not_ready')
        if (method, endpoint) not in {('GET', '/api/user/'), ('POST', '/api/user/')}:
            raise RuntimeError('Unsupported registration operation')
        if payload and (set(payload) != {'username', 'password', 'display_name', 'role'} or payload['role'] != 1):
            raise RuntimeError('Registration can create ordinary members only')
        secret = json.loads(path.read_text())['token']
        response = await gateway.core.client.request(method, endpoint, json=payload,
            params={'p': 1, 'page_size': 100} if method == 'GET' else None,
            headers={'Authorization': 'Bearer ' + secret, 'Cookie': '', 'Accept': 'application/json'})
        return unpack(response)

    @app.get('/api/admin/invitations')
    async def listing(request: Request):
        await gateway.member(request, admin=True)
        return {'items': gateway.store.invitations(), 'registration_ready': path.is_file(), 'default_expiry_days': 7}

    @app.post('/api/admin/invitations')
    async def create(request: Request):
        session, user = await gateway.member(request, admin=True)
        data = await body(request)
        count, days, label = data.get('count', 1), data.get('expires_days', 7), data.get('label', '')
        if (type(count) is not int or not 1 <= count <= 5 or type(days) is not int or not 1 <= days <= 30
                or not isinstance(label, str) or len(label) > 50 or set(data) - {'count', 'expires_days', 'label'}):
            raise CoreError('每次可创建 1–5 个邀请码，有效期 1–30 天，备注最多 50 字', 422, 'invalid_invitation_settings')
        await ensure_credential(session, request)
        async with gateway.member_lock:
            rows = gateway.core.items(await registration_call('GET', '/api/user/'))
            maximum = gateway.store.setting('settings', {}).get('max_members', 20)
            if sum(int(row.get('role', 1)) < 10 for row in rows) >= maximum:
                raise CoreError('已达到成员上限，请先整理成员', 409, 'member_limit')
            if sum(row['status'] == 'unused' for row in gateway.store.invitations()) + count > 20:
                raise CoreError('待使用的邀请码最多 20 个，请先撤销旧邀请码', 409, 'invitation_limit')
            expires = time.time() + days * 86400
            issued = []
            for _ in range(count):
                code, ident = gateway.store.create_invitation(user['id'], label.strip(), expires)
                issued.append({'id': ident, 'code': code, 'expires_at': expires})
        return {'items': issued}

    @app.delete('/api/admin/invitations/{ident}')
    async def revoke(ident: str, request: Request):
        await gateway.member(request, admin=True)
        try:
            ident = str(UUID(ident))
        except ValueError:
            raise CoreError('邀请码不存在', 404, 'invitation_not_found') from None
        async with gateway.member_lock:
            if not gateway.store.revoke_invitation(ident):
                raise CoreError('邀请码已使用、失效或正在核对，不能重复撤销', 409, 'invitation_not_unused')
        return {'success': True}

    @app.post('/api/admin/invitations/{ident}/reconcile')
    async def reconcile(ident: str, request: Request):
        session, _user = await gateway.member(request, admin=True)
        async with gateway.member_lock:
            invitation = next((row for row in gateway.store.invitations() if row['id'] == ident), None)
            if not invitation or invitation['status'] != 'pending':
                raise CoreError('没有需要核对的注册记录', 409, 'invitation_not_pending')
            rows = gateway.core.items(await gateway.core.call('GET', '/api/user/', session,
                params={'p': 1, 'page_size': 100}))
            found = [row for row in rows if row.get('username') == invitation['username'] and int(row.get('role', 1)) == 1]
            if len(found) != 1:
                raise CoreError('账号尚未确认，邀请码继续保留为待核对，不会重复创建账号', 409, 'registration_unknown')
            gateway.store.finish_invitation(ident, int(found[0]['id']))
        return {'success': True, 'username': invitation['username']}

    @app.post('/api/register')
    async def register(request: Request):
        data = await body(request)
        username, password = credentials(data)
        code = data.get('invitation_code')
        if not isinstance(code, str) or not 10 <= len(code.strip()) <= 80:
            raise CoreError('请填写有效的邀请码', 422, 'invalid_invitation')
        peer = request.client.host if request.client else 'unknown'
        import os
        if os.getenv('DEEKSUCK_TRUST_CLOUDFLARE') == '1' and peer in {'127.0.0.1', '::1'}:
            peer = request.headers.get('cf-connecting-ip') or peer
        now = time.monotonic()
        gateway.registration_attempts = {key: [at for at in value if at > now - 300]
            for key, value in getattr(gateway, 'registration_attempts', {}).items() if value and value[-1] > now - 300}
        attempts = gateway.registration_attempts
        if (peer not in attempts and len(attempts) >= 4096) or len(attempts.get(peer, [])) >= 5:
            raise CoreError('注册尝试次数过多，请五分钟后重试', 429, 'registration_rate_limited')
        attempts.setdefault(peer, []).append(now)
        # The same lock protects direct admin creation, registration and revoke.
        # Durable pending status prevents a second process restart reusing a code.
        async with gateway.member_lock:
            try:
                invitation = gateway.store.claim_invitation(code.strip(), username)
            except ValueError:
                raise CoreError('邀请码无效、已使用或已过期，请联系管理员', 409, 'invalid_invitation') from None
            sent, accepted = False, False
            try:
                current = gateway.core.items(await registration_call('GET', '/api/user/'))
                maximum = gateway.store.setting('settings', {}).get('max_members', 20)
                if sum(int(row.get('role', 1)) < 10 for row in current) >= maximum:
                    raise CoreError('已达到成员上限，请联系管理员', 409, 'member_limit')
                if any(row.get('username') == username for row in current):
                    raise CoreError('此用户名已被使用，请换一个', 409, 'username_exists')
                sent = True
                await registration_call('POST', '/api/user/', payload={
                    'username': username, 'display_name': username, 'password': password, 'role': 1})
                accepted = True
                after = gateway.core.items(await registration_call('GET', '/api/user/'))
                found = [row for row in after if row.get('username') == username and int(row.get('role', 1)) == 1]
                if len(found) != 1:
                    raise CoreError('注册结果待核对，请联系管理员，勿重复提交', 409, 'registration_unknown')
                gateway.store.finish_invitation(invitation['id'], int(found[0]['id']))
            except CoreError as error:
                if not sent or (not accepted and error.status < 500 and error.code != 'registration_unknown'):
                    gateway.store.finish_invitation(invitation['id'], rejected=True)
                else:
                    raise CoreError('注册结果待核对，请尝试登录或联系管理员，勿重复提交', 409, 'registration_unknown') from None
                raise
            except httpx.HTTPError:
                if not sent:
                    gateway.store.finish_invitation(invitation['id'], rejected=True)
                raise CoreError('注册服务暂未确认结果，请联系管理员，勿重复提交', 409, 'registration_unknown') from None
        # No auto-login retry and no automatic credits; ordinary login is separate.
        return {'success': True, 'username': username, 'message': '注册成功，请登录；Credits 由管理员发放'}
