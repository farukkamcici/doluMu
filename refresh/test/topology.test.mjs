// Offline: the metro build script on made-up answers, in a temporary copy of its folders.
import assert from 'node:assert/strict';
import { cpSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { test } from 'node:test';
import { pathToFileURL } from 'node:url';

test('an invisible character in a line name is removed', async (t) => {
  const dir = mkdtempSync(path.join(tmpdir(), 'topology-'));
  t.after(() => rmSync(dir, { recursive: true }));
  const out = path.join(dir, 'public/data/metro_topology.json');
  mkdirSync(path.dirname(out), { recursive: true });
  writeFileSync(out, '{"lines":{}}');
  const script = path.join(dir, 'scripts/build-metro-topology.mjs');
  cpSync(new URL('../../frontend/scripts/build-metro-topology.mjs', import.meta.url), script);

  const Lines = Array.from({ length: 16 }, (_, i) => ({ Id: i + 1, Name: i ? `T${i}` : 'M\u200b12', Order: i, Color: { Color_R: '1', Color_G: '2', Color_B: '3' } }));
  const Stations = Lines.flatMap((l) => Array.from({ length: 13 }, (_, i) => ({ Id: l.Id * 100 + i, LineId: l.Id, Name: 'S', Description: 'S', Order: i })));
  t.mock.method(console, 'log', () => {});
  t.mock.method(globalThis, 'fetch', async (url) => {
    const Data = url.endsWith('GetLines') ? Lines : url.endsWith('GetStations') ? Stations : [{ DirectionId: 1, DirectionName: 'A->B' }];
    return Response.json({ Success: true, Data });
  });
  await import(pathToFileURL(script));
  const { lines } = JSON.parse(readFileSync(out, 'utf8'));
  assert.equal(lines.M12.name, 'M12');
  assert.equal(lines.M12.stations[0].directions[0].id, 1);
});
