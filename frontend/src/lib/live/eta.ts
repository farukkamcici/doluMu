import { mainVariant, type BusRoutes } from './routes';

type TripMinutes = Record<string, Record<string, number>>;

const VARIANT_RE = /_([GD])_D(\d+)$/;

/**
 * Minutes a full run of this direction takes when starting at `hour`: İETT's recorded running
 * times (same weekday last week, from the backend), else the planned running time.
 */
export function fullRunMinutes(tripMinutes: TripMinutes | undefined, routes: BusRoutes | undefined, dir: 'G' | 'D' | null, hour: number) {
  if (!dir) return null;
  const keys = Object.keys(tripMinutes ?? {}).filter((k) => VARIANT_RE.exec(k)?.[1] === dir);
  const key =
    keys.find((k) => k.endsWith(`_${dir}_D0`)) ??
    keys.sort((a, b) => Object.keys(tripMinutes![b]).length - Object.keys(tripMinutes![a]).length)[0];
  const byHour = key ? tripMinutes![key] : undefined;
  if (byHour) {
    for (const delta of [0, -1, 1, -2, 2]) {
      const value = byHour[String((hour + delta + 24) % 24)];
      if (value) return value;
    }
    const all = Object.values(byHour).sort((a, b) => a - b);
    if (all.length) return all[Math.floor(all.length / 2)];
  }
  const planned = mainVariant(routes, dir)?.durationS;
  return planned ? planned / 60 : null;
}
