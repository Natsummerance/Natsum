import test from 'node:test';
import assert from 'node:assert/strict';
import { createNatsumClient, createGloomFileAdapter, createDumpsRpcAdapter, NatsumProtocolError } from '../src/index.mjs';

test('Gloom file facade uses explicit conversion and exposes only registered methods', async () => {
  const calls = [];
  const client = createNatsumClient({
    async call(operation, request) {
      calls.push({ operation, request });
      return { items: [{ relative: 'src/main.ts', type: 'file' }] };
    },
  });
  const file = createGloomFileAdapter(client, {
    readdir: {
      operation: 'workspace.files.list',
      request: ({ path, includeHidden }) => ({ directory: path, includeHidden }),
      response: result => result.items.map(item => ({ name: item.relative, isDirectory: item.type === 'directory' })),
    },
  });
  assert.deepEqual(await file.readdir({ path: '/project/src', includeHidden: true }), [{ name: 'src/main.ts', isDirectory: false }]);
  assert.deepEqual(calls, [{ operation: 'workspace.files.list', request: { directory: '/project/src', includeHidden: true } }]);
  assert.equal(file.stat, undefined);
  assert.throws(() => createGloomFileAdapter(client, { invented: {} }), /Unknown Gloom/);
});

test('Dumps unary mapping forwards the signal, translates results and reports unsupported without invoking transport', async () => {
  const controller = new AbortController();
  const calls = [];
  const client = createNatsumClient({ async call(operation, request, options) { calls.push({ operation, request, options }); return { entries: ['a'] }; } });
  const rpc = createDumpsRpcAdapter(client, [{
    channel: '/api', endpoint: 'workspaceFiles/list', kind: 'call', operation: 'workspace.files.list',
    request: payload => ({ session: payload.args.sessionId, path: payload.args.path }),
    response: result => ({ list: result.entries }),
  }]);
  assert.deepEqual(await rpc.call('/api', 'workspaceFiles/list', { args: { sessionId: 'session-1', path: '.' } }, controller.signal), { ok: true, value: { list: ['a'] } });
  assert.equal(calls[0].options.signal, controller.signal);
  assert.deepEqual(calls[0].request, { session: 'session-1', path: '.' });
  const missing = await rpc.call('/api', 'workspaceFiles/read', {}, controller.signal);
  assert.equal(missing.ok, false);
  assert.equal(missing.error.code, 'unsupported');
  assert.equal(calls.length, 1);
});

test('pre-aborted requests never reach the transport, and protocol failures retain details', async () => {
  let calls = 0;
  const client = createNatsumClient({ async call() { calls++; throw new NatsumProtocolError('permission_denied', 'denied', { scope: 'workspace' }); } });
  const rpc = createDumpsRpcAdapter(client, [{ channel: '/api', endpoint: 'workspaceFiles/list', kind: 'call', operation: 'workspace.files.list', request: x => x, response: x => x }]);
  const controller = new AbortController();
  controller.abort();
  await assert.rejects(client.call('workspace.files.list', {}, { signal: controller.signal }), { name: 'AbortError' });
  await assert.rejects(rpc.call('/api', 'workspaceFiles/list', {}, controller.signal), { name: 'AbortError' });
  assert.equal(calls, 0);
  assert.deepEqual(await rpc.call('/api', 'workspaceFiles/list', {}), { ok: false, error: { code: 'permission_denied', message: 'denied', details: { scope: 'workspace' } } });
});

test('Dumps unary rejects transport and codec errors; abort after transport reply is not success', async () => {
  const route = { channel: '/api', endpoint: 'x', kind: 'call', operation: 'x', request: x => x, response: x => x };
  const networkError = new Error('transport disconnected');
  const broken = createDumpsRpcAdapter(createNatsumClient({ async call() { throw networkError; } }), [route]);
  await assert.rejects(broken.call('/api', 'x', {}), error => error === networkError);
  const controller = new AbortController();
  const late = createDumpsRpcAdapter(createNatsumClient({ async call() { controller.abort(); return 'late'; } }), [route]);
  await assert.rejects(late.call('/api', 'x', {}, controller.signal), { name: 'AbortError' });
  const badCodec = createDumpsRpcAdapter(createNatsumClient({ async call() { return {}; } }), [{ ...route, response() { throw new TypeError('bad response'); } }]);
  await assert.rejects(badCodec.call('/api', 'x', {}), /bad response/);
});

test('stream maps items, passes uplink and signal, and closes source on early consumer exit', async () => {
  const controller = new AbortController();
  const uplink = (async function* () { yield 'stdin'; })();
  let received;
  let closed = false;
  const client = createNatsumClient({
    async call() { throw new Error('not called'); },
    open(operation, request, options) {
      received = { operation, request, options };
      return (async function* () { try { yield { text: 'first' }; yield { text: 'second' }; } finally { closed = true; } })();
    },
  });
  const rpc = createDumpsRpcAdapter(client, [{ channel: '/api', endpoint: 'terminal/follow', kind: 'stream', operation: 'terminal.events', request: x => x, response: x => x.text }]);
  const stream = rpc.open('/api', 'terminal/follow', { terminalId: 't' }, controller.signal, uplink);
  for await (const value of stream) { assert.equal(value, 'first'); break; }
  assert.equal(closed, true);
  assert.equal(received.options.signal, controller.signal);
  assert.equal(received.options.uplink, uplink);
  assert.throws(() => rpc.open('/api', 'terminal/missing', {}, controller.signal), { code: 'unsupported' });
});

test('registration refuses ambiguous routes and missing codecs', () => {
  const client = createNatsumClient({ async call() {} });
  const route = { channel: '/api', endpoint: 'x', kind: 'call', operation: 'x', request: x => x, response: x => x };
  assert.throws(() => createDumpsRpcAdapter(client, [route, route]), /Duplicate route/);
  assert.throws(() => createDumpsRpcAdapter(client, [{ ...route, response: undefined }]), /response must be a function/);
  assert.throws(() => client.open('events', {}), { code: 'unsupported' });
});
