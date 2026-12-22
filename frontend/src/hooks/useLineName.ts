'use client';
import { useLocale } from 'next-intl';
import type { LineSummary } from '@/lib/api';
import { isMetroTopologyLine, routeLabel, stripLineSuffix } from '@/lib/lines';
import { useLine, useTopology } from '@/lib/queries';
import { topologyLine } from '@/lib/topology';

/** Display name for a line. Rail: Metro İstanbul's official name; otherwise the forecast database's (2022–24). */
export function useLineName(code: string, meta: Pick<LineSummary, 'line'> | null | undefined): string {
  const locale = useLocale();
  const rail = isMetroTopologyLine(code) || code === 'M1';
  // Cheap lookups only: this runs in every board and search row.
  const topology = useTopology(rail);
  if (rail) {
    const snap = topologyLine(topology.data, code);
    const official = locale === 'en' ? snap?.description_en || snap?.description : snap?.description;
    if (official) return stripLineSuffix(official);
  }
  return routeLabel(meta);
}

/** Same as useLineName, fetching line metadata only when the snapshot cannot name the line. */
export function useLineDisplayName(code: string): string {
  const needsMeta = !(isMetroTopologyLine(code) || code === 'M1');
  const meta = useLine(needsMeta ? code : null);
  return useLineName(code, meta.data);
}
