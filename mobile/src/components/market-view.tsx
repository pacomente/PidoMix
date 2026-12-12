import Ionicons from '@expo/vector-icons/Ionicons';
import { Image } from 'expo-image';
import { useMemo, useState } from 'react';
import { Pressable, RefreshControl, ScrollView, StyleSheet, Text, TextInput, useWindowDimensions, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { Ill } from '@/components/kit';
import { mainPromo, promoFor, useCountdown } from '@/components/promos';
import { shipText } from '@/components/store-card';
import { MARKET } from '@/components/verticals';
import { api } from '@/lib/api';
import { money } from '@/lib/format';
import { colors } from '@/lib/theme';
import type { Product, Store, StorePromo } from '@/lib/types';
import { useFetch } from '@/lib/useFetch';
import { useApp } from '@/state/app-state';

type Section = { key: string; title: string; emoji?: string; products: Product[] };

/**
 * Trappi Market por dentro: encabezado noche con el buscador, la grilla de categorías ilustradas, la promo del momento
 * en lima, «Lo más pedido» para sumar en un toque y la góndola de la categoría elegida. Los datos y el carrito son los
 * de cualquier local (store/[slug].tsx): solo cambia cómo se ve.
 */
export function MarketView({ store: s, menu, promos, fav, onFav, onBack, refreshing, onRefresh, canOrder, qtyOf, add, less, cartCount, cartTotal, onCart }: {
  store: Store; menu: Section[]; promos: StorePromo[]; fav: boolean; onFav: () => void; onBack: () => void; refreshing: boolean; onRefresh: () => void;
  canOrder: boolean; qtyOf: (p: Product) => number; add: (p: Product) => void; less: (p: Product) => void; cartCount: number; cartTotal: number; onCart: () => void;
}) {
  const insets = useSafeAreaInsets();
  const { width } = useWindowDimensions();
  // 4 categorías y 2 productos por fila, siempre (16 de margen a cada lado; 8 y 10 entre tarjetas)
  const catW = Math.floor((width - 32 - 24) / 4), cellW = Math.floor((width - 32 - 10) / 2);
  const [q, setQ] = useState('');
  const [cat, setCat] = useState<string | null>(null);
  const promo = mainPromo(promos);
  const term = q.trim().toLowerCase();
  const shown = useMemo(() => menu
    .filter(m => !cat || m.key === cat)
    .map(m => ({ ...m, products: term ? m.products.filter(p => `${p.name} ${p.description ?? ''}`.toLowerCase().includes(term)) : m.products }))
    .filter(m => m.products.length), [menu, cat, term]);
  const all = menu.flatMap(m => m.products);
  const { orders } = useApp();
  // «Lo que más pedís»: lo que este cliente compró antes en el Market (de sus pedidos guardados en el teléfono)
  const refs = orders.slice(0, 15).map(o => ({ id: o.id, token: o.token }));
  const past = useFetch(() => (refs.length ? api.orders(refs).then(r => r.orders).catch(() => []) : Promise.resolve([])), [refs.map(r => r.id).join(',')]);
  const mine = useMemo(() => {
    const times = new Map<number, number>();
    for (const o of past.data ?? []) {
      if (o.store.slug !== s.slug || o.status === 'CANCELADO') continue;
      for (const it of o.items) if (it.product_id) times.set(it.product_id, (times.get(it.product_id) ?? 0) + it.quantity);
    }
    return all.filter(p => times.has(p.id) && !p.sold_out).sort((a, b) => (times.get(b.id) ?? 0) - (times.get(a.id) ?? 0)).slice(0, 10);
  }, [past.data, all, s.slug]);
  const deals = all.filter(p => !p.sold_out && (promoFor(promos, p) || (p.previous_price && p.previous_price > p.price))).slice(0, 12);
  const chosen = cat ? menu.find(m => m.key === cat) : null;
  const popular = (all.filter(p => p.featured && !p.sold_out).length >= 2 ? all.filter(p => p.featured && !p.sold_out) : all.filter(p => !p.sold_out)).slice(0, 10);
  const emojiOf = (p: Product) => menu.find(m => m.products.includes(p))?.emoji || p.emoji;
  const night = new Date().getHours() >= 19 || new Date().getHours() < 5;
  const closes = s.closes_text?.replace(/las 0?(\d{1,2}):00$/, 'las $1');
  const card = { qtyOf, add, less, canOrder, emojiOf };

  return (
    <View style={{ flex: 1, backgroundColor: colors.bg }}>
      <ScrollView contentContainerStyle={{ paddingBottom: cartCount ? insets.bottom + 100 : insets.bottom + 30 }} keyboardShouldPersistTaps="handled"
        refreshControl={<RefreshControl refreshing={refreshing} onRefresh={onRefresh} tintColor={MARKET.lime} />}>
        <View style={[st.head, { paddingTop: insets.top + 10 }]}>
          <View style={st.glow} pointerEvents="none" />
          <View style={st.row}>
            <Pressable onPress={onBack} style={st.round} hitSlop={8} accessibilityRole="button" accessibilityLabel="Volver"><Ionicons name="chevron-back" size={22} color="#fff" /></Pressable>
            <Text style={st.title} accessibilityRole="header">Trappi <Text style={{ color: MARKET.lime }}>Market</Text></Text>
            <Pressable onPress={onFav} style={st.round} hitSlop={8} accessibilityRole="button" accessibilityLabel={fav ? 'Sacar de favoritos' : 'Agregar a favoritos'}>
              <Ionicons name={fav ? 'heart' : 'heart-outline'} size={20} color={fav ? '#FB7185' : '#fff'} />
            </Pressable>
          </View>
          <View style={st.pills}>
            {s.is_open ? <Text style={[st.pill, st.pillLime]}>⚡ Llega en {s.eta_min}–{s.eta_max} min</Text> : <Text style={[st.pill, st.pillLime]}>{s.open_text || 'Cerrado ahora'}</Text>}
            {s.is_open && closes ? <Text style={st.pill}>{closes}</Text> : null}
            {s.delivery_enabled ? <Text style={st.pill}>Envío {shipText(s)}</Text> : null}
            {s.minimum_order > 0 ? <Text style={st.pill}>Mínimo {money(s.minimum_order)}</Text> : null}
          </View>
          <View style={st.search}>
            <Ionicons name="search" size={18} color={colors.muted} />
            <TextInput value={q} onChangeText={setQ} placeholder="Buscá en Trappi Market" placeholderTextColor={colors.muted} style={st.searchInput}
              returnKeyType="search" accessibilityLabel="Buscar en Trappi Market" />
            {q ? <Pressable onPress={() => setQ('')} hitSlop={10} accessibilityLabel="Borrar la búsqueda"><Ionicons name="close-circle" size={18} color={colors.muted} /></Pressable> : null}
          </View>
        </View>

        {!term && !chosen ? (
          <View style={st.cats}>
            {menu.map(m => {
              const on = cat === m.key;
              return (
                <Pressable key={m.key} onPress={() => setCat(on ? null : m.key)} style={[st.cat, { width: catW }, on && st.catOn]} accessibilityRole="radio" accessibilityState={{ checked: on }} accessibilityLabel={m.title}>
                  <Ill e={m.emoji || '🛒'} size={36} />
                  <Text style={[st.catText, on && { color: '#fff' }]} numberOfLines={1}>{m.title}</Text>
                </Pressable>
              );
            })}
          </View>
        ) : null}

        {promo && !term ? <PromoBanner promo={promo} /> : null}

        {term || chosen ? (
          // buscando o con una categoría elegida: la góndola completa, de a dos
          <>
            {chosen && !term ? (
              <Pressable onPress={() => setCat(null)} style={st.backCats} accessibilityRole="button" accessibilityLabel="Ver todas las categorías">
                <Ionicons name="chevron-back" size={16} color={colors.brand} /><Text style={st.backCatsText}>Todas las categorías</Text>
              </Pressable>
            ) : null}
            {shown.map(m => (
              <View key={m.key}>
                <Text style={st.h2}>{m.title}</Text>
                <View style={st.grid}>
                  {m.products.map(p => <View key={p.id} style={{ width: cellW }}><ProductCard p={p} promo={promoFor(promos, p)} {...card} /></View>)}
                </View>
              </View>
            ))}
          </>
        ) : (
          // portada: filas que se deslizan (promos, lo tuyo, lo más pedido y cada categoría con «Ver todo»)
          <>
            {deals.length ? (
              <View style={st.deals}>
                <Rail title="Promos" note={`${deals.length} con descuento`} products={deals} promos={promos} card={card} onDark />
              </View>
            ) : null}
            {mine.length ? <Rail title="Lo que más pedís" products={mine} promos={promos} card={card} /> : null}
            {popular.length ? <Rail title={night ? 'Lo más pedido de noche' : 'Lo más pedido'} products={popular} promos={promos} card={card} /> : null}
            {menu.map(m => (
              <Rail key={m.key} title={m.title} products={m.products.slice(0, 12)} promos={promos} card={card}
                action={m.products.length > 3 ? { label: `Ver todo (${m.products.length})`, onPress: () => setCat(m.key) } : undefined} />
            ))}
          </>
        )}
        {(term || chosen) && !shown.length ? <Text style={st.empty}>{term ? `No hay productos con «${q.trim()}».` : 'Todavía no hay productos cargados.'}</Text> : null}
      </ScrollView>

      {cartCount > 0 ? (
        <Pressable onPress={onCart} style={[st.cartBar, { bottom: insets.bottom + 12 }]} accessibilityRole="button" accessibilityLabel={`Ver mi pedido: ${cartCount} productos, ${money(cartTotal)}`}>
          <Text style={st.cartText}>Ver mi pedido</Text>
          <Text style={st.cartPill}>{cartCount} · {money(cartTotal)}</Text>
        </Pressable>
      ) : null}
    </View>
  );
}

type CardProps = { qtyOf: (p: Product) => number; add: (p: Product) => void; less: (p: Product) => void; canOrder: boolean; emojiOf: (p: Product) => string };

/** Una fila que se desliza de costado: título, «Ver todo» y las tarjetas. */
function Rail({ title, note, action, products, promos, card, onDark }: {
  title: string; note?: string; action?: { label: string; onPress: () => void }; products: Product[]; promos: StorePromo[]; card: CardProps; onDark?: boolean;
}) {
  return (
    <View>
      <View style={st.railHead}>
        <Text style={[st.railTitle, onDark && { color: MARKET.night }]}>{title}</Text>
        {action ? (
          <Pressable onPress={action.onPress} hitSlop={10} accessibilityRole="button" accessibilityLabel={`${action.label} de ${title}`}>
            <Text style={st.railAction}>{action.label}</Text>
          </Pressable>
        ) : note ? <Text style={[st.railNote, onDark && { color: '#3B4A12' }]}>{note}</Text> : null}
      </View>
      <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ paddingHorizontal: 16, gap: 10 }}>
        {products.map(p => <ProductCard key={p.id} p={p} promo={promoFor(promos, p)} width={138} {...card} />)}
      </ScrollView>
    </View>
  );
}

