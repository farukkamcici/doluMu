// The service worker that replaces the old one deletes that one's caches and no other.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import vm from 'node:vm';

test('only the old worker\'s caches are deleted', async () => {
  const scope = 'https://example.org/';
  const stored = new Set([`workbox-precache-v2-${scope}`, 'start-url', 'cross-origin', 'something-else']);
  const listeners = {};
  let unregistered = false;
  const self = {
    registration: { scope, unregister: async () => (unregistered = true) },
    clients: { matchAll: async () => [] },
    addEventListener: (name, listener) => (listeners[name] = listener),
  };
  const caches = { keys: async () => [...stored], delete: async (key) => stored.delete(key) };
  vm.runInNewContext(readFileSync(new URL('../public/sw.js', import.meta.url), 'utf8'), { self, caches });
  let done;
  listeners.activate({ waitUntil: (work) => (done = work) });
  await done;
  assert.deepEqual([...stored], ['something-else']);
  assert.ok(unregistered);
});
