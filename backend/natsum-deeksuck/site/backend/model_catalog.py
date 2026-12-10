"""Synchronize discovered local models with the native billing and routing core."""
import asyncio
import math
import time

import httpx

from .core import CoreError, unpack
from .media_plugin import media_bindings


RATES = [(5, 20), (10, 40), (25, 50), (30, 60), (40, 80), (50, 100)]
MEDIA_RATES = {'image': 10, 'video': 10, 'music': 1, 'tts': 0.1, 'asr': 0.01}


def price_tier(size):
    if type(size) not in (float, int) or not math.isfinite(size) or size <= 0:
        return None
    if size < 27:
        return 0
    if size == 27:
        return 1
    if size < 60:
        return 2
    if size < 120:
        return 3
    return 4 if size <= 250 else 5


def proposed(model):
    size = model.get('parameters_b')
    tier = price_tier(size)
    value = {'id': model['model_id'], 'model_id': model['model_id'], 'name': model['name'],
             'type': 'text', 'unit': 'million_tokens', 'parameters_b': size,
             'automatic': True, 'configured': False, 'tier': tier}
    incoming, outgoing = RATES[tier] if tier is not None else (None, None)
    return {**value, 'input_credits_per_million': incoming, 'output_credits_per_million': outgoing}


def media_default(ident, binding):
    kind = binding['type']
    return {'id': ident, 'model_id': ident, 'name': binding['name'], 'type': kind,
            'provider': binding['provider'], 'workflow': binding['workflow'],
            'unit': 'image' if kind == 'image' else 'second', 'credits_per_unit': MEDIA_RATES[kind],
            'configured': False}


def pricing_by_id(gateway):
    return {r.get('model_id') or r.get('id'): r for r in gateway.store.setting('pricing', {}).get('items', [])}


def current_price(candidate, saved):
    return bool(saved and saved.get('configured') and saved.get('version')
                and saved.get('automatic') is True and saved.get('tier') == candidate.get('tier')
                and saved.get('input_credits_per_million') == candidate.get('input_credits_per_million')
                and saved.get('output_credits_per_million') == candidate.get('output_credits_per_million'))


class ModelCatalogSync:
    def __init__(self, gateway):
        self.gateway = gateway
        self.key_path = gateway.state / 'secrets/model-sync-secret'
        self.lock = asyncio.Lock()
        self.last_attempt = {}
        self.last_verified = {}

    @property
    def enabled(self):
        return self.key_path.is_file()

    async def sync(self, models):
        if not self.enabled:
            return
        text = {m['model_id']: proposed(m) for m in models if m['type'] == 'text' and m.get('routable', True)}
        text = {ident: row for ident, row in text.items() if row['tier'] is not None}
        async with self.lock:
            gateway = self.gateway
            previous = pricing_by_id(gateway)
            media = {ident: media_default(ident, binding) for ident, binding in media_bindings().items()
                     if not previous.get(ident, {}).get('configured')}
            for group, candidates in (('text', text), ('media', media)):
                if await self.sync_group(group, candidates, previous):
                    old = gateway.store.setting('pricing', {})
                    gateway.store.set_setting('pricing', {**old, 'items': list(previous.values()), 'configured': True,
                                                          'unit': 'Credits', 'credit_quota_units': 1000})

    async def sync_group(self, group, candidates, previous):
        rows = [{'name': ident, 'kind': row['type'], **({'tier': row['tier']} if group == 'text' else {})}
                for ident, row in sorted(candidates.items())]
        signature = tuple((r['name'], r.get('tier')) for r in rows)
        now = time.monotonic()
        verified, verified_at = self.last_verified.get(group, (None, 0))
        attempted, attempted_at = self.last_attempt.get(group, (None, 0))
        if (not rows or (verified == signature and now - verified_at < 300)
                or (attempted == signature and now - attempted_at < 10)):
            return False
        self.last_attempt[group] = (signature, now)
        try:
            key = self.key_path.read_text().strip()
            response = await self.gateway.core.client.post('/internal/deeksuck/model-catalog',
                headers={'Authorization': 'Bearer ' + key}, json={'items': rows}, timeout=8)
            versions = unpack(response).get('versions', {})
            if set(versions) != set(candidates) or not all(
                    isinstance(v, str) and len(v) == 64 for v in versions.values()):
                return False
        except (CoreError, httpx.HTTPError, OSError, ValueError, AttributeError):
            return False
        for ident, row in candidates.items():
            previous[ident] = {**row, 'configured': True, 'version': versions[ident]}
        self.last_verified[group] = (signature, time.monotonic())
        return True

    async def maintain(self):
        while True:
            try:
                await self.gateway.models()
            except (CoreError, OSError, ValueError):
                pass
            await asyncio.sleep(8)


def price_list(gateway, models):
    saved = pricing_by_id(gateway)
    rows = []
    for model in models:
        if model['type'] != 'text':
            if model['type'] in MEDIA_RATES and not model.get('routable', True):
                rows.append({'id': model['model_id'], 'model_id': model['model_id'], 'name': model['name'],
                             'type': model['type'], 'unit': 'image' if model['type'] == 'image' else 'second',
                             'credits_per_unit': MEDIA_RATES[model['type']], 'configured': False,
                             'route_unavailable': True})
            continue
        auto = proposed(model)
        if gateway.catalog_sync.enabled:
            stored = saved.get(model['model_id'])
            if current_price(auto, stored):
                auto = {**auto, 'configured': True, 'version': stored['version']}
        else:
            auto = {**auto, **saved.get(model['model_id'], {})}
        rows.append(auto)
    for ident, binding in media_bindings().items():
        rows.append({**media_default(ident, binding), **saved.get(ident, {})})
    return {'items': rows, 'configured': any(row['configured'] for row in rows), 'unit': 'Credits',
            'credit_quota_units': 1000}
