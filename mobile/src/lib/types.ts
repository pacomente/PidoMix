// Tipos de la API /api/v1 de Trappi (ver app/routers/mobile_api.py en el backend)

export type Coverage = {
  zoned: boolean;
  covered: boolean | null; // null: falta saber dónde está el cliente
  delivers: boolean;
  distance_km: number | null;
  cost: number | null;
  from_cost: number | null;
  max_km: number | null;
  /** quien entrega: store = el comercio, trappi = la flota de Trappi */
  mode?: 'store' | 'trappi';
  zone?: string | null;
  route_km?: number | null;
  route_estimated?: boolean;
  eta_min?: number | null;
  eta_max?: number | null;
  reason?: string | null;
  pickup_allowed?: boolean;
};

export type Store = {
  /** se sumó a Trappi en el último mes (muestra «Nuevo») */
  is_new?: boolean;
  /** rubro de Tiendas (ferretería, librería…): no se mezcla con la comida en el inicio */
  tienda?: boolean;
  id: number;
  slug: string;
  name: string;
  /** Trappi Market: el local propio de Trappi (diseño noche y lima) */
  market?: boolean;
  /** abierto: hasta qué hora ("Abierto hasta las 02:00") */
  closes_text?: string | null;
  category: string | null;
  description: string | null;
  logo_url: string | null;
  cover_url: string | null;
  emoji: string;
  hue: number;
  featured: boolean;
  is_open: boolean;
  open_text: string | null;
  rating: number | null;
  rating_count: number;
  eta_min: number;
  eta_max: number;
  /** minutos que tarda en prepararlo (para retirar) */
  prep_min?: number;
  /** el local marcó "Estoy a full": la demora ya incluye los minutos de más */
  busy?: boolean;
  /** cerrado ahora pero se puede programar el pedido para cuando abra */
  can_schedule?: boolean;
  /** cerrado: "Programalo para hoy 12:30" */
  schedule_hint?: string | null;
  delivery_enabled: boolean;
  /** quién reparte: la flota de Trappi, los cadetes del local o los dos */
  fleet?: 'trappi' | 'store' | 'mixed' | null;
  delivery_cost: number;
  minimum_order: number;
  coverage: Coverage;
  transfer_alias?: string | null;
  /** medios que acepta (Trappi Delivery: sin transferencia); Mercado Pago va aparte (mp_available) */
  payment_methods?: PaymentMethod[];
  address?: string | null;
  lat?: number | null;
  lng?: number | null;
  whatsapp?: string | null;
  /** mayor descuento vigente en sus productos (para "Hasta 30% OFF"); null si no tiene */
  max_discount?: number | null;
  /** cupón automático del local ("10% OFF"): se aplica solo en el pedido */
  coupon?: string | null;
  /** rubro: el catálogo se ve como carta ("menu") o góndola ("grid"), con el color de acento del rubro */
  catalog_style?: 'menu' | 'grid';
  rubro?: string;
  accent?: string;
  /** envío gratis desde este subtotal (solo locales con cadetería propia) */
  free_shipping_from?: number | null;
  /** tiene productos por peso (filtro «Venden por kg») */
  sells_by_weight?: boolean;
};

export type Product = {
  id: number;
  name: string;
  description: string | null;
  price: number;
  previous_price: number | null;
  image_url: string | null;
  emoji: string;
  hue: number;
  featured: boolean;
  sold_out: boolean;
  /** sección con franja horaria: "Se pide de 08:00 a 12:00" (se puede agregar y programar) */
  hours_text?: string | null;
  customizable: boolean;
  store?: { slug: string; name: string };
  /** menú en 3D: ruta (API_URL + model_3d_path) de la página para girar el plato y verlo sobre la mesa */
  model_3d_path?: string | null;
  /** se vende por peso: price es por kg; se piden gramos (desde min, de a step) */
  weight?: { step: number; min: number; presets: number[] } | null;
  /** precio por unidad de medida: "$1.350 / L" */
  unit_price_text?: string | null;
  section_id?: number | null;
};

export type ModifierGroup = {
  id: number;
  name: string;
  required: boolean;
  min_select: number;
  max_select: number;
  /** cómo dibujarlo según el rubro: gustos de helado con su color, o tamaños del café */
  display?: 'flavors' | 'sizes' | 'without';
  options: { id: number; name: string; price_extra: number; color?: string; tags?: string[]; ml?: number }[];
};

/** Recomendado para vos: producto real con el motivo (sale de sus propios pedidos) */
export type Recommended = Product & { store: { slug: string; name: string }; reason: string };

export type ProductDetail = Product & { groups: ModifierGroup[]; store: { slug: string; name: string }; rubro?: string };

export type Review = { id: number; rating: number; comment: string | null; reply: string | null; created_at: string; author: string };

