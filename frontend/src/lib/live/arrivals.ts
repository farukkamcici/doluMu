/** An answer older than this no longer says when the bus comes; it is asked for every 30 seconds. */
const MAX_AGE_MS = 60_000;

/** Whether the minutes in the last answer may still be shown. The age also covers a request that hangs and a phone without a network. */
export const arrivalsCurrent = (updatedAt: number, refreshFailed: boolean, now: number) =>
  !refreshFailed && now - updatedAt <= MAX_AGE_MS;
