/** One direction of today's timetable, in minutes after today's midnight in Istanbul. */
export interface DayTimes {
  /** Trips after the coming midnight included (1440 and more). Null when today's are unknown and only last night's are known. */
  times: number[] | null;
  /** What yesterday's timetable still has after midnight. */
  late: number[];
}

export interface Departure {
  label: string;
  minutes: number;
}

const departures = (minutes: number[]): Departure[] =>
  [...new Set(minutes)]
    .sort((a, b) => a - b)
    .map((m) => ({ label: `${String(Math.floor(m / 60) % 24).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`, minutes: m }));

/** The whole timetable, each minute once. */
export const wholeDay = ({ times }: DayTimes) => departures(times ?? []);

/** How many leave in each clock hour of today, last night's after midnight included. Null when today's timetable is unknown. */
export function perHour({ times, late }: DayTimes): number[] | null {
  if (!times) return null;
  const hours = Array<number>(24).fill(0);
  for (const { minutes } of departures([...late, ...times])) if (minutes < 1440) hours[Math.floor(minutes / 60)]++;
  return hours;
}

/** What is still to come: the rest of last night, then today. Null when nothing of it is left and today's are unknown: that is not "no more". */
export function coming({ times, late }: DayTimes, now: number): Departure[] | null {
  const left = departures([...late, ...(times ?? [])]).filter((d) => d.minutes >= now);
  return left.length || times ? left : null;
}

/** Bus directions of a line page. One that İETT does not run any more has none, whatever timetable is still at hand. */
export function shownDirections<D extends string>(all: D[], retired: boolean, stops: (d: D) => number, day: (d: D) => DayTimes | null | undefined): D[] {
  if (retired) return [];
  const live = all.filter((d) => stops(d) > 0);
  return live.length ? live : all.filter((d) => (day(d)?.times?.length ?? 0) > 0);
}

/** "in 5 min" for the next hour, then the time itself: the first departure of the morning is five hours away. */
export const soon = (inMin: number) => inMin < 60;
