// A timetable is in minutes after today's midnight; `late` is what last night's still has.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { coming, comingTrains, wholeDay } from '../src/lib/departures.ts';

const labels = (all) => all.map((d) => d.label);
// The end of 500T on Wednesday 2026-12-23, and of the night before.
const bus = { times: [340, 350, 1425, 1440, 1460], late: [0, 20] };

test('after midnight the rest of last night comes first, before midnight the coming one', () => {
  assert.deepEqual(labels(coming(bus, 10)), ['00:20', '05:40', '05:50', '23:45', '00:00', '00:20']);
  assert.deepEqual(coming(bus, 1430).map((d) => [d.label, d.minutes - 1430]), [['00:00', 10], ['00:20', 30]]);
  assert.deepEqual(coming(bus, 1461), []);
});

test('the whole day is today alone, each minute once and in order', () => {
  assert.deepEqual(labels(wholeDay({ times: [424, 434, 424], late: [5] })), ['07:04', '07:14']);
});

test('the first train of the morning is not the next one of the night', () => {
  const m7 = { times: [365, 377, 1475], late: [35] };
  assert.deepEqual(labels(comingTrains(m7, 10)), ['00:35']);
  assert.deepEqual(labels(comingTrains(m7, 60)), []);
  assert.deepEqual(labels(comingTrains(m7, 180)), ['06:05', '06:17', '00:35']);
});
