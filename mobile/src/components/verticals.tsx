import { router } from 'expo-router';
import { Pressable, StyleSheet, Text, View } from 'react-native';

import { Ill } from '@/components/kit';
import { colors } from '@/lib/theme';
import type { Store } from '@/lib/types';

export const MARKET = { night: '#160B2E', lime: '#C8F560' };

/** Las dos entradas de arriba del inicio: Trappi Market (el local de Trappi, noche y lima) y Tiendas. */
export function VerticalTiles({ market, tiendas }: { market?: Store | null; tiendas?: { count: number } | null }) {
  if (!market && !tiendas) return null;
  // "Abierto hasta las 02:00" → "Abierto hasta las 2" (entra en la etiqueta)
  const short = (t?: string | null) => t?.replace(/las 0?(\d{1,2}):00$/, 'las $1') ?? null;
  const marketTag = market ? (market.is_open ? short(market.closes_text) || `Llega en ${market.eta_min}–${market.eta_max} min` : market.open_text || 'Cerrado ahora') : '';
  return (
    <View style={st.row}>
      {market ? (
        <Pressable onPress={() => router.push({ pathname: '/store/[slug]', params: { slug: market.slug } })} style={({ pressed }) => [st.tile, st.market, pressed && st.pressed]}
          accessibilityRole="button" accessibilityLabel={`Trappi Market. ${marketTag}`}>
          <Text style={[st.title, { color: '#fff' }]}>Trappi Market</Text>
          <Text style={[st.sub, { color: 'rgba(255,255,255,.78)' }]}>Bebidas, snacks y almacén</Text>
          <Ill e="🛒" size={54} style={st.ill} />
          <Text style={[st.tag, { backgroundColor: market.is_open ? MARKET.lime : 'rgba(255,255,255,.16)', color: market.is_open ? MARKET.night : '#fff' }]} numberOfLines={1}>{marketTag}</Text>
        </Pressable>
      ) : null}
      {tiendas ? (
        <Pressable onPress={() => router.push('/tiendas')} style={({ pressed }) => [st.tile, st.tiendas, pressed && st.pressed]}
          accessibilityRole="button" accessibilityLabel={`Tiendas. ${tiendas.count} comercios`}>
          <Text style={st.title}>Tiendas</Text>
          <Text style={st.sub}>Ferretería, librería y más</Text>
          <Ill e="🛍" size={54} style={st.ill} />
          <Text style={[st.tag, { backgroundColor: colors.brandSoft, color: colors.brand }]}>{tiendas.count === 1 ? '1 comercio' : `${tiendas.count} comercios`}</Text>
        </Pressable>
      ) : null}
    </View>
  );
}

const st = StyleSheet.create({
  row: { flexDirection: 'row', gap: 10, paddingHorizontal: 16, marginTop: 16 },
  tile: { flex: 1, minHeight: 150, borderRadius: 22, padding: 14, overflow: 'hidden' },
  pressed: { opacity: 0.9, transform: [{ scale: 0.98 }] },
  market: { backgroundColor: MARKET.night },
  tiendas: { backgroundColor: '#fff' },
  title: { fontSize: 18, fontWeight: '900', color: colors.ink, letterSpacing: -0.4 },
  sub: { fontSize: 12.5, fontWeight: '600', color: colors.muted, marginTop: 2, marginRight: 4 },
  ill: { position: 'absolute', right: 10, top: 66 },
  tag: { position: 'absolute', left: 14, right: 14, bottom: 14, alignSelf: 'flex-start', textAlign: 'center', fontSize: 11.5, fontWeight: '800', borderRadius: 99, paddingHorizontal: 9, paddingVertical: 4, overflow: 'hidden' },
});
