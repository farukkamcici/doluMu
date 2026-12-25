'use client';
import { useEffect, useState } from 'react';
import { useQueries, useQuery } from '@tanstack/react-query';
import type { HourState } from '@/lib/crowd';
import type { DayTimes } from '@/lib/departures';
import { arrivalsCurrent } from './arrivals';
import type {
  BusLineDetail,
  BusLineInfo,
  BusStop,
  EquipmentOutage,
  Fare,
  ParkingLot,
  MetroStatus,
} from './types';

const MINUTE = 60_000;

async function get<T>(path: string): Promise<T> {
  const res = await fetch(path);
  if (!res.ok) throw new Error(`${res.status} ${path}`);
  return res.json() as Promise<T>;
}

async function getOrNull<T>(path: string): Promise<T | null> {
  const res = await fetch(path);
  if (res.status === 404) return null;
  if (!res.ok) throw new Error(`${res.status} ${path}`);
  return res.json() as Promise<T>;
}

// Live data is an enhancement: every hook fails quietly (one retry) and the UI falls back.
const quiet = { retry: 1, refetchOnWindowFocus: false } as const;
// These still come from the website's own live server, which İBB does not answer: asking twice only costs time.
const unlikely = { retry: false, refetchOnWindowFocus: false } as const;

interface AppStatus {
  disruptions: MetroStatus['disruptions'];
  outages: EquipmentOutage[];
  equipment: NonNullable<MetroStatus['equipment']>['totals'];
  announcements: MetroStatus['announcements'];
  fetchedAt: string;
}

export const useMetroStatus = () =>
  useQuery({
    queryKey: ['live', 'metro-status'],
    queryFn: async (): Promise<MetroStatus> => {
      const { disruptions, outages, equipment, announcements, fetchedAt } = await get<AppStatus>('/api/app/status');
      return { disruptions, announcements, fetchedAt, equipment: equipment.length ? { totals: equipment, outages } : null };
    },
    staleTime: 2 * MINUTE,
    refetchInterval: 2 * MINUTE,
    ...quiet,
  });

export interface Board {
  date: string;
  hour: number;
  /** Level now, and in the next hour when it differs. */
  lines: Record<string, { state: HourState; next: HourState | null }>;
}

/** Every network line's level right now, in one answer. */
export const useBoard = () =>
  useQuery({ queryKey: ['live', 'board'], queryFn: () => get<Board>('/api/app/board'), staleTime: 5 * MINUTE, refetchInterval: 5 * MINUTE, ...quiet });

export interface CityContext {
  weather: { temp: number; code: number } | null;
  /** City-wide traffic index, percent. */
  traffic: number | null;
}

export const useCityContext = () =>
  useQuery({ queryKey: ['live', 'context'], queryFn: () => get<CityContext>('/api/app/context'), staleTime: 5 * MINUTE, refetchInterval: 5 * MINUTE, ...quiet });

/** Planned departures of one day; `date` is the day in Istanbul they are for. */
interface OfDay {
  date: string;
}
export interface LineTimes extends OfDay {
  /** Null when no timetable is known for that day. */
  G: DayTimes | null;
  D: DayTimes | null;
  /** The hours of the day in which it is known that no bus is on its way; null: not known. Missing in answers of an older app API. */
  idle?: Record<'G' | 'D' | 'line', number[] | null>;
}
interface StationTimes extends OfDay {
  directions: (DayTimes & { id: number; line: string; towards: string })[];
}

/** Right after midnight a cache may still answer with yesterday's; that is asked again and not shown. */
const ofDay = <T extends OfDay>(date: string, path: string) => ({
  queryFn: () => get<T>(path),
  staleTime: 30 * MINUTE,
  refetchInterval: (query: { state: { data?: T } }) => (query.state.data && query.state.data.date !== date ? MINUTE : false),
  select: (answer: T) => (answer.date === date ? answer : null),
  ...quiet,
});

/** Today's timetable of a bus line. */
export const useLineTimes = (code: string, date: string, enabled = true) =>
  useQuery({
    queryKey: ['live', 'line-times', code, date],
    enabled,
    ...ofDay<LineTimes>(date, `/api/app/lines/${encodeURIComponent(code)}/times`),
  });

/** Today's trains per direction for Metro İstanbul station ids (one per line at a transfer). */
export function useStationTimes(stationIds: number[], date: string) {
  return useQueries({
    queries: stationIds.map((id) => ({
      queryKey: ['live', 'station-times', id, date],
      ...ofDay<StationTimes>(date, `/api/app/trains/${id}`),
    })),
    combine: (results) => ({
      data: results.flatMap((r, i) => (r.data ? [{ station: stationIds[i], directions: r.data.directions }] : [])),
      loading: results.some((r) => r.isLoading),
    }),
  });
}

