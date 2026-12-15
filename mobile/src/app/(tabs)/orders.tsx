import Ionicons from '@expo/vector-icons/Ionicons';
import { Image } from 'expo-image';
import { Link, router, useFocusEffect } from 'expo-router';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { Pressable, RefreshControl, ScrollView, StyleSheet, Text, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { Ill } from '@/components/kit';
import { Button, Empty, ErrorState, Loading } from '@/components/ui';
import { api } from '@/lib/api';
import { useRepeat } from '@/lib/repeat';
import { money } from '@/lib/format';
import { colors, radius } from '@/lib/theme';
import type { Order } from '@/lib/types';
import { useFetch } from '@/lib/useFetch';
import { useApp } from '@/state/app-state';

const MONTHS = ['Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio', 'Julio', 'Agosto', 'Septiembre', 'Octubre', 'Noviembre', 'Diciembre'];
const DAYS = ['dom', 'lun', 'mar', 'mié', 'jue', 'vie', 'sáb'];
const FILTERS = [{ key: 'all', label: 'Todos' }, { key: 'live', label: 'En curso' }, { key: 'fav', label: 'Favoritos', icon: 'heart' }, { key: 'done', label: 'Entregados' }, { key: 'cancel', label: 'Cancelados' }] as const;
/** ilustración del local por su nombre (en la lista no viene el rubro) */
const storeIll = (name: string): [string, string] => {
  const n = name.toLowerCase();
  const m: [string, string, string][] = [['carnic', '🥩', '#FFE4EC'], ['super', '🛒', '#E6F8EE'], ['súper', '🛒', '#E6F8EE'], ['kiosco', '🍬', '#FCE7F3'], ['farmac', '💊', '#E0F2FE'],
    ['pizz', '🍕', '#FFF3E2'], ['burger', '🍔', '#FFF3E2'], ['hambur', '🍔', '#FFF3E2'], ['helad', '🍦', '#FCE7F3'], ['verdul', '🥕', '#E6F8EE'], ['panad', '🥐', '#FEF6C3'], ['sushi', '🍣', '#FFF1F2']];
  const hit = m.find(([k]) => n.includes(k));
  return hit ? [hit[1], hit[2]] : ['🛍️', '#F3E8FF'];
};
type FilterKey = typeof FILTERS[number]['key'];

const statusColor = (o: Order) => (o.status === 'ENTREGADO' ? colors.good : o.status === 'CANCELADO' ? colors.bad : colors.brand);
const dayLabel = (iso: string) => { const d = new Date(iso); return `${DAYS[d.getDay()]} ${String(d.getDate()).padStart(2, '0')} de ${MONTHS[d.getMonth()].slice(0, 3).toLowerCase()}`; };

export default function OrdersScreen() {
  const insets = useSafeAreaInsets();
  const { orders, ready, account, rememberOrder, favorites } = useApp();
  const [filter, setFilter] = useState<FilterKey>('all');
  const refs = orders.map(o => ({ id: o.id, token: o.token }));
  const key = refs.map(r => r.id).join(',') + (account ? `|${account.id}` : '');
  // los pedidos guardados en el teléfono y, con cuenta, también los hechos desde otros dispositivos
  const res = useFetch(async () => {
    const [local, mine] = await Promise.all([
      refs.length ? api.orders(refs) : Promise.resolve({ orders: [] as Order[] }),
      account ? api.myOrders().catch(() => ({ orders: [] as Order[] })) : Promise.resolve({ orders: [] as Order[] }),
    ]);
    const byId = new Map<number, Order>();
    [...mine.orders, ...local.orders].forEach(o => byId.set(o.id, o));
    return { orders: [...byId.values()].sort((a, b) => b.created_at.localeCompare(a.created_at)) };
  }, [key]);
  // los de la cuenta que no estaban en el teléfono se guardan, así se puede abrir su seguimiento
  useEffect(() => {
    (res.data?.orders ?? []).forEach(o => {
      const token = (o as Order & { token?: string }).token;
      if (token && !orders.some(x => x.id === o.id)) rememberOrder({ id: o.id, token, store_name: o.store.name, created_at: o.created_at, fromAccount: true });
    });
  }, [res.data]); // eslint-disable-line react-hooks/exhaustive-deps
  // al volver a la pestaña se actualizan los estados
  useFocusEffect(useCallback(() => { if (key) res.refresh(); }, [key])); // eslint-disable-line react-hooks/exhaustive-deps

  // los que están en curso van arriba, en grande; abajo el historial por mes
  const live = useMemo(() => (res.data?.orders ?? []).filter(o => !o.final && (filter === 'all' || filter === 'live' || (filter === 'fav' && favorites.includes(o.store.slug)))), [res.data, filter, favorites]);
  const groups = useMemo(() => {
    const list = (res.data?.orders ?? []).filter(o => o.final && (filter === 'all' || (filter === 'fav' ? favorites.includes(o.store.slug)
      : filter === 'done' ? o.status === 'ENTREGADO' : filter === 'cancel' && o.status === 'CANCELADO')));
    const out: { title: string; orders: Order[] }[] = [];
    const year = new Date().getFullYear();
    list.forEach(o => {
      const d = new Date(o.created_at);
      const title = MONTHS[d.getMonth()] + (d.getFullYear() !== year ? ` ${d.getFullYear()}` : '');
      if (out[out.length - 1]?.title !== title) out.push({ title, orders: [] });
      out[out.length - 1].orders.push(o);
    });
    return out;
  }, [res.data, filter, favorites]);

  const repeat = useRepeat();

  if (!ready || (res.loading && !res.data)) return <Loading />;
  if (res.error && !res.data) return <ErrorState message={res.error} onRetry={res.reload} />;
  const empty = !(res.data?.orders ?? []).length;

  return (
    <View style={{ flex: 1, backgroundColor: '#fff' }}>
      <View style={[st.head, { paddingTop: insets.top + 10 }]}>
        <Text style={st.title}>Mis pedidos</Text>
        <Pressable onPress={() => router.push('/cart')} hitSlop={10} accessibilityLabel="Mi pedido" style={st.cartIcon}><Ionicons name="cart-outline" size={28} color={colors.ink} /></Pressable>
      </View>
      <ScrollView contentContainerStyle={{ paddingBottom: 32, flexGrow: 1 }}
        refreshControl={<RefreshControl refreshing={res.refreshing} onRefresh={res.refresh} tintColor={colors.brand} />}>
        {!empty && (
          <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={st.pills}>
            {FILTERS.map(f => (
              <Pressable key={f.key} onPress={() => setFilter(f.key)} style={[st.pill, filter === f.key && st.pillOn, { flexDirection: 'row', alignItems: 'center', gap: 6 }]}
                accessibilityRole="radio" accessibilityState={{ checked: filter === f.key }}>
                {'icon' in f && <Ionicons name={filter === f.key ? 'heart' : 'heart-outline'} size={16} color={filter === f.key ? '#fff' : colors.ink} />}
                <Text style={[st.pillText, filter === f.key && { color: '#fff' }]}>{f.label}</Text>
              </Pressable>
            ))}
          </ScrollView>
        )}
        {empty && <Empty emoji="🧾" title="Todavía no hiciste pedidos" text="Cuando pidas algo vas a poder seguirlo desde acá."
          action={<Link href="/" asChild><Button title="Explorar comercios" style={{ marginTop: 12 }} /></Link>} />}
        {!empty && !groups.length && !live.length && <Empty emoji="🧾" title="No hay pedidos con ese filtro" />}
        {live.map(o => (
          <Pressable key={o.id} style={st.live} onPress={() => router.push({ pathname: '/order/[id]', params: { id: String(o.id) } })} accessibilityRole="button" accessibilityLabel={`Seguir el pedido de ${o.store.name}`}>
            <View style={st.liveGlow} />
            <View style={[st.liveAv, { backgroundColor: o.tracking?.color || 'rgba(255,255,255,.2)' }]}><Ill e={o.tracking?.avatar || storeIll(o.store.name)[0]} size={30} /></View>
            <View style={{ flex: 1 }}>
              <Text style={st.liveStore} numberOfLines={1}>{o.store.name}</Text>
              <Text style={st.liveSub} numberOfLines={2}>{o.tracking ? `${o.tracking.name} va en camino` : o.status_label}{o.delivery_pin ? ` · PIN ${o.delivery_pin}` : ''}</Text>
            </View>
            {o.tracking?.eta_min ? (
              <View style={st.liveMin}><Text style={st.liveMinN}>{o.tracking.eta_min}</Text><Text style={st.liveMinT}>min</Text></View>
            ) : <Ionicons name="chevron-forward" size={22} color="#fff" />}
          </Pressable>
        ))}
        {groups.map(g => (
          <View key={g.title}>
            <Text style={st.month}>{g.title}</Text>
            {g.orders.map(o => {
              const canRepeat = o.final && o.items.some(i => i.available);
              const kept = o.items.filter(i => !i.removed);  // lo que no había no se muestra como pedido
              const gone = o.items.filter(i => i.removed);
              const thumbs = kept.filter(i => i.image_url).slice(0, 6);
              return (
                <View key={o.id} style={st.card}>
                  <Pressable style={st.top} onPress={() => router.push({ pathname: '/order/[id]', params: { id: String(o.id) } })} accessibilityLabel={`Pedido ${o.id} de ${o.store.name}`}>
                    <View style={[st.logo, { backgroundColor: storeIll(o.store.name)[1] }]}>
                      {o.store.logo_url ? <Image source={{ uri: o.store.logo_url }} style={StyleSheet.absoluteFill} contentFit="cover" accessibilityIgnoresInvertColors />
                        : <Ill e={storeIll(o.store.name)[0]} size={32} />}
                    </View>
                    <View style={{ flex: 1, gap: 2 }}>
                      <View style={st.rowBetween}>
                        <Text style={st.store} numberOfLines={2}>{o.store.name}</Text>
                        <View style={[st.status, { backgroundColor: o.status === 'CANCELADO' ? colors.badSoft : colors.goodSoft }]}><Text style={[st.statusText, { color: statusColor(o) }]}>{o.status_label}</Text></View>
                      </View>
                      <Text style={st.when}>{dayLabel(o.created_at)} · <Text style={{ fontWeight: '800', color: colors.ink }}>{money(o.total)}</Text></Text>
                      {kept.length > 0 && <Text style={st.items} numberOfLines={1}>{kept.map(i => `${i.quantity}× ${i.name}`).join(', ')}</Text>}
                      {gone.length > 0 && <Text style={st.gone} numberOfLines={1}>No había: <Text style={{ textDecorationLine: 'line-through' }}>{gone.map(i => i.name).join(', ')}</Text>{kept.length ? '' : ' · no se cobró'}</Text>}
                      {o.can_review ? <Text style={st.review}>★ Calificá tu pedido</Text>
                        : !!o.review && <Text style={{ color: '#F59E0B', letterSpacing: 1 }}>{'★'.repeat(o.review.rating)}<Text style={{ color: colors.line }}>{'★'.repeat(5 - o.review.rating)}</Text></Text>}
                    </View>
                  </Pressable>
                  {thumbs.length > 0 && (
                    <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: 10, paddingLeft: 78, paddingRight: 16 }}>
                      {thumbs.map((i, n) => <View key={n} style={st.thumb}><Image source={{ uri: i.image_url! }} style={StyleSheet.absoluteFill} contentFit="cover" /></View>)}
                    </ScrollView>
                  )}
                  {o.final ? (
                    <View style={st.btns}>
                      <Pressable style={[st.repeat, st.repeatMain, !canRepeat && { opacity: 0.45 }]} onPress={() => repeat(o)} disabled={!canRepeat} accessibilityRole="button" accessibilityLabel="Repetir pedido">
                        <Ionicons name="refresh" size={19} color="#fff" /><Text style={[st.repeatText, { color: '#fff' }]}>Repetir</Text>
                      </Pressable>
                      <Pressable style={st.detail} onPress={() => router.push({ pathname: '/order/[id]', params: { id: String(o.id) } })} accessibilityRole="button" hitSlop={8}>
                        <Text style={st.detailText}>Ver detalle</Text><Ionicons name="chevron-forward" size={16} color={colors.brand} />
                      </Pressable>
                    </View>
                  ) : (
                    <Pressable style={[st.repeat, { backgroundColor: colors.brand }]} onPress={() => router.push({ pathname: '/order/[id]', params: { id: String(o.id) } })} accessibilityRole="button">
                      <Ionicons name="navigate-outline" size={20} color="#fff" /><Text style={[st.repeatText, { color: '#fff' }]}>Seguir mi pedido</Text>
                    </Pressable>
                  )}
                </View>
              );
            })}
          </View>
        ))}
      </ScrollView>
    </View>
  );
}

