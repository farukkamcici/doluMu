// Offline: the build scripts on made-up answers, each in a temporary copy of its folders.
import assert from 'node:assert/strict';
import { cpSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { test } from 'node:test';
import { pathToFileURL } from 'node:url';

/** Runs a script with `file` as the old data and returns a reader for what it wrote. */
async function build(t, script, file, old, fetch) {
  const dir = mkdtempSync(path.join(tmpdir(), 'build-'));
  t.after(() => rmSync(dir, { recursive: true }));
  const data = path.join(dir, 'public/data');
  mkdirSync(data, { recursive: true });
  writeFileSync(path.join(data, file), JSON.stringify(old));
  const copy = path.join(dir, 'scripts', script);
  cpSync(new URL(`../../frontend/scripts/${script}`, import.meta.url), copy);
  for (const method of ['log', 'warn']) t.mock.method(console, method, () => {});
  t.mock.method(globalThis, 'fetch', fetch);
  await import(pathToFileURL(copy));
  return (name) => JSON.parse(readFileSync(path.join(data, name), 'utf8'));
}

test('metro: an invisible character in a line name is removed', async (t) => {
  const Lines = Array.from({ length: 16 }, (_, i) => ({ Id: i + 1, Name: i ? `T${i}` : 'M\u200b12', Order: i, Color: { Color_R: '1', Color_G: '2', Color_B: '3' } }));
  const Stations = Lines.flatMap((l) => Array.from({ length: 13 }, (_, i) => ({ Id: l.Id * 100 + i, LineId: l.Id, Name: 'S', Description: 'S', Order: i })));
  const read = await build(t, 'build-metro-topology.mjs', 'metro_topology.json', { lines: {} }, async (url) => {
    const Data = url.endsWith('GetLines') ? Lines : url.endsWith('GetStations') ? Stations : [{ DirectionId: 1, DirectionName: 'A->B' }];
    return Response.json({ Success: true, Data });
  });
  const { lines } = read('metro_topology.json');
  assert.equal(lines.M12.name, 'M12');
  assert.equal(lines.M12.stations[0].directions[0].id, 1);
});

test('routes: a shape of one point is left out', async (t) => {
  const real = [[29, 41], [29.1, 41.1]];
  const route = (code, id, coordinates) => ({
    properties: { DURUM: '1', HAT_KODU: code, HAT_ADI: 'L', GUZERGAH_KODU: `${code}_G_${id}`, GUZERGAH_ADI: 'R', DEPAR_NO: '0' },
    geometry: { type: 'MultiLineString', coordinates },
  });
  const features = Array.from({ length: 600 }, (_, i) => route(`${i}`, 'a', [real]));
  features.push(route('0', 'b', [[[29, 41], [29, 41]]]), route('0', 'c', []), route('0', 'd', [real, [[29, 41]]]), route('X', 'a', [[]]));
  const read = await build(t, 'build-bus-routes.mjs', 'x.json', {}, async () => Response.json({ features }));
  assert.deepEqual(read('bus_routes/0.json').variants.map((v) => [v.id, v.coords]), [['0_G_a', [real]], ['0_G_d', [real]]]);
  assert.throws(() => read('bus_routes/X.json'));
});

const codes = Array.from({ length: 10_000 }, (_, i) => String(100_000 + i));
const rows = codes.map((c) => `<Table><DURAKKODU>${c}</DURAKKODU><DURAKADI>S</DURAKADI><XKOORDINATI>29</XKOORDINATI><YKOORDINATI>41</YKOORDINATI><YON>G</YON></Table>`);
const [first, second] = codes;

for (const [name, facilities, expected] of [
  ['an outage of the facilities keeps every flag', '', [5, 2]],
  ['a stop missing from the facilities keeps its flags', [{ SDURAKKODU: first, FIZIKI: 'AÇIK', AKILLI: 'VAR', ENGELLIKULLANIM: 'Uygun' }], [6, 2]],
  ['a record without its fields keeps the flags', [{ SDURAKKODU: first }, { SDURAKKODU: second, FIZIKI: 'AÇIK', AKILLI: 'YOK', ENGELLIKULLANIM: 'Uygun' }], [5, 4]],
  ['one empty or unknown value keeps the flags', [{ SDURAKKODU: first, FIZIKI: '', AKILLI: '', ENGELLIKULLANIM: '' }, { SDURAKKODU: second, FIZIKI: 'KAPALI', AKILLI: 'VAR', ENGELLIKULLANIM: 'BILINMIYOR' }], [5, 2]],
  ['the known values', [{ SDURAKKODU: first, FIZIKI: 'AÇIK', AKILLI: 'YOK', ENGELLIKULLANIM: 'Uygun Degil' }, { SDURAKKODU: second, FIZIKI: 'FULL KAPALI', AKILLI: 'VAR', ENGELLIKULLANIM: 'Uygun' }], [0, 7]],
])
  test(`stops: ${name}`, async (t) => {
    const old = { stops: [[first, 'S', 41, 29, '', '1:G', 5], [second, 'S', 41, 29, '', '1:G', 2]] };
    const read = await build(t, 'build-bus-stops.mjs', 'bus_stops.json', old, async (_url, { headers }) => {
      const op = headers.SOAPAction.match(/(\w+)"$/)[1];
      const answers = { GetHat_json: '[{"SHATKODU":"1"}]', DurakDetay_GYY_wYonAdi: rows.join(''), GetDurak_json: facilities && JSON.stringify(facilities) };
      return new Response(`<${op}Result>${answers[op]}</${op}Result>`);
    });
    const { stops } = read('bus_stops.json');
    assert.deepEqual([stops[0][6], stops[1][6]], expected);
  });
