'use client';
import { useMemo } from 'react';
import { buildNetworkLines, buildNetworkStations, topologyToNetwork } from '@/lib/network';
import { useMarmarayStations, useTopology } from '@/lib/queries';
import { mainVariant, useBusRoutes } from '@/lib/live/routes';

/** Rail network + Metrobüs geometry and merged stations, from the snapshots that ship with the site (refreshed monthly). */
export function useNetwork() {
  const topology = useTopology();
  const marmaray = useMarmarayStations();
  const metrobus = useBusRoutes('34');

  const metro = useMemo(() => (topology.data ? topologyToNetwork(topology.data) : undefined), [topology.data]);
  const lines = useMemo(() => buildNetworkLines(metro, marmaray.data, mainVariant(metrobus.data, 'G')?.coords), [metro, marmaray.data, metrobus.data]);
  const stations = useMemo(() => buildNetworkStations(metro, marmaray.data), [metro, marmaray.data]);

  return {
    lines,
    stations,
    metro,
    marmaray: marmaray.data,
    loading: topology.isLoading,
  };
}
