// A timetable is in minutes after today's midnight; `late` is what last night's still has.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { coming, shownDirections, soon, wholeDay } from '../src/lib/departures.ts';

const labels = (all) => all.map((d) => d.label);
// The end of 500T on Wednesday 2026-12-23, and of the night before.
const unknownNight = { times: [340], late: null }; // the day after a public holiday
const bus = { times: [340, 350, 1425, 1440, 1460], late: [0, 20] };

test('after midnight the rest of last night comes first, before midnight the coming one', () => {
  assert.deepEqual(labels(coming(bus, 10)), ['00:20', '05:40', '05:50', '23:45', '00:00', '00:20']);
  assert.deepEqual(coming(bus, 1430).map((d) => [d.label, d.minutes - 1430]), [['00:00', 10], ['00:20', 30]]);
  assert.deepEqual(coming(bus, 1461), []);
});

test('the whole day is today alone, each minute once and in order', () => {
  assert.deepEqual(labels(wholeDay({ times: [424, 434, 424], late: [5] })), ['07:04', '07:14']);
});

test('between midnight and morning the first departure of the day is named, and only the next hour is counted down', () => {
  const m7 = { times: [365, 377, 1475], late: [35] };
  assert.deepEqual(labels(coming(m7, 10)), ['00:35', '06:05', '06:17', '00:35']);
  assert.deepEqual(labels(coming(m7, 60)), ['06:05', '06:17', '00:35']);
  assert.deepEqual([5, 59, 60, 305].map(soon), [true, true, false, false]);
});

test('without a timetable for today the rest of last night counts, and then nothing is known', () => {
  const night = { times: null, late: [20] };
  assert.deepEqual(labels(coming(night, 10)), ['00:20']);
  assert.equal(coming(night, 21), null);
  assert.deepEqual(coming({ times: [], late: [] }, 21), []);
  assert.deepEqual(wholeDay(night), []);
});

test('a retired line has no directions, whatever timetable is still at hand', () => {
  const day = (d) => (d === 'G' ? bus : null);
  assert.deepEqual(shownDirections(['G', 'D'], true, () => 0, day), []);
  assert.deepEqual(shownDirections(['G', 'D'], false, () => 0, day), ['G']);
  assert.deepEqual(shownDirections(['G', 'D'], false, () => 5, day), ['G', 'D']);
});

test('an unknown last night is not a crash', () => {
  assert.deepEqual(labels(coming(unknownNight, 60)), ['05:40']);
  assert.equal(coming({ times: null, late: null }, 60), null);
});
