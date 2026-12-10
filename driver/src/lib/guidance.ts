import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { api } from './api';
import { cumulative, nextStep, project, remaining } from './route-progress';
import type { RouteInfo, RouteStep } from './types';

type P = { lat: number; lng: number };

/** distancia en metros (aproximación plana: alcanza para unos pocos km) */
export function meters(a: P, b: P) {
  const k = 111_320, x = (b.lng - a.lng) * k * Math.cos(((a.lat + b.lat) / 2) * Math.PI / 180), y = (b.lat - a.lat) * k;
  return Math.sqrt(x * x + y * y);
}

export function fmtMeters(m: number) {
  if (m >= 1000) return `${(m / 1000).toFixed(1).replace('.', ',')} km`;
  return `${Math.max(10, Math.round(m / 10) * 10)} m`;
}

const OFF_ROUTE_M = 70;  // más lejos que esto del recorrido: se recalcula
const REFRESH_MS = 90_000;
const MIN_GAP_MS = 15_000;  // entre recálculos por desvío (cuida el servidor de rutas)

/**
 * Indicaciones para llegar al destino del viaje (o a la zona sugerida).
 * key cambia cuando cambia el destino (retiró el pedido, aceptó otro, eligió ir a la zona).
 * El próximo giro sale de dónde está el repartidor sobre el recorrido (no se guarda estado).
 */
export function useGuidance(to: 'trip' | 'suggestion' | null, key: string, me: P | null) {
  const [loaded, setLoaded] = useState<{ key: string; info: RouteInfo | null; at: number } | null>(null);
  const meRef = useRef(me);
  const loading = useRef(false);
  useEffect(() => { meRef.current = me; }, [me]);

  const load = useCallback(async (forKey: string) => {
    const p = meRef.current;
    if (!to || !p || loading.current) return;
    loading.current = true;
    let info: RouteInfo | null = null;
    try { info = await api.route(to, p); } catch { /* sin ruta: el mapa dibuja la línea recta */ }
    loading.current = false;
    setLoaded({ key: forKey, info, at: Date.now() });
  }, [to]);

  const fullKey = `${to}|${key}`;
  const current = to && loaded?.key === fullKey ? loaded : null;
  const info = current?.info ?? null;
  const d = info?.directions ?? null;

  // dónde está sobre el recorrido (proyectado sobre la calle, no al vértice más cercano)
  const cum = useMemo(() => (d ? cumulative(d.geometry) : null), [d]);
  const stepsAlong = useMemo(() => (d && cum ? d.steps.map(st => project(st, d.geometry, cum)?.along ?? 0) : []), [d, cum]);
  const pr = d && cum && me ? project(me, d.geometry, cum) : null;

  // pide la ruta al cambiar de destino; la recalcula si se desvía o cada tanto
  const hasPos = !!me;
  const off = pr?.off ?? 0;
  useEffect(() => {
    if (!to || !hasPos) return;
    if (!current) { load(fullKey); return; }
    const age = Date.now() - current.at;
    const stale = age > (d ? REFRESH_MS : 20_000);
    if (stale || (age > MIN_GAP_MS && d && off > OFF_ROUTE_M)) load(fullKey);
  }, [to, fullKey, hasPos, me, current, d, off, load]);

  let step: RouteStep | null = null, toStep: number | null = null;
  if (d && d.steps.length) {
    const i = nextStep(stepsAlong, pr?.along ?? 0);
    if (i !== null) {
      step = d.steps[i];
      // por la calle, no en línea recta; si se fue de la ruta, la distancia directa
      toStep = me ? (pr && pr.off <= OFF_ROUTE_M ? Math.max(0, stepsAlong[i] - pr.along) : meters(me, step)) : null;
    }
  }
  // lo que falta: la línea se acorta a medida que avanza y el tiempo baja en proporción
  const left = pr && pr.off <= OFF_ROUTE_M && pr.total > 0 ? Math.max(0, 1 - pr.along / pr.total) : 1;
  const onRoute = !!pr && pr.off <= OFF_ROUTE_M;
  const pathKey = onRoute ? `${pr!.seg}:${pr!.at[0].toFixed(5)},${pr!.at[1].toFixed(5)}` : '';
  // se arma de nuevo solo si se movió sobre la ruta (no con cada render): el mapa nativo vuelve a dibujarla
  const path = useMemo(() => (d ? (onRoute ? remaining(d.geometry, pr!) : d.geometry) : null), [d, pathKey]); // eslint-disable-line react-hooks/exhaustive-deps
  const eta = d ? { minutes: d.minutes * left, km: d.km * left } : null;
  return { info, directions: d, step, toStep, path, eta };
}

/** ícono de Ionicons para cada maniobra */
export function stepIcon(step: RouteStep | null): string {
  if (!step) return 'navigate';
  if (step.type === 'arrive') return 'flag';
  if (step.type?.startsWith('roundabout') || step.type === 'rotary' || step.type?.startsWith('exit')) return 'refresh';
  const m = step.modifier || '';
  if (m.includes('uturn')) return 'return-down-back';
  if (m.includes('right')) return 'arrow-redo';
  if (m.includes('left')) return 'arrow-undo';
  return 'arrow-up';
}
