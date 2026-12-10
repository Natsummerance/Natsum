"""Reviewable RC47 task plugin. Wallet accounting remains entirely in New API.

This module does not install anything at import time. Bootstrap must explicitly
call initialize_media_plugin, with an independently provisioned channel secret.
The plugin talks only to the BFF's loopback capability bridge, never member paths.

Native 1.0.1 usage contract (all wire fields are fractional count quantities):
  count                  = raw output count
  duration_1024s         = raw measured seconds / 1024
  width_128px            = raw pixel width / 128
  height_128px           = raw pixel height / 128
  frames_8192            = raw frame count / 8192
  characters_131072      = raw character count / 131072
Every declared raw maximum normalizes to <=128. Unit labels state each block's
physical quantity; pricing multiplies the same power of two back before billing.
No dimensions become tokens, no facts become wallet amounts, and BFF/adapter
receipts retain raw quantities. Native settlement receives normalized measured
facts, not a JavaScript-calculated quota.

Signed usage is BFF-only ASCII JSON carried as an unpadded base64url string.
HMAC-SHA256(domain + that exact string) uses the independent channel secret.
It binds model/request UUID/raw reservation/120-second expiry. extractUsage has
no fetcher in RC47, so it verifies locally; only buildSubmitRequest reads and
binds admission. Poll/completion does not recheck an expired submission token.
"""
from copy import deepcopy
import base64
import hashlib
import hmac
from importlib import import_module
import json
import math
import re
import time
from urllib.parse import urlsplit
from uuid import UUID

from .core import CoreError

PLUGIN_KEY = 'deeksuck-local-media'
PLUGIN_VERSION = '1.0.3'
NATIVE_PREFIX = '/deeksuck-media/v1/jobs'
BRIDGE_PREFIX = '/internal/media-plugin'
FACT_LIMITS = {'count': 8, 'seconds': 86400, 'width': 16384, 'height': 16384,
               'frames': 1000000, 'characters': 10000000}
SIGNED_USAGE_TTL = 120
SIGNED_USAGE_DOMAIN = 'deeksuck-media-usage-v1.'
# RC47 caps count facts at 128 and second facts at 3600. Count permits
# fractions. These explicitly labelled quantity blocks preserve raw facts;
# powers of two make normalization and price reconstruction binary-exact.
NATIVE_FACTS = {
    'count': {'raw': 'count', 'scale': 1, 'en': 'outputs', 'zh': '个产物'},
    'duration_1024s': {'raw': 'seconds', 'scale': 1024, 'en': '1024 seconds', 'zh': '1024 秒'},
    'width_128px': {'raw': 'width', 'scale': 128, 'en': '128 pixels of width', 'zh': '128 像素宽度'},
    'height_128px': {'raw': 'height', 'scale': 128, 'en': '128 pixels of height', 'zh': '128 像素高度'},
    'frames_8192': {'raw': 'frames', 'scale': 8192, 'en': '8192 frames', 'zh': '8192 帧'},
    'characters_131072': {'raw': 'characters', 'scale': 131072, 'en': '131072 characters', 'zh': '131072 字符'},
}


def bounded_raw_usage(value):
    if not isinstance(value, dict) or set(value) != set(FACT_LIMITS):
        raise ValueError('Expected the exact bounded raw usage fields')
    result = {}
    for name, maximum in FACT_LIMITS.items():
        number = value[name]
        if (isinstance(number, bool) or not isinstance(number, (int, float)) or not math.isfinite(number)
                or not 0 <= number <= maximum or name != 'seconds' and int(number) != number):
            raise ValueError('Invalid bounded raw usage fact')
        result[name] = number
    return result


def native_usage_facts(raw):
    """Actual/reserved raw quantities -> accurately labelled RC47 count blocks."""
    raw = bounded_raw_usage(raw)
    return {name: raw[spec['raw']] / spec['scale'] for name, spec in NATIVE_FACTS.items()}


