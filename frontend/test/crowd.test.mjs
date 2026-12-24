import assert from 'node:assert/strict';
import { test } from 'node:test';
import { buildDayProfile, findQuieterHour } from '../src/lib/crowd.ts';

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
