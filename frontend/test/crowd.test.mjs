import assert from 'node:assert/strict';
import { test } from 'node:test';
import { adviseNow, buildDayProfile, findQuieterHour, forecastAt } from '../src/lib/crowd.ts';
import { coming, perHour } from '../src/lib/departures.ts';

const hour = (h, riders, trips) => ({ hour: h, predicted_value: riders, occupancy_pct: null, crowd_level: 'Unknown', max_capacity: 0, in_service: true, trips_per_hour: trips, vehicle_capacity: 100 });

test('an hour in which nothing leaves is not recommended', () => {
  const day = (trips) => buildDayProfile([hour(8, 1000, 4), hour(9, 300, trips), hour(10, 600, 4)]);
  assert.equal(findQuieterHour(day(0), 8).hour, 10);
  assert.equal(findQuieterHour(day(1), 8).hour, 9);
  assert.equal(findQuieterHour(day(null), 8).hour, 9); // unknown is not none
});

test('a Metrobüs code is advised by its own departures, not by the capacity it shares with the others', () => {
  // 34A on a weekday, 09:00 to 14:59: none of its own after 09:59, while 240 buses of the other codes leave.
  const day = (trips) => buildDayProfile(trips.map((n, i) => ({ ...hour(9 + i, 9000 - 1000 * i, n), max_capacity: 48000, occupancy_pct: 80, crowd_level: 'High' })));
  const real = day([17, 0, 0, 0, 0, 0]);
  assert.equal(findQuieterHour(real, 9), null);
  assert.equal(findQuieterHour(real, 11), null);
  assert.equal(findQuieterHour(day([17, 0, 0, 0, 0, 10]), 9, 5).hour, 14); // invented: if some left at 14:00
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

const shown = ({ state, passengers, ratio }) => [state, passengers, ratio];

test('an hour in which nothing leaves has no level, no riders and no bar; the other hours keep theirs', () => {
  const day = (trips) => buildDayProfile([hour(8, 1000, trips), hour(9, 700, 3)]);
  assert.deepEqual(shown(day(0).hours[8]), ['closed', null, null]);
  assert.deepEqual(day(0).serviceHours, [9]);
  assert.deepEqual(day(0).hours[9], day(5).hours[9]); // still measured against the busiest hour
  assert.deepEqual(shown(day(null).hours[8]), ['peak', 1000, 1]); // unknown is not none
});

test('the hour goes by the direction looked at when its timetable is known', () => {
  const own = perHour({ times: [485, 485, 600, 1450], late: [10] }); // each minute once; 00:10 of last night, not of the next
  assert.deepEqual([own[0], own[8], own[10]], [1, 1, 1]);
  assert.equal(perHour({ times: null, late: [10] }), null);
  const day = buildDayProfile([hour(8, 1000, 4), hour(9, 700, 3), hour(10, 600, null), hour(11, 500, 0)], own);
  assert.deepEqual([8, 9, 10, 11].map((h) => day.hours[h].state), ['peak', 'closed', 'normal', 'closed']);
  assert.equal(day.hours[8].tripsPerHour, 4);
  assert.equal(buildDayProfile([hour(9, 700, 3)], null).hours[9].state, 'peak');
});

test('the clock hour decides: 14:59 after the only 14:05 keeps its level, 15:58 before the 16:02 has none', () => {
  const day = buildDayProfile([hour(14, 1000, 1), hour(15, 900, 0), hour(16, 800, 2)]);
  assert.equal(day.hours[14].state, 'peak'); // that bus is on the road
  assert.equal(day.hours[15].state, 'closed');
  assert.deepEqual(adviseNow(day, 15, next([845, 962], 958)), { kind: 'departure', time: '16:02' });
  assert.equal(forecastAt(day, '16:02', 15).passengers, 800);
});

test('a departure after midnight, or in an hour without a forecast, shows none', () => {
  const day = buildDayProfile([hour(0, 300, 1), hour(16, 1000, 0), hour(23, 100, 0)]);
  assert.deepEqual(adviseNow(day, 23, next([1450], 1390)), { kind: 'departure', time: '00:10' });
  assert.equal(forecastAt(day, '00:10', 23), null);
  assert.equal(forecastAt(day, '18:00', 16), null);
});
