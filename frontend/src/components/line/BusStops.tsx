'use client';
import { useState } from 'react';
import { useTranslations } from 'next-intl';
import { ChevronDown } from 'lucide-react';
import { Link } from '@/i18n/routing';
import type { BusDirection } from '@/lib/live/types';
import { cn } from '@/lib/utils';

const COLLAPSED = 12;

/** The line's stops in order; each opens the stop page with its next buses. */
export function BusStops({ direction }: { direction: BusDirection }) {
  const t = useTranslations('bus');
  const ts = useTranslations('search');
  const [expanded, setExpanded] = useState(false);

  const stops = direction.stops;
  const long = stops.length > COLLAPSED + 3;
  const shown = long && !expanded ? stops.slice(0, COLLAPSED) : stops;

  return (
    <div className="px-4 py-5 sm:px-5">
      <div className="mb-3 flex items-baseline justify-between gap-3">
        <h2 className="eyebrow">{ts('stops')}</h2>
        <span className="text-xs text-fg-muted">{t('stopsCount', { count: stops.length })}</span>
      </div>
      <ol className="relative">
        {shown.map((stop, i) => {
          const last = i === shown.length - 1 && !(long && !expanded);
          const terminus = i === 0 || i === stops.length - 1;
          return (
            <li key={`${stop.code}-${i}`} className="relative">
              <span
                aria-hidden
                className={cn('absolute left-[7px] w-1.5 bg-fg', i === 0 ? 'top-1/2' : 'top-0', last ? 'h-1/2' : 'bottom-0')}
              />
              <Link
                href={`/stop/${stop.code}`}
                className="relative flex min-h-[44px] items-center gap-3 py-1.5 pl-7 pr-1 hover:bg-card-hover"
              >
                <span
                  aria-hidden
                  className={cn(
                    'absolute top-1/2 -translate-y-1/2 rounded-full border-[3px] border-fg bg-card',
                    terminus ? 'left-0 h-5 w-5' : 'left-[3px] h-3.5 w-3.5',
                  )}
                />
                <span className={cn('min-w-0 flex-1 truncate text-[15px]', terminus && 'font-semibold')}>{stop.name}</span>
              </Link>
            </li>
          );
        })}
      </ol>
      {long ? (
        <button
          type="button"
          onClick={() => setExpanded((v) => !v)}
          className="mt-2 inline-flex items-center gap-1 pl-7 text-sm font-semibold underline underline-offset-4"
        >
          {expanded ? t('showLess') : t('showAll')}
          <ChevronDown className={cn('h-4 w-4 transition-transform', expanded && 'rotate-180')} />
        </button>
      ) : null}
    </div>
  );
}
