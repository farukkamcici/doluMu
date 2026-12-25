'use client';
import { useTranslations } from 'next-intl';
import { AlertTriangle, ArrowDownRight, ArrowUpRight } from 'lucide-react';
import { Link } from '@/i18n/routing';
import { Skeleton } from '@/components/primitives/Skeleton';
import { CrowdGlyph } from '@/components/transit/CrowdGlyph';
import { LineBadge } from '@/components/transit/LineBadge';
import { LEVEL_TEXT } from '@/components/transit/LevelPill';
import { useMemo } from 'react';
import { LEVELS, buildDayProfile, nextDepartureHour, type CrowdLevel, type HourState } from '@/lib/crowd';
import { useBoard, useLineTimes } from '@/lib/live/client';
import { useForecast } from '@/lib/queries';
import { useNow } from '@/hooks/useNow';
import { useLineDisruptions } from '@/components/live/outages';
import { useLineDisplayName } from '@/hooks/useLineName';
import { modeOf } from '@/lib/lines';
import { formatHour } from '@/lib/time';
import { cn } from '@/lib/utils';

const rank = (s: HourState) => LEVELS.indexOf(s as CrowdLevel);

interface BoardRowProps {
  code: string;
  hour: number;
}

/** One line on the board: code, name, level at `hour` and where it's heading next hour. */
export function BoardRow({ code, hour }: BoardRowProps) {
  const t = useTranslations();
  const name = useLineDisplayName(code);
  const now = useNow();
  // One answer has the whole network's levels; a line it lacks (buses), or an hour it is not from, needs its forecast.
  const board = useBoard();
  const current = board.data?.date === now.date && board.data.hour === hour ? board.data.lines[code] : undefined;
  const forecast = useForecast(board.isLoading || current ? null : code, now.date);
  const times = useLineTimes(code, now.date, modeOf(code) === 'bus');
  const idle = times.data?.idle?.line;
  const profile = useMemo(() => (forecast.data && !times.isLoading ? buildDayProfile(forecast.data, idle) : undefined), [forecast.data, times.isLoading, idle]);
  const disrupted = useLineDisruptions(code).length > 0;
  const next = current ? (current.next ?? current.state) : profile?.hours[hour + 1]?.state; // none at 23:00: today's 00:00 is long gone
  const state: HourState | null =
    current?.state ?? (forecast.isError ? 'nodata' : !profile ? null : profile.hasData ? (profile.hours[hour]?.state ?? 'nodata') : 'nodata');

  const opens = nextDepartureHour(idle, hour);

  let trend = null;
  if (disrupted) {
    trend = (
      <span className="inline-flex items-center gap-1 font-semibold text-signal">
        <AlertTriangle className="h-3.5 w-3.5" />
        {t('live.disruption')}
      </span>
    );
  } else if (state && next && rank(state) >= 0 && rank(next) >= 0 && rank(next) !== rank(state)) {
    // Only worth a line when the level changes within the hour.
    const Icon = rank(next) > rank(state) ? ArrowUpRight : ArrowDownRight;
    trend = (
      <span className="inline-flex items-center gap-1">
        <Icon className="h-3.5 w-3.5" />
        {t('home.nextHour')}: {t(`levels.${next}`).toLocaleLowerCase()}
      </span>
    );
  } else if (state === 'closed' && next && rank(next) >= 0) {
    trend = opens == null ? null : `${t('home.nextHour')}: ${t(`levels.${next}`).toLocaleLowerCase()}`;
  } else if (state === 'closed' && opens != null) {
    trend = t('home.nextBetween', { from: formatHour(opens), to: formatHour((opens + 1) % 24) });
  }

  return (
    <Link
      href={`/line/${encodeURIComponent(code)}`}
      className="group flex items-center gap-3 border-b border-line px-4 py-3 transition-colors last:border-b-0 hover:bg-card-hover sm:px-5"
    >
      <LineBadge code={code} />
      <div className="min-w-0 flex-1">
        <p className="truncate text-[15px] font-medium leading-tight">{name || ' '}</p>
        {trend ? <p className="mt-0.5 truncate text-xs text-fg-muted">{trend}</p> : null}
      </div>
      <div className="flex w-24 shrink-0 flex-col items-end gap-1">
        {state ? (
          <>
            {rank(state) >= 0 ? <CrowdGlyph state={state} /> : null}
            <span className={cn('font-display text-[13px] font-semibold uppercase tracking-wide', LEVEL_TEXT[state])}>
              {t(`levels.${state}`)}
            </span>
          </>
        ) : (
          <Skeleton className="h-8 w-16" />
        )}
      </div>
    </Link>
  );
}