export const useFares = (enabled = true) =>
  useQuery({ queryKey: ['live', 'fares'], queryFn: () => get<Fare[]>('/api/app/fares'), staleTime: 24 * 60 * MINUTE, enabled, ...quiet });

/** Every line İETT currently runs (current names, fare tariff). */
export const useBusRegistry = (enabled = true) =>
  useQuery({ queryKey: ['live', 'bus-lines'], queryFn: () => get<BusLineInfo[]>('/api/live/bus/lines'), staleTime: 6 * 60 * MINUTE, enabled, ...unlikely });

interface AppLine {
  code: string;
  name: string;
  retired: boolean;
  directions: { dir: 'G' | 'D'; towards: string; stops: BusStop[] }[];
  facts: { lengthKm: number | null; twoFares: boolean };
}

/** A bus line as İETT runs it today; null when nobody knows the line. */
export const useBusLine = (code: string | null) =>
  useQuery({
    queryKey: ['live', 'bus-line', code],
    queryFn: async (): Promise<BusLineDetail | null> => {
      const line = await getOrNull<AppLine>(`/api/app/lines/${encodeURIComponent(code!)}`);
      if (!line) return null;
      return {
        info: { code: line.code, name: line.name, tariff: line.facts.twoFares ? '2 BİLETLİ' : null, lengthKm: line.facts.lengthKm },
        retired: line.retired,
        directions: Object.fromEntries(line.directions.map((d) => [d.dir, { name: d.towards, stops: d.stops }])),
      };
    },
    enabled: !!code,
    staleTime: 10 * MINUTE,
    ...quiet,
  });

export interface StopPage {
  code: string;
  name: string;
  district: string;
  lat: number;
  lng: number;
  sheltered: boolean;
  smart: boolean;
  accessible: boolean;
  lines: {
    code: string;
    dir: 'G' | 'D';
    name: string;
    towards: string;
    terminus: boolean;
    /** Null when nothing is coming; `minutes` null when nobody can say. */
    arrival: { minutes: number | null } | null;
    level: HourState | null;
  }[];
}

/** A stop with its lines, next buses and levels, soonest bus first; null when there is no such stop. */
export function useStop(code: string) {
  const page = useQuery({
    queryKey: ['live', 'stop', code],
    queryFn: () => getOrNull<StopPage>(`/api/app/stops/${encodeURIComponent(code)}`),
    staleTime: 25_000,
    refetchInterval: 30_000,
    ...quiet,
    refetchOnWindowFocus: true,
  });
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), 5_000);
    return () => window.clearInterval(id);
  }, []);
  return { stop: page.data, failed: page.isError, arrivalsCurrent: arrivalsCurrent(page.dataUpdatedAt, page.isError, now) };
}

export const useParking = (enabled = true) =>
  useQuery({ queryKey: ['live', 'parking'], queryFn: () => get<ParkingLot[]>('/api/live/parking'), staleTime: 5 * MINUTE, enabled, ...unlikely });

export interface StopIndexEntry {
  code: string;
  name: string;
  lat: number;
  lng: number;
  district: string;
  lines: { code: string; dir: 'G' | 'D' }[];
  sheltered: boolean;
  /** Real-time arrival display at the stop. */
  smart: boolean;
  accessible: boolean;
}

export interface RailRidership {
  year: number;
  /** Median weekday entries by Metro İstanbul station id. */
  metro: Record<string, number>;
  /** …and by Marmaray station order. */
  marmaray: Record<string, number>;
}

/** Static per-station entries (scripts/build-rail-ridership.mjs), ~3 KB. */
export const useRailRidership = (enabled = true) =>
  useQuery({ queryKey: ['rail-ridership'], queryFn: () => get<RailRidership>('/data/rail_ridership.json'), enabled, staleTime: Infinity, retry: 1 });

/** Static stop → lines index (scripts/build-bus-stops.mjs). ~280 KB gzipped, loaded on demand. */
export const useBusStops = (enabled = true) =>
  useQuery({
    queryKey: ['bus-stops'],
    queryFn: async () => {
      const raw = await get<{ stops: [string, string, number, number, string, string, number?][] }>('/data/bus_stops.json');
      return raw.stops.map<StopIndexEntry>(([code, name, lat, lng, district, lines, flags = 0]) => ({
        code,
        name,
        lat,
        lng,
        district,
        lines: lines
          .split(' ')
          .filter(Boolean)
          .map((l) => {
            const [line, dir] = l.split(':');
            return { code: line, dir: dir === 'D' ? 'D' : 'G' };
          }),
        sheltered: (flags & 1) > 0,
        smart: (flags & 2) > 0,
        accessible: (flags & 4) > 0,
      }));
    },
    enabled,
    staleTime: Infinity,
  });
