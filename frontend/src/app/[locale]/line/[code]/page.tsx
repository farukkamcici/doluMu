import { Suspense } from 'react';
import { preconnect } from 'react-dom';
import type { Metadata } from 'next';
import { getTranslations, setRequestLocale } from 'next-intl/server';
import { AppBar } from '@/components/app/AppBar';
import { LineScreen } from '@/components/line/LineScreen';
import { Skeleton } from '@/components/primitives/Skeleton';
import { LineBadge } from '@/components/transit/LineBadge';
import { API_URL } from '@/lib/api';
import { modeOf, stripLineSuffix } from '@/lib/lines';
import { topologyLine, type Topology } from '@/lib/topology';
import topology from '../../../../../public/data/metro_topology.json';

type Props = { params: Promise<{ locale: string; code: string }> };

// No lines are built ahead: each page is rendered on its first visit and then served from the cache
// (the screen loads its data in the browser), instead of rendering on every request.
export function generateStaticParams() {
  return [];
}

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const { locale, code } = await params;
  const t = await getTranslations({ locale, namespace: 'line.chart' });
  const line = decodeURIComponent(code);
  return { title: `${line} · ${t('title')}` };
}

/** What the page shows before its scripts run: the line itself, in the places LineScreen gives them. */
async function LineShell({ code, locale }: { code: string; locale: string }) {
  const t = await getTranslations({ locale, namespace: 'modes' });
  const rail = topologyLine(topology as unknown as Topology, code);
  const name = rail && stripLineSuffix((locale === 'en' && rail.description_en) || rail.description);
  return (
    <div className="lg:max-w-[34rem]">
      <AppBar />
      <header className="flex items-center gap-3 px-4 pb-4 pt-1 sm:px-5">
        <LineBadge code={code} size="lg" />
        <div className="min-w-0 flex-1">
          {name ? (
            <>
              <h1 className="font-display text-[22px] font-bold leading-tight tracking-tight">{name}</h1>
              <p className="text-sm text-fg-muted">{t(modeOf(code))}</p>
            </>
          ) : (
            <Skeleton className="h-11 w-48" />
          )}
        </div>
      </header>
      <div className="h-[38vh] min-h-[260px] bg-bg-subtle lg:hidden" />
    </div>
  );
}

export default async function LinePage({ params }: Props) {
  const { locale, code } = await params;
  setRequestLocale(locale);
  const line = decodeURIComponent(code);
  preconnect(new URL(API_URL).origin, { crossOrigin: 'anonymous' });
  return (
    <Suspense fallback={<LineShell code={line} locale={locale} />}>
      <LineScreen key={line} code={line} />
    </Suspense>
  );
}
