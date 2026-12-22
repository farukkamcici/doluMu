'use client';
import { useEffect, useState, type ReactNode } from 'react';
import dynamic from 'next/dynamic';
import { useIsFetching } from '@tanstack/react-query';
import { useTranslations } from 'next-intl';
import { Maximize2, Minimize2 } from 'lucide-react';
import { cn } from '@/lib/utils';
import type { TransitMapProps } from './TransitMap';

// MapLibre needs `window`; render on the client only.
const Placeholder = () => <div className="h-full w-full animate-pulse bg-bg-subtle" />;
const TransitMap = dynamic(() => import('./TransitMap'), { ssr: false, loading: Placeholder });

/**
 * True once the page has its data, or after 3 seconds. The map is the heaviest part (270 KB and a second or more of
 * work on a phone): started together with the data, it held up the crowd levels people came for.
 */
function useMapTurn() {
  const [turn, setTurn] = useState(false);
  const busy = useIsFetching() > 0;
  useEffect(() => {
    if (busy) return;
    const id = window.setTimeout(() => setTurn(true), 100);
    return () => window.clearTimeout(id);
  }, [busy]);
  useEffect(() => {
    const id = window.setTimeout(() => setTurn(true), 3000);
    return () => window.clearTimeout(id);
  }, []);
  return turn;
}

interface MapPanelProps extends TransitMapProps {
  className?: string;
  /** Show the expand-to-full-screen toggle (phones). */
  expandable?: boolean;
}

const control = 'inline-flex h-10 items-center justify-center rounded-md shadow-pop';

/** Map with an optional full-screen mode, so a page-embedded map is still usable on phones. */
export function MapPanel({ className, expandable = true, ...map }: MapPanelProps) {
  const t = useTranslations('home');
  const [expanded, setExpanded] = useState(false);
  const turn = useMapTurn();

  useEffect(() => {
    if (!expanded) return;
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && setExpanded(false);
    document.body.style.overflow = 'hidden';
    window.addEventListener('keydown', onKey);
    return () => {
      document.body.style.overflow = '';
      window.removeEventListener('keydown', onKey);
    };
  }, [expanded]);

  return (
    <div
      className={cn(
        'isolate overflow-hidden bg-bg-subtle',
        expanded ? 'fixed inset-0 z-40' : cn('relative', className),
      )}
    >
      {turn ? <TransitMap {...map} embedded={!expanded && map.embedded !== false} /> : <Placeholder />}
      <div className="pt-safe absolute left-3 top-3 z-10 flex gap-2">
        {expandable ? (
          <button
            type="button"
            onClick={() => setExpanded((v) => !v)}
            aria-label={expanded ? t('closeMap') : t('expandMap')}
            className={cn(control, 'w-10 bg-card text-fg lg:hidden')}
          >
            {expanded ? <Minimize2 className="h-4 w-4" /> : <Maximize2 className="h-4 w-4" />}
          </button>
        ) : null}
      </div>
    </div>
  );
}