const st = StyleSheet.create({
  head: { alignItems: 'center', paddingBottom: 8, backgroundColor: '#fff' },
  title: { fontSize: 26, fontWeight: '900', color: colors.ink, letterSpacing: -0.6, alignSelf: 'flex-start', paddingHorizontal: 18 },
  cartIcon: { position: 'absolute', right: 16, bottom: 6 },
  pills: { paddingHorizontal: 16, gap: 10, paddingVertical: 12 },
  pill: { paddingHorizontal: 18, height: 42, justifyContent: 'center', borderRadius: radius.pill, backgroundColor: '#F2F1F5' },
  pillOn: { backgroundColor: colors.ink },
  pillText: { fontWeight: '700', color: colors.ink, fontSize: 15 },
  live: { flexDirection: 'row', alignItems: 'center', gap: 12, marginHorizontal: 16, marginBottom: 12, padding: 14, borderRadius: 22, backgroundColor: colors.brand, overflow: 'hidden',
    shadowColor: colors.brand, shadowOpacity: 0.45, shadowRadius: 14, shadowOffset: { width: 0, height: 8 }, elevation: 6 },
  liveGlow: { position: 'absolute', right: -40, top: -60, width: 170, height: 170, borderRadius: 85, backgroundColor: '#9333EA', opacity: 0.6 },
  liveAv: { width: 52, height: 52, borderRadius: 26, borderWidth: 3, borderColor: '#fff', alignItems: 'center', justifyContent: 'center' },
  liveStore: { color: '#fff', fontWeight: '900', fontSize: 17 },
  liveSub: { color: '#E9DDFF', fontSize: 13.5, marginTop: 2 },
  liveMin: { alignItems: 'center', backgroundColor: 'rgba(255,255,255,.18)', borderRadius: 14, paddingHorizontal: 10, paddingVertical: 6 },
  liveMinN: { color: '#fff', fontWeight: '900', fontSize: 21 },
  liveMinT: { color: '#E9DDFF', fontSize: 11, fontWeight: '700' },
  status: { borderRadius: radius.pill, paddingHorizontal: 9, paddingVertical: 3 },
  statusText: { fontSize: 12, fontWeight: '900' },
  btns: { flexDirection: 'row', gap: 10, marginHorizontal: 16 },
  repeatMain: { flex: 1, backgroundColor: colors.brand, marginHorizontal: 0 },
  detail: { flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 2, paddingHorizontal: 12, minHeight: 46 },
  detailText: { color: colors.brand, fontWeight: '800', fontSize: 15 },
  gone: { color: colors.muted, fontSize: 13 },
  month: { fontSize: 20, fontWeight: '800', color: colors.ink, paddingHorizontal: 16, marginTop: 14, marginBottom: 4 },
  card: { paddingVertical: 14, gap: 12, marginHorizontal: 16, marginBottom: 12, borderRadius: 22, backgroundColor: '#fff', borderWidth: 1, borderColor: colors.line,
    shadowColor: '#1E143C', shadowOpacity: 0.05, shadowRadius: 10, shadowOffset: { width: 0, height: 2 }, elevation: 1 },
  top: { flexDirection: 'row', gap: 12, paddingHorizontal: 14 },
  logo: { width: 52, height: 52, borderRadius: 14, backgroundColor: colors.brandSoft, alignItems: 'center', justifyContent: 'center', overflow: 'hidden' },
  logoText: { color: colors.brand, fontWeight: '800', fontSize: 17 },
  rowBetween: { flexDirection: 'row', justifyContent: 'space-between', gap: 10, alignItems: 'flex-start' },
  when: { fontSize: 14.5, color: colors.ink },
  store: { fontSize: 17, fontWeight: '800', color: colors.ink, flex: 1 },
  total: { fontSize: 18, fontWeight: '800', color: colors.ink },
  items: { fontSize: 14, color: colors.muted },
  review: { color: colors.warn, fontWeight: '800', marginTop: 2 },
  thumb: { width: 64, height: 64, borderRadius: 14, backgroundColor: '#F2F1F5', overflow: 'hidden' },
  repeat: { flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 8, marginHorizontal: 14, height: 46, borderRadius: 14, backgroundColor: '#F2F1F5' },
  repeatText: { fontSize: 16.5, fontWeight: '700', color: colors.ink },
});
