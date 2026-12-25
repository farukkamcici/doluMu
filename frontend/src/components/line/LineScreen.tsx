'use client';
import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { useSearchParams } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { Info } from 'lucide-react';
import { AppBar } from '@/components/app/AppBar';
import { Segmented } from '@/components/primitives/Segmented';
import { Skeleton } from '@/components/primitives/Skeleton';
import { buttonVariants } from '@/components/primitives/Button';
import { LineBadge } from '@/components/transit/LineBadge';
import { MapPanel } from '@/components/map/MapPanel';
import { SearchButton } from '@/components/search/SearchButton';
import { StationSheet } from '@/components/station/StationSheet';
import { LineDisruption } from '@/components/live/LineDisruption';
import { useLineDisruptions } from '@/components/live/outages';
import { Link, useRouter } from '@/i18n/routing';
import { ApiError, type Direction } from '@/lib/api';
import { buildDayProfile } from '@/lib/crowd';
import { RAIL_COLORS, isMetroTopologyLine, modeOf } from '@/lib/lines';
import { NETWORK_CODES, lineEntries, lineStations, type NetworkLine, type NetworkStation } from '@/lib/network';
import { useForecast, useLine, useLineStatus } from '@/lib/queries';
import { routeThroughStops, useBusRoutes } from '@/lib/live/routes';
import { useBusLine, useLineTimes, useRailRidership } from '@/lib/live/client';
import { allOfToday, coming, shownDirections } from '@/lib/departures';
import { addDays, parseClock } from '@/lib/time';
import { usePrefs } from '@/store/prefs';
import { useNow } from '@/hooks/useNow';
import { useLineName } from '@/hooks/useLineName';
import { useNetwork } from '@/hooks/useNetwork';
import { useIsDesktop } from '@/hooks/useIsDesktop';
import { NowCard } from './NowCard';
import { ForecastCard, type Day } from './ForecastCard';
import { ScheduleCard } from './ScheduleCard';
import { DetailsCard } from './DetailsCard';
import { AlertsBanner } from './AlertsBanner';
import { StationStrip } from './StationStrip';
import { BusStops } from './BusStops';
import { LineFacts } from './LineFacts';
import { FavoriteButton, ShareButton } from './LineActions';

const DIRECTIONS: Direction[] = ['G', 'D'];

/** Keeps direction/day in the URL so a line view can be shared and survives reloads. */
function useUrlState() {
  const params = useSearchParams();
  const [dir, setDir] = useState<Direction | null>(() => {
    const value = params.get('dir');
    return value === 'G' || value === 'D' ? value : null;
  });
  const [day, setDay] = useState<Day>(() => (params.get('day') === 'tomorrow' ? 'tomorrow' : 'today'));

  useEffect(() => {
    const next = new URLSearchParams(window.location.search);
    if (dir) next.set('dir', dir);
    else next.delete('dir');
    if (day === 'tomorrow') next.set('day', day);
    else next.delete('day');
    const query = next.toString();
    window.history.replaceState(window.history.state, '', `${window.location.pathname}${query ? `?${query}` : ''}`);
  }, [dir, day]);

  return { dir, setDir, day, setDay };
}

/** Full-bleed section separated by hairlines (no floating cards). */
function Block({ children }: { children: ReactNode }) {
  return <section className="border-b border-line bg-card">{children}</section>;
}

