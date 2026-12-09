"""Request-scoped native model access using an associated DeekSuck session."""
from urllib.parse import urlsplit
from deeksuck_auth import SITE_COOKIE, AuthError
from omlx import OmlxBridge, ModelError


class DeekSuckModels(OmlxBridge):
    def __init__(self, account, token):
        super().__init__(account.port, '', '', '')
        self.account, self.token = account, token

    def _session(self):
        row = self.account._get(self.token)
        if not row:
            raise ModelError(401, 'account_required', '请先登录 DeekSuck 账号')
        return row

    def models(self):
        row = self._session()
        try:
            result, _ = self.account._request('GET', '/api/harness/models', site_cookie=row['site_cookie'], csrf=row['csrf'])
        except AuthError as error:
            raise ModelError(error.status, error.code, error.message) from error
        rows = result.get('models')
        if not isinstance(rows, list):
            raise ModelError(502, 'invalid_models', 'DeekSuck 模型目录无效')
        return [dict(item, provider='DeekSuck', service='deeksuck') for item in rows
                if isinstance(item, dict) and isinstance(item.get('id'), str)
                and isinstance(item.get('efforts'), list)]

    def endpoint(self, active=None):
        if active is not None and hasattr(active, 'service_endpoint'):
            return active.service_endpoint
        target = dict(self.account.target())
        target['prefix'] += '/api/harness'
        return target

    def _headers(self, active=None):
        if active is not None and hasattr(active, 'service_headers'):
            return active.service_headers
        row = self._session()
        target = self.account.target()
        origin = urlsplit(target['url'])
        return {'Content-Type': 'application/json', 'Accept': 'application/json',
                'Cookie': SITE_COOKIE + '=' + row['site_cookie'], 'X-CSRF-Token': row['csrf'],
                'Origin': origin.scheme + '://' + origin.netloc}
