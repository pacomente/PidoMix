import { useEffect, useState } from 'react';

import type { ChatThread } from './types';

/** Último mensaje que el repartidor ya vio en cada chat (por pedido), para el punto de "mensaje nuevo". */
const seen = new Map<string, number>();
const listeners = new Set<() => void>();
const key = (orderId: number, thread: ChatThread) => `${orderId}:${thread}`;

export function markSeen(orderId: number, thread: ChatThread, id: number) {
  if (id <= (seen.get(key(orderId, thread)) ?? 0)) return;
  seen.set(key(orderId, thread), id);
  listeners.forEach(fn => fn());
}

export const seenId = (orderId: number, thread: ChatThread) => seen.get(key(orderId, thread)) ?? 0;

/** Se vuelve a dibujar cuando el repartidor lee un chat. */
export function useSeenVersion() {
  const [v, setV] = useState(0);
  useEffect(() => { const fn = () => setV(x => x + 1); listeners.add(fn); return () => { listeners.delete(fn); }; }, []);
  return v;
}
