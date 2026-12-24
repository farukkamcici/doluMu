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
