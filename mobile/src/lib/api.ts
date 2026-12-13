import Constants from 'expo-constants';

import { reportError } from './monitoring';
import type { Account, AiReply, CartLine, ChatMessage, ErrandConfig, ErrandPlace, Home, Invite, MyStampCard, Order, OrderChat, OrderClaim, MyPoints, Offer, ProductDetail, Quote, Recommended, Ride, RidePlace, RideQuote, RideVehicle, SavedAddress, Store, StoreDetail, TableTab, TiendaRubro, UserLocation } from './types';

// URL del backend: EXPO_PUBLIC_API_URL (para desarrollo) o "extra.apiUrl" de app.json (producción)
export const API_URL = (process.env.EXPO_PUBLIC_API_URL || (Constants.expoConfig?.extra?.apiUrl as string | undefined) || 'http://localhost:8000').replace(/\/$/, '');

export class ApiError extends Error {
  constructor(message: string, public status: number, public maintenance = false) {
    super(message);
  }
}

// Cuando el servidor dice "app en mantenimiento", la pantalla de mantenimiento se entera al instante
const maintenanceListeners = new Set<() => void>();
export const onMaintenance = (fn: () => void) => { maintenanceListeners.add(fn); return () => { maintenanceListeners.delete(fn); }; };

// sesión del cliente: token de su cuenta (entra con un código por email). Si el servidor dice que venció, se avisa.
let apiToken: string | null = null;
export const setApiToken = (token: string | null) => { apiToken = token; };
const sessionListeners = new Set<() => void>();
export const onSessionExpired = (fn: () => void) => { sessionListeners.add(fn); return () => { sessionListeners.delete(fn); }; };

// Render (plan gratis) apaga el servidor sin uso: mientras despierta responde 502/503/504
// con su propia página de error. Las consultas (GET) se reintentan solas durante ~1 minuto.
const WAKING = new Set([502, 503, 504]);
const RETRY_DELAYS_MS = [2000, 4000, 8000, 12000, 15000, 20000];
const wait = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const retries = !init?.method || init.method === 'GET' ? RETRY_DELAYS_MS : [];
  for (let attempt = 0; ; attempt++) {
    let response: Response;
    try {
      // con FormData (fotos) el Content-Type con el boundary lo pone fetch solo
      const form = typeof FormData !== 'undefined' && init?.body instanceof FormData;
      response = await fetch(API_URL + '/api/v1' + path, { ...init, headers: { ...(form ? {} : { 'Content-Type': 'application/json' }), Accept: 'application/json', ...(apiToken ? { Authorization: `Bearer ${apiToken}` } : {}), ...(init?.headers || {}) } });
    } catch {
      if (attempt < retries.length) { await wait(retries[attempt]); continue; }
      throw new ApiError('Sin conexión. Revisá tu internet y probá de nuevo.', 0);
    }
    if (response.status === 503) {  // mantenimiento (apagada desde el panel) o servidor despertando
      const body = await response.clone().json().catch(() => null);
      if (body?.maintenance) {
        maintenanceListeners.forEach(fn => fn());
        throw new ApiError(body.error || 'La app está en mantenimiento.', 503, true);
      }
    }
    if (WAKING.has(response.status) && attempt < retries.length) { await wait(retries[attempt]); continue; }
    const data = await response.json().catch(() => null);
    if (!response.ok) {
      const detail = Array.isArray(data?.detail) ? 'Revisá los datos ingresados.' : data?.detail;
      const fallback = WAKING.has(response.status)
        ? `El servidor no está respondiendo (error ${response.status}). Puede estar iniciándose: probá de nuevo en un minuto.`
        : `Ocurrió un error en el servidor (error ${response.status}). Probá de nuevo en un momento.`;
      if (response.status === 401 && data?.login_required) sessionListeners.forEach(fn => fn());
      const error = new ApiError(data?.error || detail || fallback, response.status);
      if (response.status >= 500 && !WAKING.has(response.status)) reportError(error, { path: path.split('?')[0], status: response.status });
      throw error;
    }
    if (data === null) {
      const error = new ApiError(`El servidor respondió algo inesperado (${response.status}). Revisá la dirección del servidor.`, response.status);
      reportError(error, { path: path.split('?')[0], status: response.status });
      throw error;
    }
    return data as T;
  }
}

