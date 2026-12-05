import test from 'node:test';
import assert from 'node:assert/strict';
import { api } from '../src/lib/api.ts';

test('a read recovers after a transient connection failure', async (t) => {
  let calls = 0;
  t.mock.method(globalThis, 'fetch', async () => {
    if (++calls === 1) throw new TypeError('Failed to fetch');
    return new Response(JSON.stringify({ status: 'ready' }));
  });
  assert.deepEqual(await api('/system'), { status: 'ready' });
  assert.equal(calls, 2);
});

test('a lost write receipt never resubmits the operation', async (t) => {
  const fetch = t.mock.method(globalThis, 'fetch', async () => { throw new TypeError('Failed to fetch'); });
  await assert.rejects(api('/workflows/confirm', 'POST', {}), { name: 'ApiError', status: 0 });
  assert.equal(fetch.mock.callCount(), 1);
});
