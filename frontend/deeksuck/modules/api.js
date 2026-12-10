export class ApiError extends Error {
  constructor(message, status = 0, data = null) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.data = data;
  }
}

let csrfToken = '';
function natsumSitePath() {
  const base=window.__NATSUM_BASE_PATH__;
  return (typeof base==='string'&&/^\/(?:[A-Za-z0-9_-]+\/)*$/.test(base)?base:'/')+'natsum-files/v1/natsum/site';
}
let reauthenticate;
export function setReauthenticateHandler(handler) { reauthenticate = handler; }
function mutationHeaders(method) { return method !== 'GET' && method !== 'HEAD' && csrfToken ? { 'X-CSRF-Token': csrfToken } : {}; }

function errorMessage(data, fallback) {
  if (typeof data?.error === 'string') return data.error;
  if (typeof data?.error?.message === 'string') return data.error.message;
  if (typeof data?.detail === 'string') return data.detail;
  if (typeof data?.message === 'string') return data.message;
  return fallback;
}

async function checkResponse(response, path) {
  if (response.ok) return response;
  let data;
  try { data = await response.json(); } catch { data = null; }
  if (response.status === 401 && data?.error?.code !== 'reauth_required' && !['/api/login', '/api/register', '/api/session', '/api/admin/verify'].includes(path)) {
    window.dispatchEvent(new CustomEvent('session-expired'));
  }
  const fallback = response.status === 401 ? '登录已过期，请重新登录。'
    : response.status === 403 ? '当前账户没有此操作权限。'
      : response.status === 429 ? '当前提交人数已满，请稍后重试。'
        : response.status >= 500 ? '服务暂时不可用，请稍后重试。'
          : `请求未完成（${response.status}）。`;
  throw new ApiError(errorMessage(data, fallback), response.status, data);
}

export async function api(path, { method = 'GET', body, signal, retryReauth = true, ...options } = {}) {
  if (!path.startsWith('/api/')) throw new Error('接口必须使用同源 /api/ 路径。');
  let response;
  try {
    response = await fetch(natsumSitePath(), {
      ...options,
      method: "POST",
      credentials: 'same-origin',
      cache: 'no-store',
      headers: { "Content-Type":"application/json","X-Natsum-Intent":"1" },
      body:JSON.stringify({path,method,...(body!==undefined?{body}:{})}),
      signal,
    });
  } catch (error) {
    if (error.name === 'AbortError') throw error;
    throw new ApiError('无法连接平台，请检查网络后重试。');
  }
  if(response.ok) {const envelope=await response.json();return envelope.value;}
  try { await checkResponse(response, path); }
  catch (error) {
    if (error.data?.error?.code === 'reauth_required' && retryReauth && reauthenticate && path !== '/api/admin/verify') {
      const proof = await reauthenticate({ scope: error.data.error.scope, context: error.data.error.context, methods: error.data.error.methods });
      if (!proof) throw new ApiError('操作已取消。', 499, { error: { code: 'operation_cancelled' } });
      return api(path, { method, body, signal, ...options, headers: { ...options.headers, 'X-Security-Proof': proof }, retryReauth: false });
    }
    throw error;
  }
  if (response.status === 204) return null;
  try { const data = await response.json(); if (path === '/api/session' && data.csrf_token) csrfToken = data.csrf_token; return data; }
  catch { throw new ApiError('平台返回了无法识别的数据。', response.status); }
}

export async function upload(file, { signal } = {}) {
  const body = new FormData(); body.append('file', file);
  let response;
  try { response = await fetch('/api/uploads', { method: 'POST', credentials: 'same-origin', headers: { Accept: 'application/json', ...mutationHeaders('POST') }, body, signal }); }
  catch (error) { if (error.name === 'AbortError') throw error; throw new ApiError('上传连接中断，请重试。'); }
  await checkResponse(response, '/api/uploads');
  const data = await response.json();
  if (data.id === undefined || data.id === null) throw new ApiError('上传响应缺少文件 ID。');
  return data;
}

export function items(data, field = 'items') {
  if (Array.isArray(data)) return data;
  if (Array.isArray(data?.[field])) return data[field];
  if (Array.isArray(data?.data)) return data.data;
  if (field === 'items') { for (const key of ['models', 'providers', 'tasks', 'users']) if (Array.isArray(data?.[key])) return data[key]; }
  return [];
}

