// Offline: a line that the monthly refresh adds to metro_topology.json must also have its colour and be found.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { registerHooks } from 'node:module';
import { test } from 'node:test';

// The app's imports leave out ".ts"; Node does not.
registerHooks({ resolve: (name, context, next) => next(/^\.\.?\/[^.]+$/.test(name) ? `${name}.ts` : name, context) });
const { RAIL_COLORS, foldForMatch } = await import('../src/lib/lines.ts');
const { searchRows } = await import('../src/lib/search.ts');
const { NETWORK_CODES, forecastCode, missingRailLines, topologyToNetwork } = await import('../src/lib/network.ts');

const topology = JSON.parse(readFileSync(new URL('../public/data/metro_topology.json', import.meta.url), 'utf8'));
const metro = topologyToNetwork(topology);
const found = (network, query) => missingRailLines(network, foldForMatch(query), []).map((l) => l.code);

for (const [code, line] of Object.entries(topology.lines))
  test(`${code} has its official colour, is on the board and is found`, () => {
    assert.equal(RAIL_COLORS[code], line.color.toUpperCase());
    assert.ok(NETWORK_CODES.includes(forecastCode(code)));
    assert.ok(found(metro, code).includes(code));
    assert.ok(found(metro, line.description).includes(code));
  });

test('a line that is only in the data is found', () => {
  const lines = [...metro.lines, { ...metro.lines[0], code: 'M99', name: 'Yeni Hat' }];
  assert.deepEqual(found({ ...metro, lines }, 'm99'), ['M99']);
  assert.deepEqual(found({ ...metro, lines }, 'yeni hat'), ['M99']);
  assert.deepEqual(found(undefined, 'm12'), ['M12']);
});

// The search API's real answers of 22 December 2026 (bus lists shortened). İETT's registry knows every bus here except 30B;
// the API lacks one, 3X, Kirazlı – Mecidiyeköy.
const names = { M3: 'KIRAZLI-BASAKSEHIR/METROKENT', M2: 'YENIKAPI - HACIOSMAN', MARMARAY: 'HALKALI - GEBZE' };
const M12 = { M12: '60. Yıl Parkı – Kazım Karabekir Metro Hattı' };
const M1A = 'Yenikapı – Atatürk Havalimanı Metro Hattı';
const M1B = 'Yenikapı – Kirazlı Metro Hattı';

// [query, the API's answer, the lines main shows for it, the rail lines main misses (code: name), the line whose code is
// exactly the query, spaces aside: it comes first, everything else keeps its order]
const TABLE = [
  ['M1A', 'M1A M1B 29M1 EM1 HM1 KM10', 'M1A M1B 29M1 EM1 HM1 KM10', M12, 'M1A'],
  ['M1B', 'M1A M1B 29M1 EM1 HM1 KM10', 'M1A M1B 29M1 EM1 HM1 KM10', M12, 'M1B'],
  ['3', '3 300 300B 30B 30D 31', '3 300 300B 30D 31 34 34A 34B 3X', {}, '3'],
  ['34', '34 34A 34B 134', '34 34A 34B 134', {}, '34'],
  ['M12', 'KM12 TM12 UM12', 'KM12 TM12 UM12', M12, 'M12'],
  ['m 2', 'M2 29M2 EM2 KM20', 'M2 29M2 EM2 KM20', {}, 'M2'],
  ['m2', 'M2 29M2 EM2 KM20', 'M2 29M2 EM2 KM20', {}, 'M2'],
  ['m 12', 'KM12 TM12 UM12', 'KM12 TM12 UM12', {}, 'M12'],
  ['m1 b', '', '', {}, 'M1B'],
  ['3 x', '', '', {}, '3X'],
  ['30 b', '30B', '', {}],
  ['mar', 'MARMARAY 131B 145', 'MARMARAY 131B 145', {}],
  ['kirazlı', '1 15C 92K M3', '1 15C 92K M3 3X', { M1B }],
  ['kır', '1 11K 146 14D', '1 11K 146 14D 3X', { M1B, M3: 'Bakırköy – Kayaşehir Metro Hattı', ...M12 }],
  ['Yenikapı', '146T 30D 31', '146T 30D 31', { M1A, M1B, M2: 'Yenikapı – Seyrantepe – Hacıosman Metro Hattı' }],
  ['Kazım Karabekir', '11K 14K MK49', '11K 14K MK49', M12],
];
const list = (codes) => codes.split(' ').filter(Boolean);
const apiAnswer = (codes) => list(codes).map((code) => ({ line_name: code, transport_type_id: /^(M\d|MARMARAY)/.test(code) ? 2 : 1, line: names[code] ?? `ROUTE ${code}` }));
const registry = [...new Set(TABLE.flatMap(([, api]) => list(api)))].filter((code) => code !== '30B').map((code) => ({ code, name: `ROUTE ${code}` }));
registry.push({ code: '3X', name: 'KİRAZLI-MECİDİYEKÖY' });

for (const [query, api, before, added, exact] of TABLE)
  test(`${query}: the exact line, the lines main showed, in its order, then the rail lines it missed`, () => {
    const rows = searchRows(query, apiAnswer(api), registry, metro);
    const old = list(before);
    const rest = [...old, ...Object.keys(added)].filter((code) => code !== exact);
    assert.deepEqual(rows.map((r) => r.code), exact ? [exact, ...rest] : rest);
    for (const [code, name] of Object.entries(added)) assert.equal(rows.find((r) => r.code === code).subtitle, name);
    // Still under the API's name, not the network's.
    if (old.includes('M3')) assert.equal(rows.find((r) => r.code === 'M3').subtitle, 'KIRAZLI – BASAKSEHIR/METROKENT');
  });

test('M1 without the network data: its two branches, not a third row', () => {
  assert.deepEqual(searchRows('M1', apiAnswer('M1A M1B 29M1'), registry, undefined).map((r) => r.code), ['M1A', 'M1B', '29M1', 'M12']);
});
