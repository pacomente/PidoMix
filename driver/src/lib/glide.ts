import { useEffect, useRef, useState } from 'react';
import { AccessibilityInfo } from 'react-native';

type P = { lat: number; lng: number };

const FRAME_MS = 50;   // ~20 cuadros por segundo: suave sin cargar el teléfono
const JUMP_M = 400;    // un salto más grande (GPS que se fue, primera posición) se pone directo

function meters(a: P, b: P) {
  const k = 111_320, x = (b.lng - a.lng) * k * Math.cos(((a.lat + b.lat) / 2) * Math.PI / 180), y = (b.lat - a.lat) * k;
  return Math.sqrt(x * x + y * y);
}

/**
 * Su punto en el mapa se desliza hasta la nueva posición del GPS en `ms` (lo mismo que tarda la cámara en
 * seguirlo), en vez de saltar y que la cámara lo alcance después. Respeta "reducir movimiento".
 */
export function useGlidingPoint<T extends P>(target: T | null, ms: number): T | null {
  const [shown, setShown] = useState<T | null>(target);
  const shownRef = useRef<T | null>(target);
  const reduce = useRef(false);

  useEffect(() => {
    AccessibilityInfo.isReduceMotionEnabled().then(v => { reduce.current = v; }).catch(() => {});
    const sub = AccessibilityInfo.addEventListener('reduceMotionChanged', v => { reduce.current = v; });
    return () => sub.remove();
  }, []);

  useEffect(() => {
    const set = (p: T | null) => { shownRef.current = p; setShown(p); };
    const from = shownRef.current;
    if (!target || !from || reduce.current || meters(from, target) > JUMP_M) { set(target); return; }
    const start = Date.now();
    const timer = setInterval(() => {
      const t = Math.min(1, (Date.now() - start) / ms);
      const e = 1 - (1 - t) * (1 - t);
      set({ ...target, lat: from.lat + (target.lat - from.lat) * e, lng: from.lng + (target.lng - from.lng) * e });
      if (t >= 1) clearInterval(timer);
    }, FRAME_MS);
    return () => clearInterval(timer);  // llegó otra posición: sigue desde donde quedó
  }, [target, ms]);

  return shown;
}
