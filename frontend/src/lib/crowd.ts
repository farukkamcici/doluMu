import type { HourlyForecast } from './api';

/**
 * Crowd level relative to the line's own busiest hour of the day (Google "Popular times" style).
 * The API's occupancy_pct depends on weak capacity estimates and saturates at 100% for many
 * lines, so it cannot answer "when is it quieter?". See DESIGN.md.
 */
export type CrowdLevel = 'quiet' | 'normal' | 'busy' | 'peak';
export type HourState = CrowdLevel | 'closed' | 'nodata';

export const LEVELS: CrowdLevel[] = ['quiet', 'normal', 'busy', 'peak'];

const THRESHOLDS: [number, CrowdLevel][] = [
  [0.85, 'peak'],
  [0.65, 'busy'],
  [0.4, 'normal'],
];

function levelFor(ratio: number): CrowdLevel {
  for (const [min, level] of THRESHOLDS) if (ratio >= min) return level;
  return 'quiet';
}

export interface HourPoint {
  hour: number;
  state: HourState;
  /** 0–1, share of the day's busiest hour. Null when out of service or without data. */
  ratio: number | null;
  /** Null also in an hour with departures and a forecast under half a rider: it has a level, but no number. */
  passengers: number | null;
  occupancyPct: number | null;
  capacity: number | null;
  tripsPerHour: number | null;
  vehicleCapacity: number | null;
}

export interface DayProfile {
  hours: HourPoint[];
  /** False when the model has nothing for this line (all hours zero or missing). */
  hasData: boolean;
  peakPassengers: number;
  serviceHours: number[];
}

export function buildDayProfile(forecast: HourlyForecast[] | undefined): DayProfile {
  const byHour = new Map((forecast ?? []).map((f) => [f.hour, f]));
  // Under half a rider is no number to show; what such an hour says is decided by its departures (`emptyHour`).
  const inService = (f?: HourlyForecast) =>
    !!f && f.in_service && f.crowd_level !== 'Out of Service' && (f.predicted_value ?? 0) >= 0.5;

  const peakPassengers = Math.max(0, ...[...byHour.values()].filter(inService).map((f) => f.predicted_value!));
  // The model returns zeros all day for lines it has no history for.
  const hasData = peakPassengers > 0;

  // The engine counts one trip in every hour of the day when it knows no timetable. That is no departure anybody planned.
  const invented = byHour.size === 24 && [...byHour.values()].every((f) => f.trips_per_hour === 1);
  /** "No service" only where nothing leaves by a known count, or outside a line's service hours: few riders do not prove it. */
  const emptyHour = (f?: HourlyForecast): HourState => {
    if (!f) return 'nodata';
    const running = f.in_service && f.crowd_level !== 'Out of Service';
    const trips = invented ? null : f.trips_per_hour;
    if (trips == null) return running ? 'nodata' : 'closed';
    if (trips === 0) return 'closed';
    return running && hasData && f.predicted_value != null ? 'quiet' : 'nodata';
  };

  const hours: HourPoint[] = Array.from({ length: 24 }, (_, hour) => {
    const f = byHour.get(hour);
    const base = {
      hour,
      occupancyPct: f?.occupancy_pct ?? null,
      capacity: f?.max_capacity ?? null,
      tripsPerHour: f?.trips_per_hour ?? null,
      vehicleCapacity: f?.vehicle_capacity ?? null,
    };
    if (!inService(f)) {
      const state = emptyHour(f);
      // A level without riders: a bar of its own, but never the quieter hour that is advised ("100% calmer").
      return { ...base, state, ratio: state === 'quiet' ? f!.predicted_value! / peakPassengers : null, passengers: null };
    }
    if (!hasData) return { ...base, state: 'nodata', ratio: null, passengers: null };
    const passengers = Math.max(0, f!.predicted_value ?? 0);
    const ratio = passengers / peakPassengers;
    return { ...base, state: levelFor(ratio), ratio, passengers };
  });

  return {
    hours,
    hasData,
    peakPassengers,
    serviceHours: hours.filter((h) => h.state !== 'closed' && h.state !== 'nodata').map((h) => h.hour),
  };
}

interface QuieterSuggestion {
  hour: number;
  /** How much quieter than now, 0–1. */
  drop: number;
  level: CrowdLevel;
}

/** Quietest in-service hour within the next `window` hours, if meaningfully quieter than now. */
export function findQuieterHour(
  profile: DayProfile,
  fromHour: number,
  window = 3,
  minDrop = 0.15,
): QuieterSuggestion | null {
  const current = profile.hours[fromHour];
  if (!current?.passengers) return null;

  let best: HourPoint | null = null;
  for (let h = fromHour + 1; h <= Math.min(23, fromHour + window); h++) {
    const candidate = profile.hours[h];
    // Riders without a departure sit in buses that left before: nobody can choose that hour. Unknown (null) stays allowed.
    if (candidate.passengers == null || candidate.tripsPerHour === 0) continue;
    if (!best || candidate.passengers < best.passengers!) best = candidate;
  }
  if (!best || best.passengers == null) return null;

  const drop = 1 - best.passengers / current.passengers;
  if (drop < minDrop) return null;
  return { hour: best.hour, drop, level: best.state as CrowdLevel };
}

export type NowAdvice =
  | { kind: 'departure'; time: string }
  | { kind: 'noMoreToday' | 'departureUnknown' | 'goodTime' | 'noBetterSoon' }
  | { kind: 'quieter'; quieter: QuieterSuggestion };

/**
 * The one line of advice under "right now". An hour in which nothing leaves is never a good time, however few riders it has:
 * then the next departure counts, as in an hour without data. Unknown trips (null) are not none.
 * `coming`: the planned departures still to come; empty when today has no more, null when they are unknown.
 */
export function adviseNow(profile: DayProfile, hour: number, coming: string[] | null): NowAdvice {
  const point = profile.hours[hour];
  if (point.tripsPerHour === 0 || point.state === 'nodata') {
    if (!coming) return { kind: 'departureUnknown' };
    return coming.length ? { kind: 'departure', time: coming[0] } : { kind: 'noMoreToday' };
  }
  const quieter = findQuieterHour(profile, hour);
  if (quieter) return { kind: 'quieter', quieter };
  return { kind: point.state === 'quiet' || point.state === 'normal' ? 'goodTime' : 'noBetterSoon' };
}
