/**
 * Dónde está el repartidor sobre el recorrido: se proyecta su posición sobre cada tramo de la ruta (no sobre
 * el vértice más cercano, que en una cuadra larga puede estar a 60 m o ya ser la esquina del próximo giro).
 * Con eso sale cuánto recorrió, a cuántos metros está de la ruta y qué parte falta dibujar.
 */
type P = { lat: number; lng: number };
type LngLat = [number, number];

const K = 111_320;

/** pasa a metros planos alrededor de una latitud (alcanza para unos pocos km) */
function xy(c: LngLat, cos: number): [number, number] {
  return [c[0] * K * cos, c[1] * K];
}

export type Progress = {
  along: number;        // metros recorridos desde el inicio de la ruta hasta su proyección
  off: number;          // metros entre él y la ruta
  seg: number;          // tramo donde cae (de geometry[seg] a geometry[seg + 1])
  at: LngLat;           // el punto de la ruta donde cae
  total: number;        // largo de la ruta en metros
};

/** largo acumulado hasta cada vértice */
export function cumulative(g: LngLat[]): number[] {
  const out = [0];
  for (let i = 1; i < g.length; i++) {
    const cos = Math.cos(((g[i - 1][1] + g[i][1]) / 2) * Math.PI / 180);
    const [ax, ay] = xy(g[i - 1], cos), [bx, by] = xy(g[i], cos);
    out.push(out[i - 1] + Math.hypot(bx - ax, by - ay));
  }
  return out;
}

export function project(p: P, g: LngLat[], cum: number[] = cumulative(g)): Progress | null {
  if (g.length < 2) return null;
  const cos = Math.cos(p.lat * Math.PI / 180);
  const [px, py] = xy([p.lng, p.lat], cos);
  let best: Progress | null = null;
  for (let i = 0; i < g.length - 1; i++) {
    const [ax, ay] = xy(g[i], cos), [bx, by] = xy(g[i + 1], cos);
    const dx = bx - ax, dy = by - ay, len2 = dx * dx + dy * dy;
    const t = len2 ? Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / len2)) : 0;
    const qx = ax + dx * t, qy = ay + dy * t;
    const off = Math.hypot(px - qx, py - qy);
    if (!best || off < best.off - 0.5) {
      best = { along: cum[i] + (cum[i + 1] - cum[i]) * t, off, seg: i, total: cum[cum.length - 1],
        at: [g[i][0] + (g[i + 1][0] - g[i][0]) * t, g[i][1] + (g[i + 1][1] - g[i][1]) * t] };
    }
  }
  return best;
}

/** lo que falta del recorrido, desde donde está él (lo ya hecho no se dibuja) */
export function remaining(g: LngLat[], pr: Progress): LngLat[] {
  return [pr.at, ...g.slice(pr.seg + 1)];
}

const PASSED_M = 12;  // un giro se da por hecho recién cuando lo pasó por esta distancia

/** el próximo giro: el primero que todavía no pasó; null si no hay */
export function nextStep(stepsAlong: number[], along: number): number | null {
  for (let i = 1; i < stepsAlong.length; i++) {  // el 0 es "salí por tal calle": ya está en marcha
    if (stepsAlong[i] > along - PASSED_M) return i;
  }
  return stepsAlong.length > 1 ? stepsAlong.length - 1 : null;
}