/** La promo del momento en lima: "2×1 en cervezas · hoy de 20 a 23 · termina en 1:20:05". */
function PromoBanner({ promo }: { promo: StorePromo }) {
  const left = useCountdown(promo.on ? promo.ends_at : null);
  const when = promo.start && promo.end ? `Hoy de ${promo.start} a ${promo.end}` : 'Todo el día';
  const sub = !promo.on ? `Arranca hoy a las ${promo.start}` : left ? `${when} · termina en ${left}` : when;
  return (
    <View style={st.promo} accessible accessibilityLabel={`${promo.name}. ${sub}`}>
      <View style={{ flex: 1 }}>
        <Text style={st.promoTitle}>{promo.name}</Text>
        <Text style={st.promoSub}>{sub}</Text>
      </View>
      <Ill e="🍻" size={48} />
    </View>
  );
}

function ProductCard({ p, promo, width, qtyOf, add, less, canOrder, emojiOf }: {
  p: Product; promo: StorePromo | null; width?: number; qtyOf: (p: Product) => number; add: (p: Product) => void; less: (p: Product) => void;
  canOrder: boolean; emojiOf: (p: Product) => string;
}) {
  const qty = qtyOf(p);
  const off = !!p.previous_price && p.previous_price > p.price;
  const disabled = !canOrder || p.sold_out;
  return (
    <View style={[st.card, width ? { width } : null, p.sold_out && { opacity: 0.55 }]}>
      <View style={st.img}>
        {p.image_url ? <Image source={{ uri: p.image_url }} style={StyleSheet.absoluteFill} contentFit="cover" /> : <Ill e={emojiOf(p)} size={50} />}
        {promo ? <Text style={st.badge}>{promo.label}</Text> : off ? <Text style={st.badge}>-{Math.round((1 - p.price / p.previous_price!) * 100)} %</Text> : null}
        {qty > 0 ? (
          <View style={st.stepper}>
            <Pressable onPress={() => less(p)} hitSlop={6} style={st.stepBtn} accessibilityLabel={`Sacar uno de ${p.name}`}><Ionicons name="remove" size={16} color="#fff" /></Pressable>
            <Text style={st.stepQty}>{qty}</Text>
            <Pressable onPress={() => add(p)} hitSlop={6} style={st.stepBtn} disabled={disabled} accessibilityLabel={`Sumar otro ${p.name}`}><Ionicons name="add" size={16} color="#fff" /></Pressable>
          </View>
        ) : (
          <Pressable onPress={() => add(p)} disabled={disabled} style={[st.add, disabled && { opacity: 0.4 }]} hitSlop={6} accessibilityRole="button" accessibilityLabel={`Agregar ${p.name}`}>
            <Ionicons name="add" size={20} color="#fff" />
          </Pressable>
        )}
      </View>
      <Text style={st.name} numberOfLines={2}>{p.name.replace(/ (\S{1,3})$/, '\u00a0$1')}</Text>
      {p.description ? <Text style={st.desc} numberOfLines={1}>{p.description}</Text> : null}
      <Text style={st.price}>{p.sold_out ? 'Sin stock' : money(p.price)}{off ? <Text style={st.was}>  {money(p.previous_price!)}</Text> : null}</Text>
      {p.unit_price_text && !p.sold_out ? <Text style={st.unit}>{p.unit_price_text}</Text> : null}
    </View>
  );
}