export async function streamChat(payload, { signal, onRequest, onDelta, onReasoning, onUsage, onSearch, onToolCall, onFinish, onProgress, onActivity } = {}) {
  let response;
  try {
    response = await fetch('/api/chat', {
      method: 'POST', credentials: 'same-origin', cache: 'no-store', signal,
      headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream', ...mutationHeaders('POST') },
      body: JSON.stringify({ ...payload, stream: true }),
    });
  } catch (error) {
    if (error.name === 'AbortError') throw error;
    throw new ApiError('连接中断，请检查网络后重试。');
  }
  const requestId = response.headers.get('X-DeekSuck-Request-Id');
  if (requestId) onRequest?.(requestId);
  await checkResponse(response, '/api/chat');
  onActivity?.();
  onProgress?.({ phase: 'accepted', elapsed_seconds: 0, backend_connected: true });
  const result = { request_id: requestId, usage: null, finish_reason: null };
  if (!response.body) throw new ApiError('浏览器没有收到响应流。');
  if (!response.headers.get('content-type')?.includes('text/event-stream')) {
    const data = await response.json();
    if (data.error) throw new ApiError(errorMessage(data, '生成未完成。'));
    const message = data.choices?.[0]?.message;
    if (message?.reasoning_content) onReasoning?.(message.reasoning_content);
    if (message?.content) onDelta?.(message.content);
    if (data.usage) { result.usage = data.usage; onUsage?.(data.usage); }
    if (message?.tool_calls) onToolCall?.(message.tool_calls);
    result.finish_reason = data.choices?.[0]?.finish_reason ?? null;
    onFinish?.(result.finish_reason);
    return result;
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  let receivedDone = false;
  const frame = (raw) => {
    const lines = raw.split(/\r?\n/);
    const data = lines.filter((line) => line.startsWith('data:')).map((line) => line.slice(5).trimStart()).join('\n');
    if (!data) return;
    if (data === '[DONE]') { receivedDone = true; return; }
    let event;
    try { event = JSON.parse(data); }
    catch { throw new ApiError('响应流包含无法识别的数据。'); }
    if (event.error || lines.includes('event: error')) throw new ApiError(errorMessage(event, '生成未完成。'));
    if (event.deeksuck?.type === 'progress') onProgress?.(event.deeksuck);
    else if (event.deeksuck) onSearch?.(event.deeksuck);
    const delta = event.choices?.[0]?.delta;
    if (delta?.reasoning_content) onReasoning?.(delta.reasoning_content);
    if (delta?.content) onDelta?.(delta.content);
    if (delta?.tool_calls) onToolCall?.(delta.tool_calls);
    if (event.usage) { result.usage = event.usage; onUsage?.(event.usage); }
    const finish = event.choices?.[0]?.finish_reason;
    if (finish != null) { result.finish_reason = finish; onFinish?.(finish); }
  };
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (value?.length) onActivity?.();
      buffer += decoder.decode(value, { stream: !done });
      let boundary;
      while ((boundary = /\r?\n\r?\n/.exec(buffer))) {
        frame(buffer.slice(0, boundary.index));
        buffer = buffer.slice(boundary.index + boundary[0].length);
      }
      if (done) break;
    }
    if (buffer.trim()) frame(buffer);
    if (!receivedDone) throw new ApiError('响应流提前结束；已收到的内容已保留。');
    return result;
  } finally {
    if (!receivedDone) { try { await reader.cancel(); } catch {} }
    reader.releaseLock();
  }
}

export async function streamSSE(path, body, { signal, onEvent } = {}) {
  if (!path.startsWith('/api/')) throw new Error('接口必须使用同源 /api/ 路径。');
  let response;
  try {
    response = await fetch('/natsum-files/v1/natsum/site', {
      method: 'POST', credentials: 'same-origin', cache: 'no-store', signal,
      headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream', ...mutationHeaders('POST') },
      body: JSON.stringify(body ?? {}),
    });
  } catch (error) {
    if (error.name === 'AbortError') throw error;
    throw new ApiError('连接中断，请检查网络后重试。');
  }
  await checkResponse(response, path);
  if (!response.body) throw new ApiError('浏览器没有收到响应流。');
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  const dispatch = (raw) => {
    const data = raw.split(/\r?\n/).filter((line) => line.startsWith('data:')).map((line) => line.slice(5).trimStart()).join('\n');
    if (!data || data === '[DONE]') return;
    let event;
    try { event = JSON.parse(data); } catch { return; }
    onEvent?.(event);
  };
  try {
    while (true) {
      const { value, done } = await reader.read();
      buffer += decoder.decode(value, { stream: !done });
      let boundary;
      while ((boundary = /\r?\n\r?\n/.exec(buffer))) {
        dispatch(buffer.slice(0, boundary.index));
        buffer = buffer.slice(boundary.index + boundary[0].length);
      }
      if (done) break;
    }
    if (buffer.trim()) dispatch(buffer);
  } finally {
    try { await reader.cancel(); } catch {}
    reader.releaseLock();
  }
}
