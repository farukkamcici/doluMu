'use client';
import { useMemo } from 'react';
import { useTranslations } from 'next-intl';
import { BusFront, ChevronRight } from 'lucide-react';
import { AppBar } from '@/components/app/AppBar';
import { Skeleton } from '@/components/primitives/Skeleton';
import { buttonVariants } from '@/components/primitives/Button';
import { LineBadge } from '@/components/transit/LineBadge';
import { LevelPill } from '@/components/transit/LevelPill';
import { MapPanel } from '@/components/map/MapPanel';
import { SearchButton } from '@/components/search/SearchButton';
import { Link } from '@/i18n/routing';
import { useStop, type StopPage } from '@/lib/live/client';
import type { NetworkStation } from '@/lib/network';
import { useNetwork } from '@/hooks/useNetwork';
import { useIsDesktop } from '@/hooks/useIsDesktop';

/** The app API puts this in front of the name when the arrival is unknown (for app 1.0.0); here the dash says it. */
const UNKNOWN = 'Varış bilgisi yok · ';

/** One line calling at the stop: destination, when the next bus gets here, and crowd level now. */
function StopLineRow({ code, dir, name, towards, terminus, arrival, level, current }: StopPage['lines'][number] & { current: boolean }) {
  const t = useTranslations();
  const plain = name.startsWith(UNKNOWN) ? name.slice(UNKNOWN.length) : name;
  return (
    <Link
      href={`/line/${encodeURIComponent(code)}?dir=${dir}`}
      prefetch={false}
      className="flex items-center gap-3 border-b border-line px-4 py-3 hover:bg-card-hover sm:px-5"
    >
      <LineBadge code={code} typeId={1} />
      <span className="min-w-0 flex-1">
        <span className="block truncate text-[15px] font-medium leading-tight">{towards ? t('stop.towards', { stop: towards }) : plain}</span>
        <span className="mt-0.5 block truncate text-xs text-fg-muted">{plain}</span>
      </span>
      <span className="flex w-24 shrink-0 flex-col items-end gap-1">
        {terminus ? (
          <span className="text-xs text-fg-subtle">{t('stop.terminus')}</span>
        ) : !current ? (
          <span className="text-xs text-fg-subtle">—</span>
        ) : !arrival ? (
          <span className="text-xs text-fg-subtle">{t('bus.noneComing')}</span>
        ) : arrival.minutes === null ? (
          <span className="text-xs text-fg-subtle">—</span>
        ) : (
          <span className="flex items-center gap-1 font-display text-base font-bold tabular-nums text-signal">
            <BusFront className="h-3.5 w-3.5" />
            {arrival.minutes < 1 ? t('bus.arriving') : t('bus.eta', { min: arrival.minutes })}
          </span>
        )}
        {level && level !== 'nodata' ? <LevelPill state={level} className="text-xs" /> : null}
      </span>
      <ChevronRight className="h-4 w-4 shrink-0 text-fg-subtle" />
    </Link>
  );
}

export function StopScreen({ code }: { code: string }) {
  const t = useTranslations('stop');
  const tc = useTranslations('common');
  const tl = useTranslations('line');
  const desktop = useIsDesktop();
  const network = useNetwork();
  const { stop, failed, arrivalsCurrent } = useStop(code);

  const asStation = useMemo<NetworkStation[]>(
    () => (stop ? [{ id: `stop-${stop.code}`, name: stop.name, lat: stop.lat, lng: stop.lng, lines: [], metroIds: [] }] : []),
    [stop],
  );
  const { lat, lng } = stop ?? {};
  // By value: the stop is read again every 30 seconds, and the map must not jump back each time.
  const flyTo = useMemo(() => (lat !== undefined && lng !== undefined ? { lat, lng, zoom: 15.5 } : null), [lat, lng]);

  if (stop === null) {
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
      className="h-[34vh] min-h-[240px] lg:h-dvh"
      expandable={!desktop}
      embedded={!desktop}
      lines={network.lines}
      stations={asStation}
      focus="__stop__"
      flyTo={flyTo}
    />
  );

  return (
    <div className="lg:grid lg:h-dvh lg:grid-cols-[minmax(0,34rem)_minmax(0,1fr)]">
      <div className="lg:h-dvh lg:overflow-y-auto lg:border-r lg:border-line">
        <AppBar actions={<SearchButton />} />
        <header className="px-4 pb-4 pt-1 sm:px-5">
          <p className="eyebrow">
            {t('title')} · {code}
          </p>
          {stop ? (
            <>
              <h1 className="font-display text-[26px] font-bold leading-tight tracking-tight">{stop.name}</h1>
              <p className="text-sm text-fg-muted">
                {[
                  stop.district,
                  t('linesCount', { count: new Set(stop.lines.map((l) => l.code)).size }),
                  stop.sheltered ? t('sheltered') : null,
                  stop.smart ? t('smart') : null,
                  stop.accessible ? t('accessible') : null,
                ]
                  .filter(Boolean)
                  .join(' · ')}
              </p>
            </>
          ) : (
            <Skeleton className="mt-2 h-7 w-56" />
          )}
        </header>

        {!desktop ? map : null}

        <section className="border-y border-line bg-card">
          <h2 className="eyebrow px-4 pb-1 pt-4 sm:px-5">{t('lines')}</h2>
          {stop && !arrivalsCurrent ? (
            <p role="status" className="px-4 pb-2 text-sm text-fg-muted sm:px-5">{t('arrivalsUnavailable')}</p>
          ) : null}
          <div className="-mb-px flex flex-col">
          {stop
            ? stop.lines.map((l) => <StopLineRow key={`${l.code}-${l.dir}`} {...l} current={arrivalsCurrent} />)
            : failed
              ? <p className="px-4 py-3 text-sm text-fg-muted sm:px-5">{tl('loadError')}</p>
              : [0, 1, 2].map((i) => <Skeleton key={i} className="mx-4 my-3 h-10" />)}
          </div>
        </section>
        <div className="pb-12" />
      </div>
      {desktop ? <div className="lg:sticky lg:top-0 lg:h-dvh">{map}</div> : null}
    </div>
  );
}
