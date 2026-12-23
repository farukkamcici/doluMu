'use client';
import { coming, type Departure } from '@/lib/departures';
import { forecastCode } from '@/lib/network';
import { useNow } from '@/hooks/useNow';
import { useStationTimes } from './client';

export interface TrainRow {
  key: string;
  /** Forecast/line-page code (M1A and M1B → M1). */
  line: string;
  towards: string;
  next: Departure[];
  /** Minutes until `next[0]`. */
  inMin: number | null;
}

/** Upcoming trains per line and direction for Metro İstanbul station ids. */
export function useNextTrains(stationIds: number[], count = 3) {
  const now = useNow();
  const { data, loading } = useStationTimes(stationIds, now.date);
  const rows: TrainRow[] = data.flatMap(({ station, directions }) =>
    directions.flatMap((d) => {
      const next = coming(d, now.minutes)?.slice(0, count);
      if (!next) return [];
      return [{
        key: `${station}-${d.id}`,
        line: forecastCode(d.line),
        towards: d.towards,
        next,
        inMin: next.length ? next[0].minutes - now.minutes : null,
      }];
    }),
  );
  return { rows, loading };
}
