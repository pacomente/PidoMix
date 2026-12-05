// Tipos de la API /api/courier/v1 (ver app/routers/courier_api.py en el backend)

export type Point = { lat?: number; lng?: number };

export type CashStatus = { pending: number; limit: number; available: number; blocked: boolean; online_enabled: boolean };

export type Courier = {
  id: number; name: string; phone: string; vehicle: string; online: boolean; fleet: 'local' | 'trappi' | 'empresa'; store: string | null; cash?: CashStatus;
  /** conductor de una empresa de viajes (Trappi Viajes) */
  company?: string | null; plate?: string | null; car_model?: string | null; rating?: number | null;
  /** su personaje y color en el mapa (1.9+); avatar null: el punto de siempre */
  style?: { avatar: string | null; color: string | null };
};

/** «Tu estilo»: personajes (algunos se desbloquean con entregas) y colores */
export type StyleCatalog = {
  avatar: string | null; color: string; delivered: number;
  avatars: { key: string; emoji: string; label: string; unlock: number; locked: boolean }[];
  colors: { key: string; hex: string }[];
};

/** lo que gana por un viaje y de donde sale (base, km, bonos...) */
export type Payout = { total: number; lines: { label: string; amount: number }[]; distance_km?: number | null; multiplier?: number | null };

/** zona con pedidos esperando repartidor (se pinta en rojo en el mapa) */
export type Hotspot = { lat: number; lng: number; orders: number; name: string; radius_m: number };

/** demanda de la ciudad: la calcula el backend en cada pulso */
export type Demand = {
  level: 'normal' | 'alta' | 'muy_alta';
  label: string;
  multiplier: number;
  /** "x1,5" si hay multiplicador; null si no */
  multiplier_text: string | null;
  waiting: number;
  hotspots: Hotspot[];
  /** a qué zona le conviene ir si está libre */
  suggestion: { lat: number; lng: number; km: number; orders: number; text: string } | null;
};

export type RouteStep = { text: string; distance_m: number; lat: number; lng: number; type?: string; modifier?: string };
export type Directions = { km: number; minutes: number; geometry: [number, number][]; steps: RouteStep[]; source: string };
export type RouteInfo = { kind: 'store' | 'customer' | 'hotspot'; to: { lat: number; lng: number } | null; directions: Directions | null };

export type CashBox = {
  own_store: boolean; collected: number; remitted: number; pending: number; limit: number; available: number; differences: number; blocked: boolean;
  earnings_pending: number; earnings_paid: number; cash_orders_enabled: boolean; online_orders_enabled: boolean;
  movements: { id: number; kind: string; description: string | null; amount: number; settled: boolean; order_id: number | null; at: string }[];
  /** rendiciones de efectivo que le registró Trappi */
  remittances?: { id: number; at: string; expected: number; received: number; difference: number }[];
  /** liquidaciones de ganancias (lo que Trappi le paga); account viene enmascarada */
  settlements?: { id: number; at: string; paid_at: string | null; earnings: number; bonuses: number; adjustments: number; cash_offset: number;
    total: number; trips: number; status: string; status_label: string; account: string | null }[];
};

export type Errand = {
  kind_label: string; size_label: string; what: string | null;
  pickup: { name?: string; phone?: string; note?: string }; recipient: { name?: string; phone?: string; note?: string };
};

export type Offer = {
  /** Trappi Mandados: se retira en una dirección (no en un local) */
  errand?: Errand | null;
  id: number;
  order_id: number;
  expires_in: number;
  seconds: number;
  earnings: number;
  /** "x1,5" si el viaje tiene multiplicador por demanda */
  multiplier_text?: string | null;
  store: { name: string; address: string | null } & Point;
  dropoff: { address: string | null } & Point;
  to_store_km: number | null;
  trip_km: number | null;
  items: number;
  own_store: boolean;
  paid_online?: boolean;
  /** lo que va a cobrar al cliente (0 si ya pago) */
  collect?: number;
  /** efectivo que le paga al local al retirar (cadetes de Trappi, pedidos en efectivo) */
  pay_store?: number;
  /** puntos Trappi / descuentos de Trappi que usó el cliente (ya restados de collect y pay_store) */
  discounts?: number;
  payout?: Payout;
  /** se suma a un viaje que ya tiene (varios pedidos a la vez): lo retira junto en el mismo local */
  batch?: boolean;
  /** cuántos pedidos tendría el viaje si acepta */
  batch_count?: number | null;
};

