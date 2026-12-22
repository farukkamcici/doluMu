import type { SearchResult } from './api';
import { foldForMatch, isMetroTopologyLine, routeLabel, typedCode } from './lines';
import type { BusLineInfo, MetroNetwork } from './live/types';
import { forecastCode, missingRailLines, railLineByCode, type RailMatch } from './network';

export interface SearchRow {
  code: string;
  typeId?: number;
  subtitle?: string;
}

const busRow = (l: BusLineInfo): SearchRow => ({ code: l.code, typeId: 1, subtitle: routeLabel({ line: l.name }) });
const railRow = ({ code, name }: RailMatch): SearchRow => (name === null ? { code } : { code, subtitle: routeLabel({ line: name }) });

/** The line whose code is exactly what was typed comes first, also when the lists below miss it ("m 12"); the rest keeps its order. */
function exactFirst(query: string, rows: SearchRow[], registry: BusLineInfo[] | undefined, metro: MetroNetwork | undefined): SearchRow[] {
  const typed = typedCode(query);
  const shown = rows.find((r) => typedCode(r.code) === typed);
  if (shown) return [shown, ...rows.filter((r) => r !== shown)];
  const rail = railLineByCode(metro, typed);
  // Without the network data the list has a plain M1, which M1A and M1B already show.
  if (rail) return rows.some((r) => forecastCode(r.code) === rail.code) ? rows : [railRow(rail), ...rows];
  const bus = registry?.find((l) => !isMetroTopologyLine(l.code) && typedCode(l.code) === typed);
  return bus ? [busRow(bus), ...rows] : rows;
}

/**
 * Line results in their fixed order: the exact line code, the search API's own ranking, current bus lines it lacks (İETT's
 * live registry; it also hides lines that no longer run), then rail lines both miss.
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
    .map(busRow);
  const found = [...fromApi, ...extra];
  const missing = missingRailLines(metro, q, found.map((r) => r.code));
  return exactFirst(query, [...found, ...missing.map(railRow)], registry, metro);
}
