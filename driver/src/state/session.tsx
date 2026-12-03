import * as Location from 'expo-location';
import { activateKeepAwakeAsync, deactivateKeepAwake } from 'expo-keep-awake';
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { AppState } from 'react-native';

import { api, ApiError, setToken } from '@/lib/api';
import { alertOffer, CHANNEL, getPushToken, stopAlert } from '@/lib/push';
import { playConfirm } from '@/lib/sounds';
import { load, remove, save } from '@/lib/storage';
import { useConfig } from '@/state/config';
import type { Delivered, State } from '@/lib/types';

/** ubicación del GPS; heading (grados) y speed (m/s) sirven para girar el mapa hacia donde va */
type Coords = { lat: number; lng: number; heading?: number | null; speed?: number | null };

type Session = {
  ready: boolean;
  loggedIn: boolean;
  state: State | null;
  position: Coords | null;
  error: string | null;
  /** se cortó la conexión con el servidor: la app sigue reintentando sola */
  offline: boolean;
  busy: boolean;
  lastDelivery: Delivered | null;
  /** retiro o entrega hecha sin señal: queda guardada y se confirma sola cuando vuelve la señal */
  pending: Pending | null;
  login: (phone: string, pin: string) => Promise<void>;
  logout: () => Promise<void>;
  goOnline: () => Promise<void>;
  goOffline: () => Promise<void>;
  act: (action: 'accept' | 'reject' | 'pickup' | 'release', id: number) => Promise<void>;
  /** entrega con el PIN del cliente; devuelve el error para mostrarlo junto al PIN (o null si salió bien) */
  deliver: (orderId: number, pin: string) => Promise<string | null>;
  /** retiro con el código que le dicta el local; devuelve el error para mostrarlo junto al código (o null si salió bien) */
  pickup: (orderId: number, code: string) => Promise<string | null>;
  /** llegó a la puerta del cliente (le avisa); devuelve el error para mostrarlo (o null si salió bien) */
  arrived: (orderId: number) => Promise<string | null>;
  /** no pudo entregar: avisa al local (el pedido sigue en sus manos) */
  fail: (orderId: number, reason: string) => Promise<void>;
  /** viajes de la empresa: aceptar, rechazar, terminar o soltar el viaje */
  rideAct: (action: 'accept' | 'reject' | 'arrive' | 'finish' | 'cancel', id: number, reason?: string) => Promise<void>;
  /** arrancar el viaje con el PIN del pasajero; devuelve el error para mostrarlo (o null si salió bien) */
  rideStart: (rideId: number, pin: string) => Promise<string | null>;
  clearDelivery: () => void;
  refresh: () => Promise<void>;
  /** volver a cargar todo (cuando abrió la app sin conexión) */
  reload: () => Promise<void>;
};

/** acción hecha sin señal, guardada en el teléfono hasta que el servidor la confirme */
export type Pending = { kind: 'pickup' | 'deliver'; orderId: number; code: string; at: number; tries: number };

const Ctx = createContext<Session | null>(null);
const OFFLINE_MSG = 'Sin señal: lo guardamos en el teléfono y se confirma solo apenas vuelva la señal. Seguí con el pedido.';
/** no llegó al servidor (sin señal o el servidor despertando): se puede reintentar más tarde */
const offlineFail = (e: unknown) => e instanceof ApiError && (e.status === 0 || e.status === 502 || e.status === 503 || e.status === 504) && !e.maintenance;
const backoff = (tries: number) => Math.min(60000, 4000 * 2 ** tries);  // 4 s, 8 s, 16 s… hasta 1 min
const IDLE_PULSE_MS = 6000;