export type StoreDetail = {
  store: Store;
  menu: { key: string; title: string; emoji?: string; products: Product[] }[];
  reviews: Review[];
  rating_summary: { count: number; avg: number; bars: { stars: number; count: number; pct: number }[] };
  /** tarjeta de sellos del local (null si no tiene); mine: lo del cliente si entró con su cuenta */
  stamp_card?: StampCard | null;
  /** promos de la caja que valen en la app (2x1, combos, happy hour) */
  promos?: StorePromo[];
};

export type StampCard = { goal: number; reward: string; min_order: number; mine: { stamps: number; missing: number; rewards: number } | null };
export type MyStampCard = { store: { slug: string; name: string; logo_url: string | null }; stamps: number; goal: number; reward: string | null;
  rewards: { code: string; expires_at: string | null }[] };
export type Invite = { enabled: false } | { enabled: true; code: string; link: string; friends: number; waiting: number;
  inviter_points: number; friend_points: number; share_text: string };
export type OrderClaim = { can_claim: true; reasons: { key: string; label: string }[] } | {
  can_claim: false; status: 'abierto' | 'resuelto' | 'rechazado'; reason: string; text: string | null; answer: string | null; resolution: string | null; created_at: string };

export type City = { id: number; slug: string; name: string; province: string | null; center: { lat: number; lng: number } };

export type Home = {
  banners: { id: number; title: string | null; subtitle: string | null; image_url: string | null; button_text: string | null; link: string | null }[];
  /** rubros: con su clave y color (para la grilla del inicio y la página del rubro) */
  store_categories: { id: number; name: string; emoji: string; key?: string; accent?: string }[];
  categories: { id: number; slug: string; name: string; image_url: string | null; emoji: string; hue: number }[];
  promos: Product[];
  /** lo más pedido (destacados primero) */
  popular?: Product[];
  stores: Store[];
  /** ciudad del catálogo (multi-ciudad) y las ciudades para elegir (vacío si hay una sola) */
  city?: City | null;
  cities?: City[];
  /** ahora en la ciudad: cuántos repartidores conectados (solo el número) */
  live?: { couriers: number };
  /** Trappi Market (el local de Trappi) y Tiendas (comercios que no son comida): las dos entradas de arriba del inicio */
  market?: Store | null;
  tiendas?: { count: number } | null;
};

export type CartLine = { product_id: number; quantity: number; modifiers: number[]; name: string; unit_price: number; modifiers_text: string | null; store_slug: string; store_name: string;
  /** producto por peso: cuántos gramos (el precio lo confirma el servidor) */
  grams?: number | null };

/** Promo del local que vale en la app: on (vale ahora), ends_at (para la cuenta regresiva) o start (desde qué hora hoy) */
export type StorePromo = { id: number; name: string; kind: 'nxm' | 'percent' | 'combo'; label: string; on: boolean; start: string | null; end: string | null;
  ends_at: string | null; product_ids: number[]; section_ids: number[] };

export type Quote = {
  store: (Store & { mp_available?: boolean }) | null;
  items: { product_id: number; name: string; quantity: number; unit_price: number; line_total: number; modifiers: number[]; modifiers_text: string | null; line_key: string; grams?: number | null; emoji?: string }[];
  dropped: number;
  subtotal: number;
  shipping: number;
  discount: number;
  /** promos de la caja aplicadas (ya están dentro de discount) */
  promos?: { name: string; amount: number }[];
  promo_discount?: number;
  coupon_error: string | null;
  /** cupón aplicado (el que escribió o el automático del local) */
  coupon_code?: string | null;
  coupon_auto?: boolean;
  total: number;
  minimum_order: number;
  /** puntos Trappi: cuántos tiene y cuántos puede usar en este pedido (lo calcula el servidor) */
  points?: { enabled: boolean; balance: number; usable: number; discount: number; reason: string | null; earn?: number };
  points_discount?: number;
  /** descuento de Trappi para volver (lo calcula el servidor) */
  voucher?: (Voucher & { discount: number; usable: boolean }) | null;
  voucher_discount?: number;
  /** horarios para programar el pedido: hoy, mañana y pasado, cada 15 min */
  schedule?: ScheduleDay[];
  /** "Te puede gustar": lo que más se pide junto con esto en el mismo local */
  together?: Product[];
  /** envío gratis desde un monto (cadetería propia): cuánto falta */
  free_shipping?: { from: number; missing: number } | null;
};

export type ScheduleDay = { date: string; label: string; slots: string[]; values: string[] };
export type SavedAddress = { id: number; label: string; address: string; reference: string | null; lat: number | null; lng: number | null; icon: 'home' | 'work' | 'heart' | 'pin' };

export type Voucher = { id: number; amount: number; min_order: number; expires_at: string; expires_text: string; text: string };
export type Offer = { reminder: { days: number; store_name: string; store_slug: string; order_id: number; products: string[]; text: string } | null; voucher: Voucher | null };

