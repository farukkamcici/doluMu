/** One direction of today's timetable, in minutes after today's midnight in Istanbul. */
export interface DayTimes {
  /** Trips after the coming midnight included (1440 and more). */
  times: number[];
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
export const wholeDay = ({ times }: DayTimes) => departures(times);

/** What is still to come: the rest of last night, then today. */
export const coming = ({ times, late }: DayTimes, now: number) => departures([...late, ...times]).filter((d) => d.minutes >= now);

const NIGHT_ENDS = 180;

/** Before 03:00 only trains within three hours count: the first one of the morning is not "the next train" of the night. */
export const comingTrains = (day: DayTimes, now: number) =>
  coming(day, now).filter((d) => now >= NIGHT_ENDS || d.minutes - now <= NIGHT_ENDS);
