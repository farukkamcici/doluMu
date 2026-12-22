// A bus that has long passed must not stay on the stop page when the refresh fails.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { arrivalsCurrent } from '../src/lib/live/arrivals.ts';

test('arrivals are shown only while the last answer is fresh and no refresh failed', () => {
  assert.equal(arrivalsCurrent(1_000_000, false, 1_030_000), true);
  assert.equal(arrivalsCurrent(1_000_000, true, 1_030_000), false);
  assert.equal(arrivalsCurrent(1_000_000, false, 1_061_000), false);
});