/** una parada del viaje cuando lleva varios pedidos, en el orden de trabajo */
export type Stop = { order_id: number; stage: 'pickup' | 'dropoff'; customer: string; address: string | null; collect: number; earnings: number };

export type Trip = {
  errand?: Errand | null;
  order_id: number;
  status: string;
  stage: 'pickup' | 'dropoff';
  ready: boolean;
  earnings: number;
  total: number;
  /** lo que hay que cobrarle al cliente (0 si ya pagó) */
  collect: number;
  /** puntos Trappi / descuentos de Trappi que usó el cliente (ya restados de collect y pay_store) */
  discounts?: number;
  payment: TripPayment;
  pin_required: boolean;
  /** hay que cargar el código de retiro que te dicta el local (lo tiene en la comanda) */
  pickup_code_required?: boolean;
  /** efectivo que le pagás al local al retirar (0 si no corresponde) */
  pay_store?: number;
  /** reportaste que no pudiste entregar (motivo); null si no */
  failed?: string | null;
  /** motivos para "No pude entregar" (solo en camino) */
  fail_reasons?: { code: string; label: string }[];
  payout?: Payout;
  route_km?: number | null;
  zone?: string | null;
  store: { name: string; address: string | null; phone: string | null; whatsapp: string | null } & Point;
  customer: { name: string; phone: string | null; whatsapp: string | null; address: string | null; reference: string | null } & Point;
  items: { quantity: number; name: string; modifiers_text: string | null }[];
  notes: string | null;
  trip_km: number | null;
  /** en camino: si ya avisó que llegó a la puerta */
  safety?: { arrived: boolean; wait_left: number | null; wait_minutes: number } | null;
  /** se puede chatear con el cliente y el local */
  chat?: boolean;
  /** id del último mensaje que le mandaron en cada chat (para marcar "mensaje nuevo") */
  chat_last?: { cliente: number; local: number };
  /** el último mensaje que le mandaron (cliente o local), para verlo sin abrir el chat */
  chat_preview?: { id: number; thread: ChatThread; from: string; text: string } | null;
};

export type TripPayment = {
  method: 'efectivo' | 'transferencia' | string;
  label: string;
  paid: boolean;
  cash_with: number | null;
  change: number | null;
  /** eligió transferencia y el local todavía no la confirmó */
  transfer_pending: boolean;
};

export type Earnings = { today: number; trips_today: number; week: number; trips_week: number; cash_today?: number };

export type State = {
  courier: Courier; trip: Trip | null; trips?: Stop[]; offer: Offer | null; earnings: Earnings; delivered?: Delivered; demand?: Demand | null;
  /** conductores de empresas de viajes: el viaje en curso o la oferta (en vez de pedidos) */
  mode?: 'rides'; ride?: DriverRide | null; ride_offer?: RideOffer | null;
  finished?: { ride_id: number; price: number; wait_charge: number; total: number };
};

// ---------- Trappi Viajes ----------
export type RidePoint = { address: string | null; note?: string | null; lat: number; lng: number };

export type RideOffer = {
  id: number; ride_id: number; expires_in: number; seconds: number; price: number; vehicle: string; night: boolean; company: string; payment: string;
  pickup: RidePoint; dropoff: RidePoint; to_pickup_km: number | null; trip_km: number; trip_minutes: number | null;
};

export type DriverRide = {
  id: number; status: 'asignado' | 'en_puerta' | 'en_viaje'; label: string; vehicle: string; price: number; collect: number; payment: string; night: boolean;
  passenger: { name: string; phone: string | null; whatsapp: string | null };
  pickup: RidePoint; dropoff: RidePoint; trip_km: number; trip_minutes: number | null;
  /** cuánto lleva esperando en la puerta (segundos) */
  waited_seconds: number | null; wait_free_minutes: number; per_wait_min: number;
  company: { name: string; phone: string | null; whatsapp: string | null };
  cancel_reasons: { code: string; label: string }[];
};

export type Delivered = { order_id: number; earnings: number; collected?: number; ride?: boolean };

export type History = Earnings & {
  month: number;
  trips_month: number;
  trips: { order_id: number; store: string; address: string | null; earnings: number; delivered_at: string; km: number | null; payout?: Payout }[];
  /** lo ganado por día (hora de Argentina), del más viejo a hoy */
  days?: { date: string; label: string; earnings: number; trips: number }[];
};

export type ChatThread = 'cliente' | 'local';
export type ChatMessage = { id: number; sender: 'courier' | 'customer' | 'store' | 'system'; text: string | null; photo: string | null; at: string };
export type Chat = { thread: ChatThread; can_write: boolean; messages: ChatMessage[] };