export type MyPoints = { enabled: false } | {
  enabled: true; points: number; value: number; expiring: number; expiring_at: string | null;
  rules: { pesos_per_point: number; point_value: number; min: number; max_percent: number; months: number };
  history: { kind: string; points: number; note: string | null; created_at: string; order_id: number | null }[];
  /** niveles Bronce/Plata/Oro (null si están apagados): los pedidos entregados del último año definen el nivel */
  tier?: Tier | null;
  /** cumpleaños cargado (para el regalo) y los puntos que se acaban de regalar (0 si nada) */
  birthday?: { day: number; month: number } | null;
  birthday_gift?: number;
};

export type TierKey = 'bronce' | 'plata' | 'oro';
export type Tier = { key: TierKey; label: string; emoji: string; bonus: number; orders: number; silver: number; gold: number;
  bonuses: Record<TierKey, number>; birthday_points: number;
  next: { key: TierKey; label: string; emoji: string; missing: number; bonus: number } | null };

export type OrderStep = { status: string; label: string; done: boolean; current: boolean; at: string | null };

export type Substitution = {
  item_id: number; status: 'asked' | 'accepted' | 'removed'; name: string; quantity: number; sub_name: string | null;
  old_price?: number; new_price?: number; diff?: number; expires_at?: string | null;
};

export type Order = {
  id: number;
  status: string;
  status_label: string;
  /** pedido programado: para cuándo lo quiere ('hoy a las 20:15') */
  scheduled_for?: string | null;
  scheduled_label?: string | null;
  /** "Llega aprox. 21:40–21:55": con el tiempo que eligió el local al aceptar o la demora actual */
  eta_text?: string | null;
  created_at: string;
  store: { slug: string; name: string; whatsapp: string | null; eta_min: number; logo_url?: string | null };
  delivery_method: 'delivery' | 'retiro';
  address: string | null;
  steps: OrderStep[];
  items: { product_id?: number; name: string; quantity: number; unit_price?: number; line_total: number; modifiers_text: string | null; image_url?: string | null; available?: boolean; current_price?: number | null; grams?: number | null;
    /** Market: se sacó porque no había / reemplazo aceptado (lo que había pedido) */ removed?: boolean; replaced_name?: string | null }[];
  subtotal: number;
  shipping: number;
  discount: number;
  total: number;
  whatsapp_url: string | null;
  can_review: boolean;
  review: { rating: number; comment: string | null; reply: string | null } | null;
  final: boolean;
  payment?: OrderPayment;
  /** se lo dice al repartidor al recibir (solo delivery y mientras no se entregó) */
  delivery_pin?: string | null;
  /** pago online pendiente: abrir API_URL + pay_path para ir a Mercado Pago */
  pay_path?: string | null;
  /** el repartidor marcó que llegó a la puerta */
  courier_arrived?: boolean;
  /** entregado: Puntos Trappi que sumó con este pedido */
  points_earned?: number;
  /** quién lo lleva (primer nombre y vehículo) */
  courier?: { name: string; vehicle: string | null } | null;
  call_if_missing?: boolean;
  /** peso real: lo que pesó cada producto por peso; status pending = el cliente tiene que aceptar el nuevo total */
  promo_discount?: number;
  promo_text?: string | null;
  /** pedido desde el QR de la mesa: "Mesa 7" */
  table_name?: string | null;
  /** Trappi Mandados: qué se manda, dónde se retira y quién recibe (null en un pedido de un local) */
  errand?: Errand | null;
  /** Market: faltantes. status asked = hay que contestar antes de expires_at (si no, se saca y no se cobra) */
  substitutions?: Substitution[];
  /** pagó online y faltó algo: lo que le devuelven */
  refund_due?: number | null;
  weight?: { status: 'ok' | 'pending' | 'accepted' | 'rejected' | 'fixed' | null; adjusts: boolean; diff: number; margin: number;
    lines: { id: number; name: string; ordered: number; real: number | null; old: number; new: number | null; pct: number | null }[] } | null;
  rubro?: string;
  /** heladería en camino: cuántos minutos hace que salió (estimado por tiempo, no hay sensor) */
  cold?: { minutes_out: number; keeps_min: number; level: number } | null;
  /** para retirar: el número que se dice en el mostrador y para cuándo está */
  pickup?: { code: string; ready_at: string | null; rubro: string } | null;
  /** hay un repartidor asignado: se puede chatear con él */
  chat?: boolean;
  /** no se pudo entregar (por ejemplo, el cliente no apareció) */
  delivery_issue?: string | null;
  /** ruta (API_URL + proof_photo) de la foto de prueba de la entrega */
  proof_photo?: string | null;
  /** seguimiento en vivo (solo mientras el pedido está en curso con repartidor) */
  tracking?: Tracking | null;
  /** reclamo: si todavía se puede hacer (hasta 48 h de entregado) o cómo va el que ya hizo */
  claim?: OrderClaim | null;
};

