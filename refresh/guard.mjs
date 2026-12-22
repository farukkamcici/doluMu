// Loaded before each of the four build scripts (node --import). It replaces fetch(), their only way out, because they run
// in a home network and one of them downloads from an address that it reads out of an answer:
// only the two İBB hosts over HTTPS, only public addresses, no redirects, 200 or an error, a size limit, one request a second.
import dns from 'node:dns';
import https from 'node:https';
import { BlockList } from 'node:net';

const MB = 1024 * 1024;
const MAX_BYTES = { 'api.ibb.gov.tr': 40 * MB, 'data.ibb.gov.tr': 450 * MB }; // the route geometry is 257 MB
const PACE_MS = 1000;

const notPublic = new BlockList();
for (const [net, bits] of [
  ['0.0.0.0', 8], ['10.0.0.0', 8], ['100.64.0.0', 10], ['127.0.0.0', 8], ['169.254.0.0', 16], ['172.16.0.0', 12], ['192.0.0.0', 24],
  ['192.0.2.0', 24], ['192.168.0.0', 16], ['198.18.0.0', 15], ['198.51.100.0', 24], ['203.0.113.0', 24], ['224.0.0.0', 3],
]) notPublic.addSubnet(net, bits, 'ipv4');

class Refused extends Error {}

/** The address that is checked is the one connected to. One non-public address refuses them all. IPv4 only. */
function lookup(host, options, done) {
  dns.lookup(host, { family: 4, all: true }, (error, found) => {
    if (error) return done(error);
    if (!found.length || found.some((a) => a.family !== 4 || notPublic.check(a.address, 'ipv4'))) return done(new Refused('non-public address'));
    return options.all ? done(null, found) : done(null, found[0].address, 4);
  });
}

let next = 0;
async function turn() {
  const at = Math.max(Date.now(), next);
  next = at + PACE_MS;
  await new Promise((resolve) => setTimeout(resolve, at - Date.now()));
}

async function request(url, { method = 'GET', headers = {}, body, signal }) {
  const response = await new Promise((resolve, reject) => {
    const length = body === undefined ? {} : { 'Content-Length': Buffer.byteLength(body) };
    https
      .request(url, { method, headers: { 'User-Agent': 'IstanbulTransportApp/1.0', ...headers, ...length }, signal, lookup, family: 4, agent: false }, resolve)
      .on('error', reject)
      .end(body);
  });
  if (response.statusCode !== 200) {
    response.destroy();
    throw new Refused(`HTTP ${response.statusCode}`); // a redirect too
  }
  const chunks = [];
  let size = 0;
  for await (const chunk of response) {
    size += chunk.length;
    if (size > MAX_BYTES[url.hostname]) throw new Refused('answer too large');
    chunks.push(chunk);
  }
  return new Response(Buffer.concat(chunks, size));
}

globalThis.fetch = async (address, options = {}) => {
  const url = new URL(address);
  if (url.protocol !== 'https:' || url.port || url.username || url.password || !Object.hasOwn(MAX_BYTES, url.hostname)) {
    console.error('guard: address not on the list');
    throw new Refused('address not on the list');
  }
  try {
    await turn();
    return await request(url, options);
  } catch (error) {
    // refresh.py reads this line. Our own words only: the text of an answer never gets into a public issue.
    const why = error instanceof Refused ? error.message : options.signal?.aborted ? 'timeout' : 'no connection';
    console.error(`guard: ${url.hostname}: ${why}`);
    throw error;
  }
};