const qs = (params: Record<string, string | number | boolean | null | undefined>) => {
  const parts = Object.entries(params).filter(([, v]) => v !== undefined && v !== null && v !== '').map(([k, v]) => `${k}=${encodeURIComponent(String(v))}`);
  return parts.length ? '?' + parts.join('&') : '';
};
// ciudad elegida en la app (multi-ciudad); sin elegir, el servidor la saca de la ubicación
let apiCity: string | null = null;
export const setApiCity = (slug: string | null) => { apiCity = slug; };
const where = (loc: UserLocation | null) => ({ ...(loc ? { lat: loc.lat, lng: loc.lng } : {}), city: apiCity || undefined });

export type AppConfig = {
  /** latest_version: la última publicada en Google Play (aviso que se puede cerrar); null sin aviso */
  app: { enabled: boolean; message: string; min_version: string; download_url: string; latest_version?: string | null; update_message?: string | null };
  ai?: { available: boolean; welcome: string };
  account?: { required: boolean; available: boolean; login_path: string; methods?: 'email'[]; terms_url: string; privacy_url: string; withdrawal_url: string };
  orders: { enabled: boolean; message: string };
  support_whatsapp: string | null;
  /** estilo del mapa (MapLibre) para el seguimiento en vivo */
  map_style?: string;
  /** Trappi Viajes prendido (si hay empresas en la ciudad lo dice /rides/available) */
  rides?: { enabled: boolean };
  /** Trappi Mandados prendido (si hay en la ciudad lo dice /errands/config) */
  errands?: { enabled: boolean };
};