export function SessionProvider({ children }: { children: ReactNode }) {
  const pulseMs = Math.max(3, useConfig().pulse_seconds) * 1000;  // configurable desde el panel
  const [ready, setReady] = useState(false);
  const [loggedIn, setLoggedIn] = useState(false);
  const [state, setState] = useState<State | null>(null);
  const [position, setPosition] = useState<Coords | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [offline, setOffline] = useState(false);
  const [busy, setBusy] = useState(false);
  const [lastDelivery, setLastDelivery] = useState<Session['lastDelivery']>(null);
  const [pending, setPendingState] = useState<Pending | null>(null);
  const pendingRef = useRef<Pending | null>(null);
  const setPending = useCallback((p: Pending | null) => {
    pendingRef.current = p; setPendingState(p);
    if (p) save('pending', p); else remove('pending');
  }, []);
  const cacheKey = useRef('');
  const posRef = useRef<Coords | null>(null);
  const watchRef = useRef<Location.LocationSubscription | null>(null);
  const offerSeen = useRef<string | null>(null);
  const preciseRef = useRef<boolean | null>(null);  // con qué precisión está andando el GPS
  // al servidor solo le mandamos la posición (el rumbo y la velocidad son para el mapa)
  const where = useCallback(() => (posRef.current ? { lat: posRef.current.lat, lng: posRef.current.lng } : {}), []);

  const apply = useCallback((s: State) => {
    setState(s);
    setError(null);
    setOffline(false);
    // copia en el teléfono del viaje en curso: si se va la señal (o se reinicia la app) sigue viendo dirección, cobro y PIN
    const snap = JSON.stringify([s.trip?.order_id, s.trip?.stage, s.trips?.length, s.ride?.id, s.ride?.status, s.courier.online, s.trip?.collect, s.trip?.failed]);
    if (snap !== cacheKey.current) {
      cacheKey.current = snap;
      save('lastState', { ...s, offer: null, ride_offer: null, demand: null });
    }
    // la oferta suena una vez (un pedido o, para los conductores de empresas, un viaje)
    const key = s.offer ? `o${s.offer.id}` : s.ride_offer ? `r${s.ride_offer.id}` : null;
    if (key && key !== offerSeen.current) {
      offerSeen.current = key;
      alertOffer();
    }
    if (!key) stopAlert();
  }, []);

  // background: el pulso automático (sin señal no muestra el error: queda el aviso de "sin conexión")
  const handleError = useCallback(async (e: unknown, background = false) => {
    if (e instanceof ApiError && e.status === 401) {
      setToken(null); await remove('token'); setLoggedIn(false); setState(null);
      setError('Tu sesión se cerró. Volvé a entrar con tu PIN.');
      return;
    }
    if (e instanceof ApiError && (e.status === 0 || e.status === 502 || e.status === 504)) {  // sin señal o el servidor despertando
      setOffline(true);
      if (background) return;
    }
    setError(e instanceof Error ? e.message : 'Algo salió mal.');
  }, []);

  const registerPush = useCallback(async () => {
    const t = await getPushToken();
    if (t) api.registerPush(t, CHANNEL).catch(() => {});
  }, []);

  // sesion guardada en el telefono
  useEffect(() => {
    (async () => {
      const t = await load<string | null>('token', null);
      if (t) {
        setToken(t);
        setLoggedIn(true);
        const saved = await load<Pending | null>('pending', null);
        if (saved) { pendingRef.current = saved; setPendingState(saved); }
        try { apply(await api.me()); registerPush(); } catch (e) {
          await handleError(e);
          const cached = await load<State | null>('lastState', null);
          if (cached && e instanceof ApiError && e.status !== 401) setState(cached);  // sin señal: el último viaje guardado
        }
      }
      setReady(true);
    })();
  }, [apply, handleError, registerPush]);

  // precise: en viaje, GPS fino y seguido (las indicaciones lo necesitan); esperando viajes alcanza con uno más
  // liviano, que gasta bastante menos batería
  const startGps = useCallback(async (precise: boolean) => {
    const perm = await Location.requestForegroundPermissionsAsync();
    if (!perm.granted) throw new Error('Necesitamos tu ubicación para ofrecerte viajes cercanos. Activala en los ajustes del teléfono.');
    if (!(await Location.hasServicesEnabledAsync())) throw new Error('Prendé la ubicación (GPS) del teléfono.');
    const accuracy = precise ? Location.Accuracy.High : Location.Accuracy.Balanced;
    if (!posRef.current) {
      const first = await Location.getCurrentPositionAsync({ accuracy }).catch(() => null);
      if (first) { posRef.current = { lat: first.coords.latitude, lng: first.coords.longitude }; setPosition(posRef.current); }
    }
    watchRef.current?.remove();
    preciseRef.current = precise;
    watchRef.current = await Location.watchPositionAsync(
      precise ? { accuracy, distanceInterval: 10, timeInterval: 3000 } : { accuracy, distanceInterval: 30, timeInterval: 10000 },
      loc => {
        posRef.current = { lat: loc.coords.latitude, lng: loc.coords.longitude, heading: loc.coords.heading, speed: loc.coords.speed };
        setPosition(posRef.current);
      });
  }, []);

  const stopGps = useCallback(() => { watchRef.current?.remove(); watchRef.current = null; preciseRef.current = null; }, []);

  const online = !!state?.courier.online;
  const onTrip = !!state?.trip || !!state?.ride;
  const busyNow = onTrip || !!state?.offer || !!state?.ride_offer;
  const active = online || onTrip;

  // el pulso: ubicacion -> oferta / viaje en curso
  const pulse = useCallback(async () => {
    try { apply(await api.pulse(where())); } catch (e) { await handleError(e, true); }
  }, [apply, handleError, where]);

  useEffect(() => {
    if (!loggedIn || !active) return;
    if (!watchRef.current || preciseRef.current !== onTrip) startGps(onTrip).catch(e => setError(e.message));
    activateKeepAwakeAsync('trappi-online').catch(() => {});
    // esperando viajes alcanza con un pulso más espaciado (menos datos, batería y carga del servidor);
    // con una oferta o un viaje, el del panel. Si hay notificaciones, la oferta además suena al instante.
    const timer = setInterval(pulse, busyNow ? pulseMs : Math.max(pulseMs, IDLE_PULSE_MS));
    const sub = AppState.addEventListener('change', s => s === 'active' && pulse());
    return () => { clearInterval(timer); sub.remove(); deactivateKeepAwake('trappi-online').catch(() => {}); };
  }, [loggedIn, active, onTrip, busyNow, pulse, startGps, pulseMs]);

  useEffect(() => { if (!active) stopGps(); }, [active, stopGps]);

  // la acción guardada sin señal: se reintenta sola (4 s, 8 s, 16 s… hasta 1 min) y al volver a la app
  const flush = useCallback(async () => {
    const p = pendingRef.current;
    if (!p) return;
    try {
      const s = p.kind === 'deliver' ? await api.deliver(p.orderId, p.code) : await api.pickup(p.orderId, p.code);
      setPending(null);
      playConfirm();
      if (s.delivered) setLastDelivery(s.delivered);
      apply(s);
    } catch (e) {
      if (offlineFail(e)) { setPending({ ...p, tries: p.tries + 1 }); return; }
      setPending(null);  // el servidor lo rechazó (PIN mal, pedido cancelado…): se muestra y el cadete lo resuelve
      setError(`No se pudo confirmar ${p.kind === 'deliver' ? 'la entrega' : 'el retiro'} del pedido #${p.orderId}: ${e instanceof Error ? e.message : 'error'}`);
      pulse();
    }
  }, [apply, pulse, setPending]);
  useEffect(() => {
    if (!pending || !loggedIn) return;
    const t = setTimeout(flush, backoff(pending.tries));
    const sub = AppState.addEventListener('change', s => s === 'active' && flush());
    return () => { clearTimeout(t); sub.remove(); };
  }, [pending, loggedIn, flush]);

  // entró (o abrió la app) sin señal o con el servidor despertando: sin estado no hay pulso, así que reintenta solo
  const reload = useCallback(async () => {
    try { apply(await api.me()); } catch (e) { await handleError(e, true); }
  }, [apply, handleError]);
  useEffect(() => {
    if (!ready || !loggedIn || state) return;
    const t = setInterval(reload, 5000);
    const sub = AppState.addEventListener('change', s => s === 'active' && reload());
    return () => { clearInterval(t); sub.remove(); };
  }, [ready, loggedIn, state, reload]);

  const login = useCallback(async (phone: string, pin: string) => {
    setBusy(true); setError(null);
    try {
      const r = await api.login(phone, pin);
      setToken(r.token); await save('token', r.token); setLoggedIn(true);
      apply(await api.me());
      registerPush();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'No pudimos entrar.');
      throw e;
    } finally { setBusy(false); }
  }, [apply, registerPush]);

  const goOnline = useCallback(async () => {
    setBusy(true); setError(null);
    try {
      await startGps(false);
      apply(await api.pulse({ ...where(), online: true }));
    } catch (e) { await handleError(e); } finally { setBusy(false); }
  }, [apply, handleError, startGps, where]);

  const goOffline = useCallback(async () => {
    setBusy(true);
    try { apply(await api.pulse({ online: false })); } catch (e) { await handleError(e); } finally { setBusy(false); }
  }, [apply, handleError]);

  const isOnline = !!state?.courier.online;
  const logout = useCallback(async () => {
    try { if (isOnline) await api.pulse({ online: false }); } catch { /* sin conexion: se desconecta solo en 5 min */ }
    stopGps(); setToken(null); await remove('token'); await remove('lastState'); setPending(null); setLoggedIn(false); setState(null);
  }, [isOnline, stopGps, setPending]);

  const act = useCallback(async (action: 'accept' | 'reject' | 'pickup' | 'release', id: number) => {
    setBusy(true);
    try {
      const s = await api[action](id);
      if (action === 'accept' || action === 'reject') stopAlert();
      if (action === 'accept' || action === 'pickup') playConfirm();
      if (s.delivered) setLastDelivery(s.delivered);
      apply(s);
    } catch (e) {
      await handleError(e);
      pulse();
    } finally { setBusy(false); }
  }, [apply, handleError, pulse]);

  const deliver = useCallback(async (orderId: number, pin: string) => {
    setBusy(true);
    try {
      const s = await api.deliver(orderId, pin);
      playConfirm();
      if (s.delivered) setLastDelivery(s.delivered);
      apply(s);
      return null;
    } catch (e) {
      if (e instanceof ApiError && (e.status === 409 || e.status === 429)) { pulse(); return e.message; }  // PIN mal (o el pedido cambió): se muestra en el panel
      if (offlineFail(e)) { setOffline(true); setPending({ kind: 'deliver', orderId, code: pin, at: Date.now(), tries: 0 }); return OFFLINE_MSG; }
      await handleError(e);
      pulse();
      return e instanceof Error ? e.message : 'No se pudo marcar entregado.';
    } finally { setBusy(false); }
  }, [apply, handleError, pulse, setPending]);

  const pickup = useCallback(async (orderId: number, code: string) => {
    setBusy(true);
    try {
      apply(await api.pickup(orderId, code));
      playConfirm();
      return null;
    } catch (e) {
      if (e instanceof ApiError && (e.status === 409 || e.status === 429)) { pulse(); return e.message; }  // código mal (o el pedido cambió): se muestra en el panel
      if (offlineFail(e)) { setOffline(true); setPending({ kind: 'pickup', orderId, code, at: Date.now(), tries: 0 }); return OFFLINE_MSG; }
      await handleError(e);
      pulse();
      return e instanceof Error ? e.message : 'No se pudo marcar retirado.';
    } finally { setBusy(false); }
  }, [apply, handleError, pulse, setPending]);

  const arrived = useCallback(async (orderId: number) => {
    setBusy(true);
    try {
      apply(await api.arrived(orderId, where()));
      playConfirm();
      return null;
    } catch (e) {
      if (e instanceof ApiError && e.status >= 400 && e.status < 500 && e.status !== 401) return e.message;  // lejos de la puerta, sin GPS...
      await handleError(e);
      return e instanceof Error ? e.message : 'No se pudo avisar que llegaste.';
    } finally { setBusy(false); }
  }, [apply, handleError, where]);

  const fail = useCallback(async (orderId: number, reason: string) => {
    setBusy(true);
    try { apply(await api.fail(orderId, reason)); } catch (e) { await handleError(e); pulse(); } finally { setBusy(false); }
  }, [apply, handleError, pulse]);

  const rideAct = useCallback(async (action: 'accept' | 'reject' | 'arrive' | 'finish' | 'cancel', id: number, reason = '') => {
    setBusy(true);
    try {
      const s = action === 'accept' ? await api.rideAccept(id) : action === 'reject' ? await api.rideReject(id)
        : action === 'arrive' ? await api.rideArrive(id) : action === 'finish' ? await api.rideFinish(id) : await api.rideCancel(id, reason);
      if (action === 'accept' || action === 'reject') stopAlert();
      if (action === 'accept' || action === 'arrive' || action === 'finish') playConfirm();
      if (s.finished) setLastDelivery({ order_id: s.finished.ride_id, earnings: s.finished.total, collected: s.finished.total, ride: true });
      apply(s);
    } catch (e) {
      await handleError(e);
      pulse();
    } finally { setBusy(false); }
  }, [apply, handleError, pulse]);

  const rideStart = useCallback(async (rideId: number, pin: string) => {
    setBusy(true);
    try {
      apply(await api.rideStart(rideId, pin));
      playConfirm();
      return null;
    } catch (e) {
      if (e instanceof ApiError && (e.status === 409 || e.status === 429)) return e.message;  // PIN mal: se muestra en el panel
      await handleError(e);
      pulse();
      return e instanceof Error ? e.message : 'No se pudo empezar el viaje.';
    } finally { setBusy(false); }
  }, [apply, handleError, pulse]);

  const value = useMemo<Session>(() => ({
    ready, loggedIn, state, position, error, offline, busy, lastDelivery, pending, login, logout, goOnline, goOffline, act, deliver, pickup, arrived, fail, rideAct, rideStart,
    clearDelivery: () => setLastDelivery(null), refresh: pulse, reload,
  }), [ready, loggedIn, state, position, error, offline, busy, lastDelivery, pending, login, logout, goOnline, goOffline, act, deliver, pickup, arrived, fail, rideAct, rideStart, pulse, reload]);

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useSession(): Session {
  const ctx = useContext(Ctx);
  if (!ctx) throw new Error('useSession debe usarse dentro de <SessionProvider>');
  return ctx;
}
