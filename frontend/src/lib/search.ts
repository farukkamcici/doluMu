import type { SearchResult } from './api';
import { foldForMatch, isMetroTopologyLine, routeLabel } from './lines';
import type { BusLineInfo, MetroNetwork } from './live/types';
import { missingRailLines } from './network';

export interface SearchRow {
  code: string;
  typeId?: number;
  subtitle?: string;
}

/**
 * Line results in their fixed order: the search API's own ranking, current bus lines it lacks (İETT's live registry; it also
 * hides lines that no longer run), then rail lines both miss. Network lines never move a result the API ranked.
 */
export function searchRows(query: string, api: SearchResult[], registry: BusLineInfo[] | undefined, metro: MetroNetwork | undefined): SearchRow[] {
  const q = foldForMatch(query);
  const live = registry ? new Map(registry.map((l) => [l.code, l])) : null;
  const fromApi: SearchRow[] = api
    .filter((r) => r.transport_type_id !== 1 || !live || live.has(r.line_name))
    .map((r) => ({
      code: r.line_name,
      typeId: r.transport_type_id,
      subtitle: r.transport_type_id === 1 && live?.get(r.line_name)?.name ? routeLabel({ line: live.get(r.line_name)!.name }) : routeLabel(r),
    }));
  const seen = new Set(fromApi.map((r) => r.code));
  const extra: SearchRow[] = (registry ?? [])
    .filter((l) => !seen.has(l.code) && !isMetroTopologyLine(l.code) && (foldForMatch(l.code).startsWith(q) || (q.length >= 3 && foldForMatch(l.name).includes(q))))
    .slice(0, 6)
    .map((l) => ({ code: l.code, typeId: 1, subtitle: routeLabel({ line: l.name }) }));
  const found = [...fromApi, ...extra];
  const missing = missingRailLines(metro, q, found.map((r) => r.code));
  return [...found, ...missing.map(({ code, name }): SearchRow => (name === null ? { code } : { code, subtitle: routeLabel({ line: name }) }))];
}