export const api = {
  config: () => request<AppConfig>('/config'),
  home: (loc: UserLocation | null) => request<Home>('/home' + qs(where(loc))),
  tiendas: (loc: UserLocation | null, categoryId?: number | null) =>
    request<{ rubros: TiendaRubro[]; stores: Store[] }>('/tiendas' + qs({ ...where(loc), category_id: categoryId ?? undefined })),
  stores: (loc: UserLocation | null, filters: { q?: string; category_id?: number; sort?: string; delivery?: boolean } = {}) =>
    request<{ stores: Store[] }>('/stores' + qs({ ...where(loc), ...filters, delivery: filters.delivery || undefined })),
  store: (slug: string, loc: UserLocation | null) => request<StoreDetail>(`/stores/${encodeURIComponent(slug)}` + qs(where(loc))),
  search: (q: string, loc: UserLocation | null) => request<{ stores: Store[]; products: StoreDetail['menu'][number]['products']; corrected?: string | null; understood?: string[]; suggestion?: string | null }>('/search' + qs({ q, ...where(loc) })),
  product: (id: number) => request<ProductDetail>(`/products/${id}`),
  quote: (body: object) => request<Quote>('/cart/quote', { method: 'POST', body: JSON.stringify(body) }),
  createOrder: (body: object) => request<{ ok: true; id: number; token: string; whatsapp_url: string | null; total: number; pay_path: string | null }>('/orders', { method: 'POST', body: JSON.stringify(body) }),
  order: (id: number, token: string) => request<Order>(`/orders/${id}` + qs({ t: token })),
  /** chat con el repartidor (el backend valida el token del pedido) */
  orderChat: (id: number, token: string, after = 0) => request<OrderChat>(`/orders/${id}/chat` + qs({ t: token, after: String(after) })),
  orderChatSend: (id: number, token: string, text: string) => request<{ ok: true; message: ChatMessage }>(`/orders/${id}/chat`, { method: 'POST', body: JSON.stringify({ t: token, text }) }),
  orders: (refs: { id: number; token: string }[]) => request<{ orders: Order[] }>('/orders' + qs({ refs: refs.map(r => `${r.id}:${r.token}`).join(',') })),
  registerPush: (id: number, token: string, pushToken: string, platform: string) =>
    request<{ ok: boolean; enabled: boolean }>(`/orders/${id}/push`, { method: 'POST', body: JSON.stringify({ t: token, token: pushToken, platform }) }),
  aiChat: (message: string, state: string | null, cart: CartLine[], loc: UserLocation | null) =>
    request<AiReply>('/ai/chat', { method: 'POST', body: JSON.stringify({
      message, state, ...where(loc), items: cart.map(l => ({ product_id: l.product_id, quantity: l.quantity, modifiers: l.modifiers, ...(l.grams ? { grams: l.grams } : {}) })) }) }),
  exchange: (code: string, verifier: string) => request<{ ok: true; token: string; account: Account }>('/auth/exchange', { method: 'POST', body: JSON.stringify({ code, verifier }) }),
  recommendations: (loc: UserLocation | null) => request<{ enabled: boolean; title: string; items: Recommended[] }>('/recommendations' + qs(where(loc))),
  myOffer: () => request<Offer>('/me/offer'),
  myPoints: () => request<MyPoints>('/me/points'),
  // pedido desde la mesa: la cuenta de toda la mesa (la sube la caja del local) y llamar al mozo / pedir la cuenta
  orderTable: (id: number, token: string, people = 0) => request<TableTab>(`/orders/${id}/table?t=${encodeURIComponent(token)}&n=${people}`),
  tableCall: (id: number, token: string, kind: 'mozo' | 'cuenta') => request<{ ok: true; new: boolean }>(`/orders/${id}/table-call`, { method: 'POST', body: JSON.stringify({ t: token, kind }) }),
  weightAnswer: (id: number, token: string, accept: boolean) => request<{ ok: true; order: Order }>(`/orders/${id}/weight`, { method: 'POST', body: JSON.stringify({ t: token, accept }) }),
  substitutionAnswer: (id: number, token: string, itemId: number, accept: boolean) =>
    request<{ ok: true; order: Order }>(`/orders/${id}/substitution`, { method: 'POST', body: JSON.stringify({ t: token, item_id: itemId, accept }) }),
  setBirthday: (day: number, month: number) => request<{ ok: true; birthday: { day: number; month: number } }>('/me/birthday', { method: 'POST', body: JSON.stringify({ day, month }) }),
  myStamps: () => request<{ cards: MyStampCard[] }>('/me/stamps'),
  myInvite: () => request<Invite>('/me/invite'),
  /** reclamo del pedido con foto opcional (multipart) */
  claim: (id: number, token: string, reason: string, text: string, photoUri: string | null) => {
    const form = new FormData();
    form.append('t', token);
    form.append('reason', reason);
    form.append('text', text);
    if (photoUri) form.append('photo', { uri: photoUri, name: 'reclamo.jpg', type: 'image/jpeg' } as unknown as Blob);
    return request<{ ok: true; claim: OrderClaim }>(`/orders/${id}/claim`, { method: 'POST', body: form });
  },
  // QR de Puntos Trappi en un local (Trappi Caja): el del ticket suma, el del mostrador paga con puntos
  pointsClaimInfo: (code: string) => request<{ ok: boolean; error: string | null; code: string; points: number; store: string; expires_at: string }>(`/points/claim/${encodeURIComponent(code)}`),
  pointsClaim: (code: string) => request<{ ok: true; points: number; balance: number | null }>(`/points/claim/${encodeURIComponent(code)}`, { method: 'POST' }),
  pointsCounterQuote: (counter: string, code: string) => request<{ ok: true; store: string; amount: number; points: number; discount: number; rest: number; balance: number; max_percent: number; reason: string | null }>(
    `/points/counter/${encodeURIComponent(counter)}/quote`, { method: 'POST', body: JSON.stringify({ code }) }),
  pointsCounterConfirm: (counter: string, code: string) => request<{ ok: true; store: string; amount: number; points: number; discount: number; rest: number; balance: number | null }>(
    `/points/counter/${encodeURIComponent(counter)}/confirm`, { method: 'POST', body: JSON.stringify({ code }) }),
  me: () => request<{ ok: true; account: Account }>('/me'),
  updateMe: (data: Partial<Account>) => request<{ ok: true; account: Account }>('/me', { method: 'PUT', body: JSON.stringify(data) }),
  logout: (everywhere: boolean) => request<{ ok: true }>('/me/logout', { method: 'POST', body: JSON.stringify({ everywhere }) }),
  deleteMe: () => request<{ ok: true }>('/me', { method: 'DELETE' }),
  myAddresses: () => request<{ ok: true; addresses: SavedAddress[]; max: number }>('/me/addresses'),
  saveAddress: (body: Omit<SavedAddress, 'id' | 'icon'> & { icon?: string }, id?: number) =>
    request<{ ok: true; address: SavedAddress }>(id ? `/me/addresses/${id}` : '/me/addresses', { method: id ? 'PUT' : 'POST', body: JSON.stringify(body) }),
  deleteAddress: (id: number) => request<{ ok: true }>(`/me/addresses/${id}`, { method: 'DELETE' }),
  myOrders: () => request<{ orders: (Order & { token: string })[] }>('/me/orders'),
  // ---------- Trappi Mandados (el precio lo calcula siempre el servidor) ----------
  errandsConfig: (loc: UserLocation | null) => request<ErrandConfig>('/errands/config' + qs(where(loc))),
  errandQuote: (pickup: ErrandPlace, dropoff: ErrandPlace) =>
    request<{ ok: true; price: number; km: number; eta_min: number | null; eta_max: number | null }>('/errands/quote', { method: 'POST', body: JSON.stringify({ pickup, dropoff, city: apiCity || undefined }) }),
  errandCreate: (body: { pickup: ErrandPlace; dropoff: ErrandPlace; kind: string; size: string; what: string; sender: { name: string; phone: string };
    recipient: { name: string; phone: string }; push_token: string; platform: string; payment_method: string }) =>
    request<{ ok: true; id: number; token: string; total: number; pay_path: string | null }>('/errands', { method: 'POST', body: JSON.stringify({ ...body, city: apiCity || undefined }) }),
  // ---------- Trappi Viajes (el precio lo calcula siempre el servidor) ----------
  ridesAvailable: (loc: UserLocation | null) => request<{ enabled: boolean; companies: number; vehicles?: RideVehicle[] }>('/rides/available' + qs(where(loc))),
  rideQuote: (origin: RidePlace, dest: RidePlace) => request<RideQuote>('/rides/quote', { method: 'POST', body: JSON.stringify({ origin, dest, city: apiCity || undefined }) }),
  rideCreate: (body: { company_id: number; vehicle: RideVehicle; origin: RidePlace; dest: RidePlace }) =>
    request<{ ok: true; ride: Ride }>('/rides', { method: 'POST', body: JSON.stringify({ ...body, city: apiCity || undefined }) }),
  rideCurrent: () => request<{ ride: Ride | null }>('/rides/current'),
  ride: (id: number) => request<{ ride: Ride }>(`/rides/${id}`),
  rides: () => request<{ rides: Ride[] }>('/rides'),
  rideCancel: (id: number) => request<{ ok: true; ride: Ride }>(`/rides/${id}/cancel`, { method: 'POST' }),
  rideRate: (id: number, stars: number, tags: string[], comment: string) =>
    request<{ ok: true; ride: Ride }>(`/rides/${id}/rate`, { method: 'POST', body: JSON.stringify({ stars, tags, comment }) }),
  review: (id: number, token: string, rating: number, comment: string) =>
    request<{ ok: true }>(`/orders/${id}/review`, { method: 'POST', body: JSON.stringify({ t: token, rating, comment }) }),
};
