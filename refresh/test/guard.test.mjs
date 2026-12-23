// Offline: node --test refresh/test/*.test.mjs
import assert from 'node:assert/strict';
import dns from 'node:dns';
import { EventEmitter } from 'node:events';
import https from 'node:https';
import { Readable } from 'node:stream';
import { mock, test } from 'node:test';
import '../guard.mjs';

const API = 'https://api.ibb.gov.tr/x';
mock.method(console, 'error', () => {});
const said = () => console.error.mock.calls.at(-1).arguments[0];

/** Replaces the network. The guard's own address check still runs, on `address`. */
function answer({ status = 200, chunks = ['{"a":1}'], address = '1.1.1.1' } = {}) {
  mock.method(dns, 'lookup', (_host, _options, done) => done(null, [{ address, family: 4 }]));
  return mock.method(https, 'request', (url, options, onResponse) => {
    const request = new EventEmitter();
    request.end = () => {
      options.lookup(url.hostname, { all: false }, (error) => {
        if (error) return request.emit('error', error);
        onResponse(Object.assign(Readable.from(chunks.map((c) => Buffer.from(c))), { statusCode: status }));
      });
    };
    return request;
  });
}

test('an address outside the list is refused before any connection', async () => {
  const request = answer();
  for (const url of ['http://api.ibb.gov.tr/', 'https://192.168.1.1/', 'https://api.ibb.gov.tr.evil.example/', 'https://api.ibb.gov.tr:8443/', 'https://a@api.ibb.gov.tr/', 'file:///etc/passwd'])
    await assert.rejects(fetch(url), /not on the list/, url);
  assert.equal(request.mock.callCount(), 0);
});

test('a listed name that resolves to a private address is refused', async () => {
  for (const address of ['192.168.1.1', '10.0.0.1', '127.0.0.1', '172.20.0.1', '169.254.1.1', '100.100.0.1', '0.0.0.0', '224.0.0.1']) {
    answer({ address });
    await assert.rejects(fetch(API), /non-public/, address);
  }
  assert.equal(said(), 'guard: api.ibb.gov.tr: non-public address');
});

test('a redirect or an error page is a failure', async () => {
  for (const status of [302, 503]) {
    answer({ status });
    await assert.rejects(fetch(API), new RegExp(`HTTP ${status}`));
    assert.equal(said(), `guard: api.ibb.gov.tr: HTTP ${status}`);
  }
});

test('an answer above the limit is cut off', async () => {
  const big = 'x'.repeat(8 * 1024 * 1024);
  answer({ chunks: [big, big, big, big, big, big] });
  await assert.rejects(fetch(API), /too large/);
});

test('a good answer arrives, one request a second', async () => {
  answer();
  await fetch(API);
  const started = Date.now();
  const all = await Promise.all([fetch(API), fetch(API, { method: 'POST', body: 'ş' })]);
  assert.deepEqual(await all[0].json(), { a: 1 });
  assert.ok(Date.now() - started > 1800);
  assert.equal(https.request.mock.calls.at(-1).arguments[1].headers['Content-Length'], 2);
});