const st = StyleSheet.create({
  head: { backgroundColor: MARKET.night, paddingHorizontal: 16, paddingBottom: 18, borderBottomLeftRadius: 28, borderBottomRightRadius: 28, overflow: 'hidden' },
  glow: { position: 'absolute', right: -70, top: -70, width: 220, height: 220, borderRadius: 110, backgroundColor: 'rgba(139,77,255,.35)' },
  row: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  round: { width: 40, height: 40, borderRadius: 13, backgroundColor: 'rgba(255,255,255,.12)', alignItems: 'center', justifyContent: 'center' },
  title: { flex: 1, color: '#fff', fontSize: 26, fontWeight: '900', letterSpacing: -0.7 },
  pills: { flexDirection: 'row', flexWrap: 'wrap', gap: 6, marginTop: 12 },
  pill: { color: '#fff', fontSize: 12.5, fontWeight: '800', backgroundColor: 'rgba(255,255,255,.12)', borderRadius: 99, paddingHorizontal: 10, paddingVertical: 5, overflow: 'hidden' },
  pillLime: { backgroundColor: MARKET.lime, color: MARKET.night },
  search: { marginTop: 14, flexDirection: 'row', alignItems: 'center', gap: 8, backgroundColor: '#fff', borderRadius: 15, height: 48, paddingHorizontal: 14 },
  searchInput: { flex: 1, fontSize: 15.5, color: colors.ink },
  cats: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, paddingHorizontal: 16, marginTop: 16 },
  cat: { height: 86, backgroundColor: '#fff', borderRadius: 16, alignItems: 'center', justifyContent: 'center', gap: 4, paddingHorizontal: 4 },
  catOn: { backgroundColor: MARKET.night },
  catText: { fontSize: 12, fontWeight: '800', color: colors.ink },
  promo: { flexDirection: 'row', alignItems: 'center', gap: 10, backgroundColor: MARKET.lime, borderRadius: 18, marginHorizontal: 16, marginTop: 14, padding: 14 },
  promoTitle: { color: MARKET.night, fontSize: 17, fontWeight: '900' },
  promoSub: { color: '#3B4A12', fontSize: 12.5, fontWeight: '700', marginTop: 2 },
  h2: { fontSize: 19, fontWeight: '900', color: colors.ink, paddingHorizontal: 16, marginTop: 22, marginBottom: 10, letterSpacing: -0.3 },
  grid: { flexDirection: 'row', flexWrap: 'wrap', gap: 10, paddingHorizontal: 16 },
  card: { backgroundColor: '#fff', borderRadius: 16, padding: 10 },
  img: { height: 96, borderRadius: 12, backgroundColor: '#F5F1FC', alignItems: 'center', justifyContent: 'center', overflow: 'hidden' },
  badge: { position: 'absolute', left: 6, top: 6, backgroundColor: MARKET.lime, color: MARKET.night, fontWeight: '900', fontSize: 11.5, borderRadius: 8, paddingHorizontal: 6, paddingVertical: 2, overflow: 'hidden' },
  add: { position: 'absolute', right: 6, bottom: 6, width: 34, height: 34, borderRadius: 17, backgroundColor: colors.brand, alignItems: 'center', justifyContent: 'center' },
  stepper: { position: 'absolute', right: 6, bottom: 6, flexDirection: 'row', alignItems: 'center', backgroundColor: colors.brand, borderRadius: 17, height: 34, paddingHorizontal: 4 },
  stepBtn: { width: 28, height: 28, alignItems: 'center', justifyContent: 'center' },
  stepQty: { color: '#fff', fontWeight: '900', fontSize: 14, minWidth: 18, textAlign: 'center' },
  name: { fontSize: 13.5, fontWeight: '800', color: colors.ink, marginTop: 8, lineHeight: 17 },
  desc: { fontSize: 11.5, color: colors.muted, marginTop: 1 },
  price: { fontSize: 15, fontWeight: '900', color: colors.ink, marginTop: 4 },
  was: { fontSize: 12, fontWeight: '600', color: colors.muted, textDecorationLine: 'line-through' },
  deals: { backgroundColor: MARKET.lime, marginTop: 18, paddingBottom: 16, borderRadius: 24, marginHorizontal: 8 },
  railHead: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', paddingHorizontal: 16, marginTop: 20, marginBottom: 10, gap: 10 },
  railTitle: { flex: 1, fontSize: 19, fontWeight: '900', color: colors.ink, letterSpacing: -0.3 },
  railAction: { color: colors.brand, fontWeight: '800', fontSize: 14 },
  railNote: { color: colors.muted, fontWeight: '700', fontSize: 13 },
  backCats: { flexDirection: 'row', alignItems: 'center', gap: 4, alignSelf: 'flex-start', marginLeft: 16, marginTop: 16, backgroundColor: '#fff', borderRadius: 99, paddingHorizontal: 12, paddingVertical: 8 },
  backCatsText: { color: colors.brand, fontWeight: '800', fontSize: 13.5 },
  unit: { fontSize: 11, color: colors.muted, marginTop: 1 },
  empty: { textAlign: 'center', color: colors.muted, marginTop: 30, paddingHorizontal: 24 },
  cartBar: { position: 'absolute', left: 16, right: 16, minHeight: 58, borderRadius: 18, backgroundColor: colors.brand, flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', paddingHorizontal: 18,
    shadowColor: colors.brand, shadowOpacity: 0.4, shadowRadius: 14, shadowOffset: { width: 0, height: 8 }, elevation: 8 },
  cartText: { color: '#fff', fontWeight: '900', fontSize: 16 },
  cartPill: { color: '#fff', fontWeight: '800', fontSize: 14, backgroundColor: 'rgba(255,255,255,.2)', borderRadius: 10, paddingHorizontal: 10, paddingVertical: 4, overflow: 'hidden' },
});