def sign_usage(secret, model, request_id, reserved_usage, *, now=None, ttl=SIGNED_USAGE_TTL):
    """BFF-only admission facts. Never accept this envelope from API clients.

    HMAC covers domain + the exact ASCII base64url payload string. JavaScript
    verifies that string before decoding; it never reserializes signed JSON.
    Payload: {model,request_id,expires_at,reserved_usage:<unscaled raw facts>}.
    """
    if not isinstance(secret, str) or len(secret) < 32:
        raise ValueError('An independent strong media channel secret is required')
    if model not in media_bindings() or not isinstance(request_id, str) or str(UUID(request_id)) != request_id:
        raise ValueError('Expected an allowlisted model and canonical request UUID')
    if type(ttl) is not int or not 1 <= ttl <= SIGNED_USAGE_TTL:
        raise ValueError('Signed usage lifetime must be between 1 and 120 seconds')
    issued = int(time.time()) if now is None else now
    if type(issued) is not int or issued < 0:
        raise ValueError('Expected integer Unix seconds')
    body = {'model': model, 'request_id': request_id, 'expires_at': issued + ttl,
            'reserved_usage': bounded_raw_usage(reserved_usage)}
    encoded = json.dumps(body, ensure_ascii=True, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('ascii')
    payload = base64.urlsafe_b64encode(encoded).decode('ascii').rstrip('=')
    signature = hmac.new(secret.encode(), (SIGNED_USAGE_DOMAIN + payload).encode('ascii'), hashlib.sha256).hexdigest()
    return {'payload': payload, 'signature': signature}


def media_model_id(provider, workflow):
    return f'deeksuck-media/{provider}/{workflow}'

LTX_CHANNEL_BINDING = {'model': media_model_id('comfy-video', 'ltx25.generate'),
                       'provider': 'comfy-video', 'workflow': 'ltx25.generate', 'name': 'LTX 2.5', 'type': 'video'}
CHANNEL_ADDITIONS = {media_model_id('ace', 'ace.generate'),
                     media_model_id('comfy-video', 'ltx25.generate'), media_model_id('comfy-video', 'ltx25.i2v')}


def media_bindings():
    """Fixed, source-owned routes; reading schema metadata performs no inference."""
    prefix = __package__.rsplit('.', 1)[0] + '.' if '.' in __package__ else ''
    PROVIDERS = import_module(prefix + 'adapter.providers').PROVIDERS
    result = {}
    for provider in PROVIDERS:
        if not provider.supported:
            continue
        for workflow, schema in provider.workflows.items():
            ident = media_model_id(provider.id, workflow)
            result[ident] = {'model': ident, 'provider': provider.id, 'workflow': workflow,
                            'name': provider.title, 'type': provider.kind, 'schema': schema}
    return result


def public_bindings():
    return [{key: value for key, value in binding.items() if key != 'schema'}
            for binding in media_bindings().values()]


def channel_secret(gateway):
    path = gateway.state / 'secrets/media-channel-secret'
    try:
        secret = path.read_text().strip()
    except OSError:
        raise CoreError('媒体任务通道尚未初始化', 503, 'media_channel_not_initialized') from None
    if len(secret) < 32 or '\n' in secret or '\r' in secret:
        raise CoreError('媒体任务通道配置不正确', 503, 'media_channel_not_initialized')
    return secret


_SOURCE = r'''// DeekSuck native task plugin for New API RC47 (AGPLv3 / NOTICE).
// No quotas are returned by JavaScript: only bounded measured usage facts.
// A process crash between admission and native persistence is NOT exactly-once.
const BINDINGS = __BINDINGS__;
const LIMITS = __LIMITS__;
const NATIVE_FACTS = __NATIVE_FACTS__;
const SIGNED_USAGE_TTL = __SIGNED_USAGE_TTL__;
const SIGNED_USAGE_DOMAIN = __SIGNED_USAGE_DOMAIN__;
const MODELS = Object.keys(BINDINGS);
const FACTS = Object.keys(LIMITS);
const KEY = "deeksuck-local-media";
const PREFIX = "/internal/media-plugin";
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const ARTIFACT = /^[A-Za-z0-9][A-Za-z0-9._~-]{0,127}$/;
const USAGE = {};
for (const field of Object.keys(NATIVE_FACTS)) {
  const spec = NATIVE_FACTS[field];
  USAGE[field] = {type:"number",unit:"count",unitLabel:{en:spec.en,zh:spec.zh},
    description:{en:"Measured " + spec.raw + " divided by " + spec.scale,zh:"实际测量 " + spec.raw + " ÷ " + spec.scale}};
}

export const meta = {
  apiVersion:1,key:KEY,name:"DeekSuck Local Media",version:__VERSION__,
  author:{name:"DeekSuck"},description:{en:"Fixed local media workflows",zh:"本机固定媒体工作流"},
  models:MODELS,fetchMode:"per_task",usageSchema:USAGE,
  usageExamples:[{label:"1 image at 1024 x 1024 pixels",facts:{count:1,duration_1024s:0,width_128px:8,height_128px:8,frames_8192:0,characters_131072:0}},
    {label:"60 seconds of audio",facts:{count:1,duration_1024s:0.05859375,width_128px:0,height_128px:0,frames_8192:0,characters_131072:0}}],
  routes:[
    {method:"POST",path:"/deeksuck-media/v1/jobs",type:"submit",models:MODELS,decode:"createJob",render:"jobCreated"},
    {method:"GET",path:"/deeksuck-media/v1/jobs/:task_id",type:"query",render:"jobStatus"}
  ]
};
function validated(body) {
  if (!body || typeof body !== "object" || Array.isArray(body)) throw new Error("JSON object required");
  for (const key of Object.keys(body)) if (!["model","request_id","admission_token","signed_usage"].includes(key)) throw new Error("Unsupported field");
  if (!BINDINGS[body.model] || !UUID.test(body.request_id) || typeof body.admission_token !== "string" || !/^[A-Za-z0-9_-]{40,128}$/.test(body.admission_token)) throw new Error("Invalid media admission capability");
  if (!body.signed_usage || typeof body.signed_usage !== "object" || Array.isArray(body.signed_usage)) throw new Error("Signed usage is required");
  return {model:body.model,request_id:body.request_id,admission_token:body.admission_token,signed_usage:body.signed_usage};
}
function facts(value) {
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("Measured usage is unavailable");
  if (Object.keys(value).length !== FACTS.length || Object.keys(value).some(key=>!FACTS.includes(key))) throw new Error("Unexpected usage field");
  const out = {};
  for (const key of FACTS) {
    const n = value[key];
    if (typeof n !== "number" || !Number.isFinite(n) || n < 0 || n > LIMITS[key] || (key !== "seconds" && !Number.isInteger(n))) throw new Error("Invalid measured usage");
    out[key] = n;
  }
  return out;
}
function wireFacts(raw) {
  raw = facts(raw);
  const out = {};
  for (const field of Object.keys(NATIVE_FACTS)) {
    const spec = NATIVE_FACTS[field];
    out[field] = raw[spec.raw] / spec.scale;
  }
  return out;
}
function equalSignature(first, second) {
  let different = first.length ^ second.length;
  for (let i=0;i<64;i++) different |= (first.charCodeAt(i) || 0) ^ (second.charCodeAt(i) || 0);
  return different === 0;
}
function verifiedUsage(ctx, request) {
  if (!ctx.apiKey) throw new Error("Channel credential unavailable");
  if (ctx.model && ctx.model !== request.model) throw new Error("Signed model mismatch");
  const signed = request.signed_usage;
  if (Object.keys(signed).length !== 2 || typeof signed.payload !== "string" || !/^[A-Za-z0-9_-]{1,4096}$/.test(signed.payload)
      || typeof signed.signature !== "string" || !/^[0-9a-f]{64}$/.test(signed.signature)) throw new Error("Invalid signed usage envelope");
  const expected = utils.hmacSHA256(SIGNED_USAGE_DOMAIN + signed.payload, ctx.apiKey);
  if (!equalSignature(signed.signature, expected)) throw new Error("Invalid usage signature");
  const decoded = JSON.parse(utils.base64URLDecode(signed.payload));
  if (!decoded || typeof decoded !== "object" || Array.isArray(decoded) || Object.keys(decoded).length !== 4
      || Object.keys(decoded).some(key=>!["model","request_id","expires_at","reserved_usage"].includes(key))) throw new Error("Invalid signed usage payload");
  if (decoded.model !== request.model || decoded.request_id !== request.request_id) throw new Error("Signed usage identity mismatch");
  const now = utils.unixNow();
  if (!Number.isSafeInteger(decoded.expires_at) || decoded.expires_at <= now || decoded.expires_at > now + SIGNED_USAGE_TTL) throw new Error("Usage signature expired");
  return facts(decoded.reserved_usage);
}
function auth(ctx) {if (!ctx.apiKey) throw new Error("Channel credential unavailable"); return {Authorization:"Bearer " + ctx.apiKey};}
export const native = {
  createJob(ctx) {
    if (!ctx.body || ctx.body.kind !== "json") throw new Error("JSON body required");
    const request = validated(ctx.body.value);
    return {kind:"submit",model:request.model,action:BINDINGS[request.model].type,requestBody:request};
  },
  jobCreated(ctx, task) {return {task_id:task.task_id,status:task.status,progress:task.progress};},
  jobStatus(ctx, task) {return {task_id:task.task_id,status:task.status,progress:task.progress,data:task.data,fail_reason:task.fail_reason || ""};}
};
export function extractUsage(ctx) {
  const request = validated(ctx.requestBody);
  // RC47 exposes crypto/time utilities here, but installs NO network fetcher.
  return wireFacts(verifiedUsage(ctx, request));
}
export function buildSubmitRequest(ctx) {
  const request = validated(ctx.requestBody);
  const signedFacts = verifiedUsage(ctx, request);
  if (!ctx.publicTaskId) throw new Error("Gateway task identity unavailable");
  // This hook has the fetcher. Bind the stable BFF admission to the host task
  // before pre-consumption and compare every raw fact with the signed values.
  const headers = auth(ctx); headers["X-Admission-Token"] = request.admission_token; headers["X-Public-Task-Id"] = ctx.publicTaskId;
  const response = utils.fetch({url:ctx.baseUrl + PREFIX + "/admissions/" + request.request_id,method:"GET",headers:headers});
  if (response.status !== 200 || !response.body || response.body.model !== request.model
      || response.body.request_id !== request.request_id) throw new Error("Media admission is unavailable");
  const admittedFacts = facts(response.body.reserved_usage);
  if (FACTS.some(field=>admittedFacts[field] !== signedFacts[field])) throw new Error("Admission facts mismatch");
  return {url:ctx.baseUrl + PREFIX + "/jobs",method:"POST",headers:Object.assign(auth(ctx),{"Content-Type":"application/json"}),
    body:{model:request.model,request_id:request.request_id,admission_token:request.admission_token,public_task_id:ctx.publicTaskId}};
}
export function parseSubmitResponse(ctx, response) {
  const body = response.body;
  if (!body || typeof body.task_id !== "string" || !body.task_id) throw new Error("Media bridge returned no durable job identity");
  return {taskId:body.task_id,taskData:body,state:{request_id:ctx.requestBody.request_id}};
}
export function buildQueryRequest(ctx) {
  if (!UUID.test(ctx.taskId)) throw new Error("Invalid bridge task identity");
  return {url:ctx.baseUrl + PREFIX + "/jobs/" + encodeURIComponent(ctx.taskId),method:"GET",headers:auth(ctx)};
}
export function parseTaskResult(ctx, body) {
  // RC47 treats even an HTTP 200 UNKNOWN as a failed poll and refunds after
  // its configured failure cutoff. Keep review as a recognized nonterminal
  // protocol state; the BFF separately displays it as unknown / 待核对.
  const review = function() {return {status:"IN_PROGRESS",reason:"Media result requires reconciliation"};};
  if (!body || typeof body !== "object") return review();
  const states = {queued:"QUEUED",running:"IN_PROGRESS",complete:"SUCCESS",failed:"FAILURE",cancelled:"FAILURE"};
  if (body.status === "pending_review" || !states[body.status] || body.billing_outcome === "unknown") return review();
  if (body.status === "complete") {try {facts(body.usage);} catch (_) {return review();}}
  if (["failed","cancelled"].includes(body.status) && !["none","definitive_failure"].includes(body.billing_outcome)) return review();
  const result = {status:states[body.status]};
  if (result.status === "FAILURE") result.reason = typeof body.error_code === "string" ? body.error_code : "Local task did not complete";
  if (body.status === "complete") result.progress = "100%";
  return result;
}
export function extractUsageOnComplete(ctx, result, body) {return wireFacts(body && body.usage);}
export function listArtifacts(task) {
  if (task.status !== "SUCCESS") return [];
  const artifacts = task.data && task.data.artifacts;
  if (!Array.isArray(artifacts) || artifacts.length > 8) throw new Error("Invalid media artifacts");
  return artifacts.map(function(item) {
    if (!item || !ARTIFACT.test(item.key) || !["image","audio","video","file"].includes(item.type)) throw new Error("Invalid media artifact");
    return {key:item.key,type:item.type,mimeType:String(item.mime_type || "application/octet-stream")};
  });
}
export function buildContentRequest(ctx) {
  if (!UUID.test(ctx.upstreamTaskId) || !ARTIFACT.test(ctx.artifactKey)) throw new Error("Invalid media artifact identity");
  return {url:ctx.baseUrl + PREFIX + "/jobs/" + ctx.upstreamTaskId + "/artifacts/" + encodeURIComponent(ctx.artifactKey),method:ctx.clientRequest.method,headers:auth(ctx)};
}
'''


def generate_media_plugin(version=PLUGIN_VERSION, *, retain_ltx=False):
    if not re.fullmatch(r'\d+\.\d+\.\d+(?:-[A-Za-z0-9.-]+)?', version):
        raise ValueError('A semantic plugin version is required')
    bindings = public_bindings()
    version_number = tuple(map(int, version.split('-', 1)[0].split('.')))
    if version_number < (1, 0, 2):
        bindings = [item for item in bindings if item['provider'] != 'ace']
    if version_number < (1, 0, 3):
        bindings = [item for item in bindings if item['provider'] != 'comfy-video']
    if retain_ltx and LTX_CHANNEL_BINDING['model'] not in {item['model'] for item in bindings}:
        bindings.append(LTX_CHANNEL_BINDING)
    table = {item['model']: item for item in bindings}
    source = (_SOURCE.replace('__BINDINGS__', json.dumps(table, ensure_ascii=False, separators=(',', ':')))
              .replace('__LIMITS__', json.dumps(FACT_LIMITS, separators=(',', ':')))
              .replace('__NATIVE_FACTS__', json.dumps(NATIVE_FACTS, ensure_ascii=False, separators=(',', ':')))
              .replace('__SIGNED_USAGE_TTL__', str(SIGNED_USAGE_TTL))
              .replace('__SIGNED_USAGE_DOMAIN__', json.dumps(SIGNED_USAGE_DOMAIN))
              .replace('__VERSION__', json.dumps(version)))
    return {'key': PLUGIN_KEY, 'version': version, 'source': source,
            'source_sha256': hashlib.sha256(source.encode()).hexdigest(), 'bindings': bindings,
            'usage_contract': {'signature_domain': SIGNED_USAGE_DOMAIN, 'signature_ttl_seconds': SIGNED_USAGE_TTL,
                               'raw_limits': dict(FACT_LIMITS), 'native_unit': 'count',
                               'native_fields': deepcopy(NATIVE_FACTS)}}


async def initialize_media_plugin(gateway, session, *, enabled=False, bridge_url='http://127.0.0.1:8800',
                                  secret=None, version=PLUGIN_VERSION, extend_channel=False):
    """Explicit bootstrap only. No task, member, key, price or global map is created.

    Reuses only the identically named exclusive type61 channel. Existing plugin
    source/version conflicts are left for review; force is never used.
    """
    parsed = urlsplit(bridge_url)
    if (parsed.scheme != 'http' or parsed.hostname not in {'127.0.0.1', 'localhost', '::1'}
            or parsed.username or parsed.password or parsed.path not in {'', '/'} or parsed.query or parsed.fragment):
        raise CoreError('媒体桥接地址必须为本机回环地址', 422, 'invalid_media_bridge')
    secret = secret or channel_secret(gateway)
    if not isinstance(secret, str) or len(secret) < 32 or '\n' in secret or '\r' in secret:
        raise CoreError('请先安全配置独立的媒体通道密钥', 422, 'invalid_media_channel_secret')
    generated = generate_media_plugin(version)
    channels = gateway.core.items(await gateway.core.call('GET', '/api/channel/', session,
                                     params={'p': 1, 'page_size': 100}))
    if extend_channel and any(item.get('name') == 'DeekSuck local media' and
                              LTX_CHANNEL_BINDING['model'] in str(item.get('models', '')).split(',')
                              for item in channels):
        generated = generate_media_plugin(version, retain_ltx=True)
    models = {item['model'] for item in generated['bindings']}
    existing = None
    for item in channels:
        assigned = set(str(item.get('models', '')).split(','))
        overlap = models.intersection(assigned)
        if not overlap:
            continue
        try:
            setting = json.loads(item.get('setting') or '{}')
        except (ValueError, TypeError):
            setting = {}
        if (item.get('name') == 'DeekSuck local media' and int(item.get('type', 0)) == 61
                and setting.get('task_plugin_key') == PLUGIN_KEY
                and (assigned == models or extend_channel and assigned < models and
                     models - assigned <= CHANNEL_ADDITIONS)
                and str(item.get('base_url', '')).rstrip('/') == bridge_url.rstrip('/')
                and item.get('group') == 'default' and existing is None):
            existing = item
        else:
            raise CoreError('媒体模型已绑定其他通道，请先核对以避免回退或重复计费', 409, 'media_channel_conflict')
    await gateway.core.call('POST', '/api/plugin/task', session, payload={
        'source': generated['source'], 'enabled': bool(enabled), 'force': False,
        'sourceSha256': generated['source_sha256'], 'remark': 'DeekSuck fixed workflow bridge; native wallet only'})
    versions = await gateway.core.call('GET', f'/api/plugin/task/{PLUGIN_KEY}/versions', session)
    target = next((item for item in versions if item.get('version') == generated['version']), None)
    if not target or target.get('source_hash') != generated['source_sha256']:
        raise CoreError('媒体插件上传回读不一致', 503, 'media_plugin_verification_failed')
    if target.get('active') is not True:
        # RC47 uploads new versions inactive when a previous version is active.
        # Switching the protocol while a task is in flight is never implicit.
        before = gateway.core.items(await gateway.core.call('GET', '/api/plugin/task', session))
        current = next((item for item in before if item.get('meta', {}).get('key') == PLUGIN_KEY), None)
        # Native GetTaskPluginUsage uses an unpaginated SQL COUNT over this
        # plugin, so old history cannot hide a pending job beyond page 1.
        if not current or type(current.get('in_flight_count')) is not int or current['in_flight_count'] != 0:
            raise CoreError('仍有媒体任务，请在全部结算后再激活新插件', 409, 'media_plugin_upgrade_pending')
        await gateway.core.call('POST', f'/api/plugin/task/{PLUGIN_KEY}/activate', session,
                                payload={'version': generated['version']})
    runtime = gateway.core.items(await gateway.core.call('GET', '/api/plugin/task', session))
    active = next((item for item in runtime if item.get('meta', {}).get('key') == PLUGIN_KEY), None)
    if (not active or active.get('active') is not True or active.get('meta', {}).get('version') != generated['version']
            or active.get('source_hash') != generated['source_sha256'] or (enabled and active.get('runtime_status') != 'registered')):
        raise CoreError('媒体插件未按固定版本激活', 503, 'media_plugin_activation_failed')
    if existing is None:
        await gateway.core.call('POST', '/api/channel/', session, payload={'mode': 'single', 'channel': {
            'name': 'DeekSuck local media', 'type': 61, 'status': 1 if enabled else 2,
            'base_url': bridge_url.rstrip('/'), 'key': secret, 'models': ','.join(sorted(models)),
            'group': 'default', 'priority': 1, 'weight': 1, 'auto_ban': 0,
            'setting': json.dumps({'task_plugin_key': PLUGIN_KEY}, separators=(',', ':'))}})
    elif set(existing['models'].split(',')) != models:
        updated = await gateway.core.call('PUT', '/api/channel/', session, payload={
            'id': existing['id'], 'name': existing['name'], 'type': existing['type'],
            'base_url': existing['base_url'], 'models': ','.join(sorted(models)), 'group': existing['group'],
            'setting': existing['setting']})
        if set(updated.get('models', '').split(',')) != models:
            raise CoreError('媒体通道模型未按预期登记', 503, 'media_channel_verification_failed')
    # Do not return any channel credentials to callers/logs.
    return {key: deepcopy(value) for key, value in generated.items() if key != 'source'} | {
        'enabled_requested': bool(enabled), 'existing_channel_id': existing.get('id') if existing else None,
        'bridge_url': bridge_url.rstrip('/'), 'pricing_configured': False,
        'active_verified': True, 'runtime_status': active.get('runtime_status')}
