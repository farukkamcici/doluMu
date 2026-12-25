'use client';
import { useLocale, useTranslations } from 'next-intl';
import { ArrowRight } from 'lucide-react';
import { Skeleton } from '@/components/primitives/Skeleton';
import { CrowdGlyph } from '@/components/transit/CrowdGlyph';
import { LEVEL_TEXT, LevelPill } from '@/components/transit/LevelPill';
import { adviseNow, forecastAt, type CrowdLevel, type DayProfile } from '@/lib/crowd';
import { formatHour, type IstanbulNow } from '@/lib/time';
import { cn } from '@/lib/utils';

interface NowCardProps {
  profile: DayProfile | null;
  loading: boolean;
  now: IstanbulNow;
  /** A rail line has no timetable of its own here: its next train is `nextServiceTime`. */
  rail: boolean;
  nextServiceTime?: string | null;
  /** Planned departures still to come ("HH:MM"); null when they are unknown, undefined while they load. */
  coming: string[] | null | undefined;
  onPickHour: (hour: number) => void;
  onShowTomorrow: () => void;
}

/** "Right now" for the line, and a calmer hour soon if there is one. */
export function NowCard({ profile, loading, now, rail, nextServiceTime, coming, onPickHour, onShowTomorrow }: NowCardProps) {
  const t = useTranslations('line');
  const tc = useTranslations('common');
  const tl = useTranslations('levels');
  const th = useTranslations('levelHints');
  const locale = useLocale();
  const fmt = new Intl.NumberFormat(locale);
  const clock = `${String(now.hour).padStart(2, '0')}:${String(now.minute).padStart(2, '0')}`;

  if (loading || !profile) {
    return (
      <div className="space-y-3 px-4 py-5 sm:px-5">
        <Skeleton className="h-4 w-28" />
        <Skeleton className="h-10 w-48" />
        <Skeleton className="h-4 w-3/4" />
      </div>
    );
  }

  if (!profile.hasData) {
    return (
      <div className="px-4 py-5 sm:px-5">
        <p className="font-display text-2xl font-bold">{t('now.noDataTitle')}</p>
        <p className="mt-1 text-sm text-fg-muted">{t('now.noDataBody')}</p>
      </div>
    );
  }

  const point = profile.hours[now.hour];
  const advice = adviseNow(profile, now.hour, coming ?? null);
  if (point.passengers == null) {
    const laterToday = profile.serviceHours.find((h) => h > now.hour);
    const planned = !rail && point.tripsPerHour === 0;
    const next = planned ? null : (nextServiceTime ?? (laterToday != null ? formatHour(laterToday) : null));
    const then = advice.kind === 'departure' ? forecastAt(profile, advice.time, now.hour) : null;
    return (
      <div>
        <div className="px-4 py-5 sm:px-5">
          <p className="eyebrow">
            {t('now.title')} · <span className="tabular-nums">{clock}</span>
          </p>
          <p className="mt-2 font-display text-[40px] font-bold leading-none tracking-tight text-fg-muted">{tl('closed')}</p>
          {next ? <p className="mt-2 text-sm text-fg-muted">{t('now.nextService', { time: next })}</p> : null}
          {planned ? (
            <div className="mt-3 text-[15px]">
              {advice.kind === 'departure' ? (
                t('now.nextDeparture', { time: advice.time })
              ) : advice.kind === 'noMoreToday' ? (
                t('schedule.noMoreToday')
              ) : coming === undefined ? (
                <Skeleton className="h-4 w-48" />
              ) : (
                t('now.departureUnknown')
              )}
            </div>
          ) : null}
          {then ? (
            <p className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-fg-muted">
              <span className="font-display text-lg font-semibold tabular-nums text-fg">{formatHour(then.hour)}</span>
              <LevelPill state={then.state} />
              <span className="tabular-nums">{tc('passengersPerHour', { count: fmt.format(Math.round(then.passengers!)) })}</span>
            </p>
          ) : null}
          {(planned ? advice.kind === 'noMoreToday' : laterToday == null) ? (
            <button type="button" onClick={onShowTomorrow} className="mt-3 inline-flex items-center gap-1 text-sm font-semibold underline underline-offset-4">
              {t('now.tomorrowHint')}
              <ArrowRight className="h-4 w-4" />
            </button>
          ) : null}
        </div>
      </div>
    );
  }

  const level = point.state as CrowdLevel;

  return (
    <div>
      <div className="px-4 py-5 sm:px-5">
        <p className="eyebrow">
          {t('now.title')} · <span className="tabular-nums">{clock}</span>
        </p>
        <div className="mt-2 flex items-end gap-4">
          <p className={cn('font-display text-[44px] font-bold leading-[0.9] tracking-tight', LEVEL_TEXT[level])}>{tl(level)}</p>
          <CrowdGlyph state={level} size="lg" className="mb-0.5" />
        </div>
        <p className="mt-3 text-[15px] text-fg-muted">
          {th(level)} · <span className="tabular-nums">{tc('passengersPerHour', { count: fmt.format(Math.round(point.passengers)) })}</span>
        </p>
      </div>

      {advice.kind === 'quieter' ? (
        <button
          type="button"
          onClick={() => onPickHour(advice.quieter.hour)}
          className="flex w-full items-center gap-3 border-t border-line px-4 py-3 text-left transition-colors hover:bg-card-hover sm:px-5"
        >
          <span className="min-w-0 flex-1">
            <span className="block text-xs text-fg-muted">{t('now.quieterSoonHint')}</span>
            <span className="block font-display text-lg font-semibold tabular-nums">
              {t('now.quieterSoon', { hour: formatHour(advice.quieter.hour), drop: Math.round(advice.quieter.drop * 100) })}
            </span>
          </span>
          <ArrowRight className="h-5 w-5 shrink-0" />
        </button>
      ) : advice.kind === 'none' && coming !== undefined ? null : (
        <div className="border-t border-line px-4 py-3 text-sm text-fg-muted sm:px-5">
          {advice.kind === 'departure' ? (
            t('now.nextDeparture', { time: advice.time })
          ) : advice.kind === 'noMoreToday' ? (
            t('schedule.noMoreToday')
          ) : advice.kind === 'none' ? (
            <Skeleton className="h-4 w-48" />
          ) : (
            t(`now.${advice.kind}`)
          )}
        </div>
      )}
    </div>
  );
}
