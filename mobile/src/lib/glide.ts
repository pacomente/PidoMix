import { useEffect, useRef, useState } from 'react';
import { AccessibilityInfo } from 'react-native';

type P = { lat: number; lng: number };

const MIN_MS = 600;
const MAX_MS = 8000;      // nunca más lento que una vuelta de consulta: así no se va quedando atrás
const JUMP_KM = 0.6;      // un salto más grande (otro viaje, GPS que se fue) no se anima: se pone directo
const FRAME_MS = 50;      // ~20 cuadros por segundo alcanzan para un punto en el mapa y no cargan el teléfono

/** Distancia aproximada en km; alcanza para decidir si animar o saltar. */
export function approxKm(a: P, b: P): number {
  const x = (b.lng - a.lng) * Math.cos(((a.lat + b.lat) / 2) * Math.PI / 180);
  const y = b.lat - a.lat;
  return Math.sqrt(x * x + y * y) * 111.32;
}

/** Punto intermedio entre a y b; t de 0 a 1 con salida suave (sin frenada de golpe). */
export function lerpPoint(a: P, b: P, t: number): P {
  const k = Math.min(1, Math.max(0, t));
  const e = 1 - (1 - k) * (1 - k);
  return { lat: a.lat + (b.lat - a.lat) * e, lng: a.lng + (b.lng - a.lng) * e };
}

/** Cuánto dura el deslizamiento: lo que tardó en llegar esta posición desde la anterior, acotado. */
export function glideMs(sinceLastMs: number): number {
  return Math.min(MAX_MS, Math.max(MIN_MS, sinceLastMs * 0.9));
}

/**
 * Hace que un punto del mapa se deslice hasta su nueva posición en vez de saltar.
 * Respeta "reducir movimiento" del teléfono y no anima saltos largos.
 */
export function useGlidingPoint(target: P | null | undefined): P | null {
  const [shown, setShown] = useState<P | null>(target ?? null);
  const shownRef = useRef<P | null>(target ?? null);
  const lastAt = useRef(0);  // 0: todavía no llegó ninguna posición
  const reduce = useRef(false);

  useEffect(() => {
    AccessibilityInfo.isReduceMotionEnabled().then(v => { reduce.current = v; }).catch(() => {});
    const sub = AccessibilityInfo.addEventListener('reduceMotionChanged', v => { reduce.current = v; });
    return () => sub.remove();
  }, []);

  const lat = target?.lat, lng = target?.lng;
  useEffect(() => {
    const now = Date.now();
    const since = now - lastAt.current;
    lastAt.current = now;
    const set = (p: P | null) => { shownRef.current = p; setShown(p); };
    if (lat == null || lng == null) { set(null); return; }
    const to = { lat, lng };
    const from = shownRef.current;
    if (!from || reduce.current || approxKm(from, to) > JUMP_KM) { set(to); return; }
    const dur = glideMs(since);
    const start = now;
    const timer = setInterval(() => {
      const t = (Date.now() - start) / dur;
      set(lerpPoint(from, to, t));
      if (t >= 1) clearInterval(timer);
    }, FRAME_MS);
    return () => clearInterval(timer);  // llegó otra posición: se sigue desde donde quedó
  }, [lat, lng]);

  return shown;
}
