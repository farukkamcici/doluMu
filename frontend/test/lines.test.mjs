// Offline: a line that the monthly refresh adds to metro_topology.json must also have its colour and be found.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { registerHooks } from 'node:module';
import { test } from 'node:test';

// The app's imports leave out ".ts"; Node does not.
registerHooks({ resolve: (name, context, next) => next(/^\.\.?\/[^.]+$/.test(name) ? `${name}.ts` : name, context) });
const { RAIL_COLORS, foldForMatch } = await import('../src/lib/lines.ts');
const { NETWORK_CODES, findRailLines, forecastCode, topologyToNetwork } = await import('../src/lib/network.ts');

const topology = JSON.parse(readFileSync(new URL('../public/data/metro_topology.json', import.meta.url), 'utf8'));
const metro = topologyToNetwork(topology);

for (const [code, line] of Object.entries(topology.lines))
  test(`${code} has its official colour, is on the board and is found`, () => {
    assert.equal(RAIL_COLORS[code], line.color.toUpperCase());
    assert.ok(NETWORK_CODES.includes(forecastCode(code)));
    assert.ok(findRailLines(metro, foldForMatch(code)).includes(forecastCode(code)));
    assert.ok(findRailLines(metro, foldForMatch(line.description)).includes(forecastCode(code)));
  });

test('a line that is only in the data is found', () => {
  const lines = [...metro.lines, { ...metro.lines[0], code: 'M99', name: 'Yeni Hat' }];
  assert.deepEqual(findRailLines({ ...metro, lines }, 'm99'), ['M99']);
  assert.deepEqual(findRailLines({ ...metro, lines }, 'yeni hat'), ['M99']);
  assert.deepEqual(findRailLines(undefined, 'm12'), ['M12']);
});
