import assert from 'node:assert/strict';
import { test } from 'node:test';
import { adviseNow, buildDayProfile, findQuieterHour, forecastAt, nextDepartureHour } from '../src/lib/crowd.ts';
import { coming } from '../src/lib/departures.ts';

const hour = (h, riders, trips) => ({ hour: h, predicted_value: riders, occupancy_pct: null, crowd_level: 'Unknown', max_capacity: 0, in_service: true, trips_per_hour: trips, vehicle_capacity: 100 });

test('an hour in which nothing leaves is not recommended, and keeps its riders and its colour', () => {
  const day = (trips) => buildDayProfile([hour(8, 1000, 4), hour(9, 300, trips), hour(10, 600, 4)]);
  assert.equal(findQuieterHour(day(0), 8).hour, 10);
  assert.equal(findQuieterHour(day(1), 8).hour, 9);
  assert.equal(findQuieterHour(day(null), 8).hour, 9); // unknown is not none
  assert.deepEqual([day(0).hours[9].state, day(0).hours[9].passengers], ['quiet', 300]);
});

test('a Metrobüs code is advised by its own departures, not by the capacity it shares with the others', () => {
  // 34A on a weekday, 09:00 to 14:59: none of its own after 09:59, while 240 buses of the other codes leave.
  const day = (trips) => buildDayProfile(trips.map((n, i) => ({ ...hour(9 + i, 9000 - 1000 * i, n), max_capacity: 48000, occupancy_pct: 80, crowd_level: 'High' })));
  const real = day([17, 0, 0, 0, 0, 0]);
  assert.equal(findQuieterHour(real, 9), null);
  assert.equal(findQuieterHour(real, 11), null);
  assert.equal(findQuieterHour(day([17, 0, 0, 0, 0, 10]), 11).hour, 14); // invented: if some left at 14:00
  assert.equal(findQuieterHour(day([17, 240, 240, 248, 241, 254]), 9).hour, 12); // what the pooled count would advise
});

test('an hour without a 34A is not advised either when the timetable of 34G is missing', () => {
  // The engine then keeps the stored capacity and percent for every code (one bus an hour, full), but 34A's own departures.
  const day = (trips) => buildDayProfile(trips.map((n, i) => ({ ...hour(9 + i, 9000 - 1000 * i, n), max_capacity: 201, occupancy_pct: 100, crowd_level: 'Very High' })));
  assert.equal(findQuieterHour(day([17, 0, 0, 0, 0, 0]), 9), null);
  assert.equal(findQuieterHour(day([1, 1, 1, 1, 1, 1]), 9).hour, 12); // what the stored trips would advise
});

const next = (times, clock) => coming({ times, late: [] }, clock)?.map((d) => d.label) ?? null;

test('now is no good time on a 34A at 11:00 on a weekday: the next one leaves at 15:34', () => {
  // The quietest hour of the day by riders, with nothing quieter after it.
  const day = (trips) => buildDayProfile([hour(8, 11344, 29), hour(11, 3000, trips), hour(12, 3000, trips), hour(13, 3000, trips), hour(14, 3000, trips), hour(15, 6000, 4)]);
  const left = next([599, 934, 940], 11 * 60 + 27);
  assert.deepEqual(adviseNow(day(0), 11, left), { kind: 'departure', time: '15:34' });
  assert.deepEqual(adviseNow(day(1), 11, left), { kind: 'goodTime' });
  assert.deepEqual(adviseNow(day(null), 11, left), { kind: 'goodTime' }); // unknown is not none
});

test('now is no good time on the night bus 25G by day, whatever else is known', () => {
  const day = buildDayProfile([hour(1, 200, 2), hour(11, 98, 0), hour(12, 98, 0), hour(13, 40, 1), hour(23, 150, 1)]);
  assert.deepEqual(adviseNow(day, 11, next([1420, 1450], 687)), { kind: 'departure', time: '23:40' }); // not "13:00 is quieter" either
  assert.deepEqual(adviseNow(day, 11, null), { kind: 'departureUnknown' });
  assert.deepEqual(adviseNow(day, 11, []), { kind: 'noMoreToday' });
});

test('with departures now the advice is what it was', () => {
  const day = buildDayProfile([hour(8, 1000, 4), hour(9, 950, 4), hour(10, 500, 4), hour(11, 480, 4)]);
  assert.equal(adviseNow(day, 8, null).quieter.hour, 11);
  assert.deepEqual(adviseNow(day, 10, null), { kind: 'goodTime' });
  assert.deepEqual(adviseNow(buildDayProfile([hour(8, 1000, 4)]), 8, null), { kind: 'noBetterSoon' });
});

test('25G at 14:30: an idle hour has no level, no riders and no bar; the other hours keep theirs', () => {
  const rows = Array.from({ length: 24 }, (_, h) => hour(h, h === 23 ? 90 : 109, h < 6 ? 3 : h === 23 ? 1 : 0));
  const idle = Array.from({ length: 15 }, (_, i) => 8 + i);
  const day = buildDayProfile(rows, idle);
  assert.deepEqual([day.hours[14].state, day.hours[14].passengers, day.hours[14].ratio], ['closed', null, null]);
  assert.deepEqual(day.hours[23], buildDayProfile(rows).hours[23]);
  assert.deepEqual(adviseNow(day, 14, ['23:40']), { kind: 'departure', time: '23:40' });
  assert.equal(forecastAt(day, '23:40', 14).passengers, 90);
  assert.equal(forecastAt(day, '00:10', 23), null); // another day's
  assert.equal(nextDepartureHour(idle, 14), 23);
  assert.equal(nextDepartureHour(idle, 7), null); // that bus is on its way
  assert.equal(nextDepartureHour([22, 23], 22), null);
});

test('without known idle hours every level is what the forecast says, trips or not', () => {
  const rows = [hour(16, 54519, 0), hour(18, 77299, 3), { ...hour(3, null, 0), in_service: false }];
  for (const idle of [null, undefined, []]) {
    const { hours } = buildDayProfile(rows, idle);
    assert.deepEqual([hours[16].state, hours[16].passengers, hours[16].tripsPerHour, hours[3].state], ['busy', 54519, 0, 'closed']);
  }
  assert.equal(nextDepartureHour(null, 3), null);
});
