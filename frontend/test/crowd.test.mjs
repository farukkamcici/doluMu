import assert from 'node:assert/strict';
import { test } from 'node:test';
import { adviseNow, buildDayProfile, findQuieterHour, forecastAt, nextDepartureHour } from '../src/lib/crowd.ts';
import { allOfToday, coming } from '../src/lib/departures.ts';

/** `runs` as the engine sends it for buses; undefined from an engine that does not know it yet. */
const hour = (h, riders, trips, runs, minutes) => ({ runs, run_minutes: minutes, hour: h, predicted_value: riders, occupancy_pct: null, crowd_level: 'Unknown', max_capacity: 0, in_service: true, trips_per_hour: trips, vehicle_capacity: 100 });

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
  const day = buildDayProfile([hour(1, 200, 2), hour(11, 98, 0, false), hour(12, 98, 0, false), hour(13, 40, 1), hour(23, 150, 1)]);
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

test('an hour in which nothing runs has no level, no riders and no bar; the other hours keep theirs', () => {
  const day = (runs) => buildDayProfile([hour(8, 1000, 0, runs), hour(9, 700, 3, true)]);
  assert.deepEqual(shown(day(false).hours[8]), ['closed', null, null]);
  assert.deepEqual(day(false).serviceHours, [9]);
  assert.deepEqual(day(false).hours[9], day(true).hours[9]); // still measured against the busiest hour
  for (const unknown of [null, undefined]) assert.deepEqual(shown(day(unknown).hours[8]), ['peak', 1000, 1]);
});

test('25G at 14:30: no level, by the engine or by the timetable of the direction', () => {
  // Fridays from Sarıyer: until 05:20, then from 23:40. The other direction's last one is at 05:45.
  const own = allOfToday({ times: [1420, 1450], late: [10, 50, 90, 130, 170, 210, 250, 290, 320] });
  const rows = (engine) => Array.from({ length: 24 }, (_, h) => hour(h, 109, h < 6 ? 3 : h === 23 ? 1 : 0, engine ? h < 7 || h === 23 : undefined, engine ? 56 : undefined));
  for (const day of [buildDayProfile(rows(true)), buildDayProfile(rows(true), own), buildDayProfile(rows(false), own)]) {
    assert.deepEqual(shown(day.hours[14]), ['closed', null, null]);
    assert.equal(day.hours[23].passengers, 109);
    assert.equal(nextDepartureHour(day, 14), 23);
    assert.deepEqual(adviseNow(day, 14, ['23:40']), { kind: 'departure', time: '23:40' });
  }
});

test('Marmaray at 23:10 keeps its level: the train that left at 22:58 is on its way', () => {
  const day = buildDayProfile([hour(17, 63642, 22), hour(22, 18745, 8), hour(23, 6122, 0)]);
  assert.deepEqual([day.hours[23].state, day.hours[23].passengers], ['quiet', 6122]);
  assert.deepEqual(adviseNow(day, 23, null), { kind: 'none' }); // neither "no service" nor "a good time"
  assert.equal(findQuieterHour(day, 22), null);
});

test('34 at 16:30 keeps its level: it stands for the whole Metrobüs, and other codes run', () => {
  const day = buildDayProfile([hour(16, 54519, null, null), hour(18, 77299, 3, true)]); // the engine calls its own 0 unknown
  assert.deepEqual([day.hours[16].state, day.hours[16].passengers], ['busy', 54519]);
  assert.deepEqual(adviseNow(day, 16, ['17:02']), { kind: 'noBetterSoon' });
});

test('a public holiday, whose timetable is an estimate, keeps every level', () => {
  const day = buildDayProfile([hour(8, 1000, null, null), hour(10, 100, 1, true)], []);
  assert.deepEqual([day.hours[8].state, day.hours[8].tripsPerHour], ['peak', null]);
  assert.equal(day.hours[8].passengers, 1000);
});

test('the hour goes by the direction looked at when its timetable is known, until its last bus has arrived', () => {
  assert.equal(allOfToday({ times: null, late: [10] }), null);
  assert.deepEqual(allOfToday({ times: [485, 485], late: [10] }), [10, 485]);
  const day = buildDayProfile(Array.from({ length: 24 }, (_, h) => hour(h, 1000, 4, true, 61)), [599, 840]);
  assert.deepEqual(day.hours.filter((h) => h.state === 'closed').map((h) => h.hour), [2, 3, 4, 5, 6, 7, 8, 12, 13, 16, 17, 18, 19, 20, 21, 22, 23]);
  assert.deepEqual([day.hours[9].tripsPerHour, day.hours[10].tripsPerHour], [4, 0]);
  assert.deepEqual(adviseNow(day, 10, ['14:00']), { kind: 'departure', time: '14:00' });
  assert.equal(day.hours[0].state, 'peak'); // one of last evening may be on its way; the engine knows
  assert.equal(buildDayProfile([hour(0, 10, 0, false, 61), hour(9, 1000, 1, true, 61)], [599]).hours[0].state, 'closed');
});

test('the clock hour decides: 15:58 before the 16:02 has no level', () => {
  const day = buildDayProfile([hour(14, 1000, 1, true), hour(15, 900, 0, false), hour(16, 800, 2, true)]);
  assert.equal(day.hours[15].state, 'closed');
  assert.deepEqual(adviseNow(day, 15, next([845, 962], 958)), { kind: 'departure', time: '16:02' });
  assert.equal(forecastAt(day, '16:02', 15).passengers, 800);
});

test('a departure after midnight, in an hour without a forecast, or behind an unknown hour shows none', () => {
  const day = buildDayProfile([hour(0, 300, 1, true), hour(16, 1000, 0, false), hour(23, 100, 0, false)]);
  assert.deepEqual(adviseNow(day, 23, next([1450], 1390)), { kind: 'departure', time: '00:10' });
  assert.equal(forecastAt(day, '00:10', 23), null);
  assert.equal(forecastAt(day, '18:00', 16), null);
  assert.equal(nextDepartureHour(day, 16), null);
  assert.equal(nextDepartureHour(buildDayProfile([hour(8, 9, 0, false), hour(9, 9, null, null), hour(10, 9, 2, true)]), 8), null);
});