export function LineScreen({ code }: { code: string }) {
  const t = useTranslations('line');
  const tb = useTranslations('bus');
  const tm = useTranslations('modes');
  const tc = useTranslations('common');
  const router = useRouter();
  const now = useNow();
  const desktop = useIsDesktop();
  const pushRecent = usePrefs((s) => s.pushRecent);
  const { dir, setDir, day, setDay } = useUrlState();
  const [pickedHour, setPickedHour] = useState<number | null>(null);
  const [station, setStation] = useState<NetworkStation | null>(null);
  const [flyTo, setFlyTo] = useState<{ lat: number; lng: number; zoom?: number } | null>(null);

  // The forecast DB knows lines from 2022–24 ridership; İETT's current list knows today's lines.
  const line = useLine(code);
  const rail = isMetroTopologyLine(code) || code === 'M1' || code === 'MARMARAY';
  const busLive = useBusLine(rail ? null : code);
  const liveInfo = busLive.data?.info ?? null;
  const inDb = line.isSuccess;
  // Rail codes win: İETT also runs replacement buses under metro codes (e.g. "M7 NURTEPE - MECIDIYEKÖY").
  const mode = rail ? 'rail' : modeOf(code, line.data?.transport_type_id ?? (liveInfo ? 1 : null));
  const busLike = mode === 'bus' || mode === 'metrobus';
  const dbMissing = line.error instanceof ApiError && line.error.status === 404;
  const notFound = dbMissing && !rail && !liveInfo && !busLive.isLoading;
  const retired = busLike && !!busLive.data?.retired;

  const times = useLineTimes(code, now.date, busLike && (inDb || !!liveInfo));
  const directions = useMemo(() => {
    if (!busLike) return [];
    return shownDirections(DIRECTIONS, retired, (d) => busLive.data?.directions[d]?.stops.length ?? 0, (d) => times.data?.[d]);
  }, [busLike, retired, busLive.data, times.data]);
  const direction: Direction | null = busLike ? (dir && directions.includes(dir) ? dir : directions[0] ?? null) : null;

  const today = direction ? times.data?.[direction] : null;
  const departures = times.isLoading || (busLike && busLive.isLoading) ? undefined : ((today && coming(today, now.minutes)?.map((d) => d.label)) ?? null);

  // One direction of 34 says nothing about the whole Metrobüs, which its forecast is for.
  const leaving = useMemo(() => (today && !NETWORK_CODES.includes(code) ? allOfToday(today) : null), [today, code]);

  const date = day === 'today' ? now.date : addDays(now.date, 1);
  // Asked together with the line itself, not after it: one round trip less before the page says anything.
  const known = dbMissing ? null : code;
  const forecast = useForecast(known, date, direction);
  const todayForecast = useForecast(known, now.date, direction);
  const status = useLineStatus(known, direction);
  const routes = useBusRoutes(busLike ? code : null);
  const ridership = useRailRidership(!busLike);
  const network = useNetwork();
  const metroLine = network.metro?.lines.find((l) => l.code === (code === 'M1' ? 'M1A' : code)) ?? null;
  const firstTrain = metroLine?.firstTime && (parseClock(metroLine.firstTime) ?? 0) > now.minutes ? metroLine.firstTime : null;
  const disruptions = useLineDisruptions(code);

  const profile = useMemo(() => (forecast.data ? buildDayProfile(forecast.data, day === 'today' ? leaving : null) : null), [forecast.data, day, leaving]);
  const todayProfile = useMemo(() => (todayForecast.data ? buildDayProfile(todayForecast.data, leaving) : null), [todayForecast.data, leaving]);

  const liveDirection = direction ? busLive.data?.directions[direction] : undefined;

  // Map: the rail network for context, this line on top. Buses: İETT's real road geometry of the
  // main variant for the chosen direction (falls back to joining the stops), and the stops.
  const ownRoute = useMemo(
    () => (busLike ? routeThroughStops(routes.data, direction, liveDirection?.stops ?? []) : null),
    [busLike, routes.data, direction, liveDirection],
  );
  const mapLines = useMemo<NetworkLine[]>(() => {
    if (!busLike) return network.lines;
    const segments: [number, number][][] = ownRoute?.coords.length
      ? [ownRoute.coords]
      : [(liveDirection?.stops ?? []).map((s) => [s.lng, s.lat] as [number, number])];
    const own: NetworkLine = { code, id: code, color: null, style: 'brt', segments: segments.filter((p) => p.length > 1) };
    return [...network.lines.filter((l) => l.code !== code), own];
  }, [busLike, network.lines, ownRoute, code, liveDirection]);

  const ownStations = useMemo<NetworkStation[]>(() => {
    if (busLike) {
      return (liveDirection?.stops ?? []).map((s) => ({
        id: `stop-${s.code}`,
        name: s.name,
        lat: s.lat,
        lng: s.lng,
        lines: [code],
        metroIds: [],
      }));
    }
    return lineStations(code, network.metro, network.marmaray, network.stations);
  }, [busLike, liveDirection, code, network.metro, network.marmaray, network.stations]);

  const entries = useMemo(
    () => (busLike ? null : lineEntries(code, ownStations, network.metro, ridership.data)),
    [busLike, code, ownStations, network.metro, ridership.data],
  );
  const widths = useMemo(() => ({ [code]: 5 }), [code]);

  useEffect(() => {
    if (inDb || liveInfo) pushRecent(code);
  }, [inDb, liveInfo, code, pushRecent]);

  const selectedHour = pickedHour ?? now.hour;
  const name = useLineName(code, line.data);
  const color = RAIL_COLORS[code] ?? null;

  const selectStation = (s: NetworkStation) => {
    if (s.id.startsWith('stop-')) {
      router.push(`/stop/${s.id.slice(5)}`);
      return;
    }
    setStation(s);
    if (Number.isFinite(s.lat)) setFlyTo({ lat: s.lat, lng: s.lng, zoom: 14.5 });
  };

  if (notFound) {
    return (
      <>
        <AppBar />
        <main className="mx-auto max-w-xl px-4 py-10">
          <p className="font-display text-3xl font-bold">{t('notFoundTitle')}</p>
          <p className="mt-2 text-fg-muted">{t('notFoundBody', { code })}</p>
          <Link href="/" className={buttonVariants({ variant: 'primary', size: 'md', className: 'mt-6' })}>
            {tc('home')}
          </Link>
        </main>
      </>
    );
  }

  const map = (
    <MapPanel
      className="h-[38vh] min-h-[260px] lg:h-dvh"
      expandable={!desktop}
      embedded={!desktop}
      lines={mapLines}
      stations={ownStations}
      widths={widths}
      focus={code}
      alerts={disruptions.length ? [code] : []}
      flyTo={flyTo}
      onLineClick={(c) => c !== code && router.push(`/line/${encodeURIComponent(c)}`)}
      onStationClick={selectStation}
    />
  );

  const loadingHeader = line.isLoading && !liveInfo;

  return (
    <div className="lg:grid lg:h-dvh lg:grid-cols-[minmax(0,34rem)_minmax(0,1fr)]">
      <div className="lg:h-dvh lg:overflow-y-auto lg:border-r lg:border-line">
        <AppBar
          actions={
            <>
              <SearchButton />
              <ShareButton title={`${code} · DoluMu`} />
              <FavoriteButton code={code} />
            </>
          }
        />

        <header className="flex items-center gap-3 px-4 pb-4 pt-1 sm:px-5">
          <LineBadge code={code} typeId={rail ? 2 : (line.data?.transport_type_id ?? (liveInfo ? 1 : null))} size="lg" />
          <div className="min-w-0 flex-1">
            {loadingHeader ? (
              <div className="space-y-2">
                <Skeleton className="h-5 w-48" />
                <Skeleton className="h-4 w-20" />
              </div>
            ) : (
              <>
                <h1 className="font-display text-[22px] font-bold leading-tight tracking-tight">{liveInfo?.name || name || code}</h1>
                <p className="text-sm text-fg-muted">{tm(mode)}</p>
              </>
            )}
          </div>
        </header>

        {!desktop ? map : null}

        <div className="border-t border-line">
          {line.isError && !dbMissing ? <p className="px-4 py-4 text-sm text-fg-muted sm:px-5">{t('loadError')}</p> : null}

          {retired ? (
            <p className="flex gap-2 border-b border-line bg-warn-soft px-4 py-3 text-sm sm:px-5">
              <Info className="mt-0.5 h-4 w-4 shrink-0 text-signal" />
              {tb('notRunning')}
            </p>
          ) : null}

          {directions.length > 1 ? (
            <div className="border-b border-line bg-card px-4 py-3 sm:px-5">
              <Segmented
                label={t('direction')}
                value={direction ?? 'G'}
                onChange={(d) => setDir(d)}
                options={directions.map((d) => {
                  const end = busLive.data?.directions[d]?.name;
                  const label = end ? t('towards', { stop: end }) : d === 'G' ? t('outbound') : t('inbound');
                  return { value: d, label, title: label };
                })}
              />
            </div>
          ) : null}

          <LineDisruption code={code} />
          <AlertsBanner status={status.data} code={code} />

          {inDb || line.isLoading ? (
            <>
              <Block>
                <NowCard
                  profile={todayProfile}
                  loading={line.isLoading || todayForecast.isLoading}
                  now={now}
                  nextServiceTime={status.data?.status === 'OUT_OF_SERVICE' ? status.data.next_service_time : firstTrain}
                  rail={rail}
                  coming={departures}
                  onPickHour={(hour) => {
                    setPickedHour(hour);
                    setDay('today');
                  }}
                  onShowTomorrow={() => {
                    setDay('tomorrow');
                    setPickedHour(null);
                  }}
                />
              </Block>
              <Block>
                <ForecastCard
                  day={day}
                  onDayChange={setDay}
                  profile={profile}
                  loading={line.isLoading || forecast.isLoading}
                  error={forecast.error}
                  onRetry={() => forecast.refetch()}
                  selectedHour={selectedHour}
                  onSelectHour={setPickedHour}
                  currentHour={day === 'today' ? now.hour : null}
                  color={color}
                />
              </Block>
            </>
          ) : (
            <Block>
              <div className="px-4 py-5 sm:px-5">
                <p className="font-display text-2xl font-bold">{tb('newLineTitle')}</p>
                <p className="mt-1 text-sm text-fg-muted">{tb('newLineBody')}</p>
              </div>
            </Block>
          )}

          {busLike && liveDirection ? (
            <Block>
              <BusStops direction={liveDirection} />
            </Block>
          ) : null}

          {busLike || mode === 'ferry' ? (
            <Block>
              <ScheduleCard
                code={code}
                mode={mode}
                day={(direction && times.data?.[direction]) ?? null}
                loading={(line.isLoading && !liveInfo) || times.isLoading}
                from={liveDirection?.stops[0]?.name ?? null}
                nowMinutes={now.minutes}
              />
            </Block>
          ) : null}

          {!busLike && ownStations.length > 1 ? (
            <Block>
              <StationStrip
                code={code}
                color={color ?? 'rgb(var(--fg))'}
                stations={ownStations}
                entries={entries}
                entriesYear={ridership.data?.year ?? null}
                onSelect={selectStation}
              />
            </Block>
          ) : null}

          <Block>
            <LineFacts
              metroLine={metroLine}
              busInfo={liveInfo}
              busTrip={
                // The planned running time only holds while the variant still matches today's stops.
                ownRoute?.variant?.durationS && ownRoute.coverage >= 0.95 ? ownRoute.variant.durationS / 60 : null
              }
            />
          </Block>

          {inDb ? (
            <Block>
              <DetailsCard code={code} point={profile?.hours[selectedHour] ?? null} />
            </Block>
          ) : null}

          <div className="pb-12" />
        </div>
      </div>

      {desktop ? <div className="lg:sticky lg:top-0 lg:h-dvh">{map}</div> : null}

      <StationSheet station={station} onClose={() => setStation(null)} hour={now.hour} />
    </div>
  );
}