type LatLng = { lat: number; lng: number };
/** Dónde está el repartidor y cuánto falta. other_delivery: lleva varios pedidos y primero entrega otro (no se muestra dónde está). */
export type Tracking = {
  stage: 'to_store' | 'to_you' | 'other_delivery';
  name: string;
  vehicle: string;
  /** el personaje que eligió el repartidor en su app (emoji) y su color; null si no eligió */
  avatar?: string | null;
  color?: string | null;
  courier: (LatLng & { at: string }) | null;
  store: LatLng | null;
  home: LatLng | null;
  eta_min: number | null;
  ahead?: number;
};

export type ChatMessage = { id: number; sender: 'courier' | 'customer' | 'store' | 'system'; text: string | null; photo: string | null; at: string };
export type OrderChat = { ok: true; can_write: boolean; courier: string | null; messages: ChatMessage[] };

export type PaymentMethod = 'efectivo' | 'transferencia' | 'mercadopago';

export type OrderPayment = {
  method: PaymentMethod | string;
  label: string;
  paid: boolean;
  transfer_alias: string | null;
  cash_with: number | null;
  change: number | null;
  online?: boolean;
  status?: string | null;
  status_text?: string;
};

export type UserLocation = { lat: number; lng: number; label: string };

/** Cuenta del cliente (entra con un código por email). */
export type Account = {
  id: number; email: string; name: string | null; picture_url: string | null;
  first_name: string; last_name: string; phone: string; address: string; reference: string;
  /** "Recomendado para vos" con sus pedidos (lo puede apagar) */
  personalize?: boolean;
  /** acepta novedades y descuentos por email o notificación */
  marketing_opt_in?: boolean;
};

/** Trappi AI: tarjetas con datos reales que salieron de las herramientas del backend. */
export type AiCard = { type: 'store'; id: number; store: Store } | { type: 'product'; id: number; product: Product & { store: { slug: string; name: string } } };
export type AiReply = { ok: true; mode: 'ai' | 'basic'; reply: string; cards: AiCard[]; cart_changed: boolean; cart: CartLine[] | null; state: string };

// ---------- Trappi Viajes ----------
export type RideVehicle = 'auto' | 'moto';
export type RidePlace = { lat: number; lng: number; address?: string | null; note?: string | null };
export type RideOption = {
  company_id: number; company: string; logo_url: string | null; vehicle: RideVehicle; rating: number | null; rating_count: number;
  price: number; eta_min: number | null; available: boolean; badge?: 'Mejor precio' | 'Más rápido';
};
export type RideQuote = { ok: true; km: number; minutes: number; estimated: boolean; night: boolean; options: RideOption[] };
export type RideStatus = 'buscando' | 'asignado' | 'en_puerta' | 'en_viaje' | 'finalizado' | 'cancelado' | 'sin_conductor';
export type Ride = {
  id: number; status: RideStatus; label: string; vehicle: RideVehicle;
  company: { id: number; name: string; phone: string | null };
  origin: RidePlace; dest: RidePlace; km: number; minutes: number | null; night: boolean;
  price: number; wait_charge: number; total: number; payment: string;
  pin: string | null;
  driver: { name: string; vehicle: string; car_model: string | null; plate: string | null; rating: number | null; phone: string | null } | null;
  tracking: { driver: { lat: number; lng: number; at: string } | null; eta_min: number | null } | null;
  can_cancel: boolean; can_rate: boolean; rating: number | null; rating_tags: string[]; cancel_reason: string | null;
  created_at: string | null; started_at: string | null; finished_at: string | null;
};

/** La cuenta de la mesa (la arma y la sube la caja del local; acá solo se muestra) */
export type TableTab = { table: string; items: { name: string; quantity: number; unit_price: number; total: number; modifiers_text?: string }[];
  subtotal: number; promo_discount: number; total: number; updated_at: string | null; calls: ('mozo' | 'cuenta')[]; split?: { people: number; each: number } };

// ---------- Trappi Mandados ----------
export type ErrandPlace = { lat: number; lng: number; address: string; note?: string };
export type ErrandConfig = { enabled: boolean; kinds: { code: string; label: string }[]; sizes: { code: string; label: string }[]; forbidden: string; payment: string; payments?: string[] };
export type Errand = {
  kind: string; kind_label: string; size: string; size_label: string; what: string | null;
  pickup: { address: string; lat: number; lng: number; name?: string; phone?: string; note?: string };
  recipient: { name?: string; phone?: string; note?: string };
};

/** Tiendas: los comercios que no son comida, con sus rubros para filtrar. */
export type TiendaRubro = { id: number; name: string; key: string; label: string; emoji: string; count: number };
