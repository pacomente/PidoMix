import Ionicons from '@expo/vector-icons/Ionicons';
import { Stack, router } from 'expo-router';
import { useState } from 'react';
import { Pressable, RefreshControl, ScrollView, Share, StyleSheet, Text, View, useWindowDimensions } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { LoginCard } from '@/components/login-card';
import { api } from '@/lib/api';
import { money } from '@/lib/format';
import { colors, radius } from '@/lib/theme';
import type { MyPoints, MyStampCard, TierKey } from '@/lib/types';
import { useFetch } from '@/lib/useFetch';
import { useApp } from '@/state/app-state';

type Filter = 'todos' | 'ganados' | 'usados';
type Points = Extract<MyPoints, { enabled: true }>;
type IconName = keyof typeof Ionicons.glyphMap;

// qué fue cada movimiento de puntos (el servidor manda el tipo)
const KIND: Record<string, { icon: IconName; label: string }> = {
  earn: { icon: 'bag-check-outline', label: 'Pedido entregado' }, redeem: { icon: 'pricetag-outline', label: 'Usaste puntos' },
  gift: { icon: 'gift-outline', label: 'Regalo de Trappi' }, referral: { icon: 'people-outline', label: 'Invitaste a un amigo' },
  restore: { icon: 'arrow-undo-outline', label: 'Te devolvimos puntos' }, reverse: { icon: 'arrow-redo-outline', label: 'Se descontaron puntos' },
  adjust: { icon: 'create-outline', label: 'Ajuste' },
};

// el color de cada nivel: es el borde y la barra de la tarjeta de socio
const TIER: Record<TierKey, { edge: string; soft: string }> = {
  bronce: { edge: '#D98C4E', soft: 'rgba(217,140,78,.18)' },
  plata: { edge: '#C9D2E0', soft: 'rgba(201,210,224,.16)' },
  oro: { edge: '#F7C22F', soft: 'rgba(247,194,47,.18)' },
};
const LIME = '#C8F560';
const NIGHT = '#160B2E';

const dayMonth = new Intl.DateTimeFormat('es-AR', { day: 'numeric', month: 'short' });
const dateOf = (iso: string) => dayMonth.format(new Date(iso));
const n = (v: number) => v.toLocaleString('es-AR');
const pct = (v: number) => `${v}\u00a0%`;  // "20 %" sin que se corte en dos renglones

/** Billetera: tu tarjeta de socio (puntos, cuánto valen y tu nivel), premios listos, sellos, movimientos e invitar. */
export default function WalletScreen() {
  const insets = useSafeAreaInsets();
  const { account } = useApp();
  const points = useFetch(() => (account ? api.myPoints() : Promise.resolve(null)), [account?.id]);
  const stamps = useFetch(() => (account ? api.myStamps().catch(() => null) : Promise.resolve(null)), [account?.id]);
  const invite = useFetch(() => (account ? api.myInvite().catch(() => null) : Promise.resolve(null)), [account?.id]);
  const p = points.data?.enabled ? points.data : null;
  const cards = stamps.data?.cards ?? [];
  const refresh = () => { points.refresh(); stamps.refresh(); invite.refresh(); };
  const share = invite.data?.enabled ? invite.data : null;

  return (
    <View style={{ flex: 1, backgroundColor: colors.bg }}>
      <Stack.Screen options={{ headerShown: false }} />
      <View style={[st.top, { paddingTop: insets.top + 8 }]}>
        <Pressable onPress={() => router.back()} style={st.back} accessibilityRole="button" accessibilityLabel="Volver"><Ionicons name="arrow-back" size={22} color={colors.ink} /></Pressable>
        <Text style={st.h1} accessibilityRole="header">Billetera</Text>
      </View>
      {!account ? (
        <ScrollView contentContainerStyle={{ padding: 16 }}>
          <LoginCard title="Entrá para ver tu billetera" text="Tus puntos, tu nivel, tus sellos y tus cupones quedan en tu cuenta. Te mandamos un código por email: sin contraseñas." onDone={refresh} />
        </ScrollView>
      ) : (
        <ScrollView contentContainerStyle={{ padding: 16, gap: 14, paddingBottom: insets.bottom + 28 }}
          refreshControl={<RefreshControl refreshing={points.refreshing} onRefresh={refresh} tintColor={colors.brand} />}>
          {points.data && !p ? (
            <View style={st.card}><Text style={st.h3}>Los Puntos Trappi todavía no están activos</Text><Text style={st.muted}>Cuando se prendan, vas a ver acá tus puntos y cuánto valen.</Text></View>
          ) : null}

          {p ? <MemberCard p={p} name={account.first_name || account.name || ''} /> : null}

          {p && p.expiring > 0 ? (
            <View style={st.expiring} accessibilityRole="alert">
              <Ionicons name="time-outline" size={20} color={colors.warn} />
              <Text style={st.expiringText}><Text style={{ fontWeight: '800' }}>{n(p.expiring)} puntos vencen {p.expiring_at ? `el ${dateOf(p.expiring_at)}` : 'pronto'}.</Text> Usalos en tu próximo pedido.</Text>
            </View>
          ) : null}

          <View style={st.actions}>
            <Action icon="qr-code-outline" label="Pagar en un local" onPress={() => router.push('/scan')} />
            <Action icon="bag-handle-outline" label="Pedir y usarlos" onPress={() => router.push('/')} />
            {share ? <Action icon="gift-outline" label={`Invitar y sumar ${n(share.inviter_points)}`} onPress={() => Share.share({ message: share.share_text }).catch(() => {})} /> : null}
          </View>

          <Rewards cards={cards} />
          {cards.length ? <StampCards cards={cards} /> : null}
          {p ? <History p={p} /> : null}
          {p ? <Rules p={p} /> : null}
        </ScrollView>
      )}
    </View>
  );
}

/** La tarjeta de socio: lo importante de un vistazo (puntos, cuánto valen, nivel y cuánto falta para el siguiente). */
function MemberCard({ p, name }: { p: Points; name: string }) {
  const t = p.tier;
  const look = t ? TIER[t.key] : { edge: '#8B5CF6', soft: 'rgba(139,92,246,.2)' };
  const target = t ? (t.key === 'bronce' ? t.silver : t.gold) : 1;
  const fillPct = t ? Math.max(0.05, Math.min(1, t.orders / Math.max(1, target))) : 0;
  return (
    <View style={[st.member, { borderColor: look.edge }]} accessible accessibilityLabel={`${n(p.points)} Puntos Trappi, valen ${money(p.value)}.${t ? ` Nivel ${t.label}.` : ''}`}>
      <View style={[st.memberGlow, { backgroundColor: look.soft }]} />
      <View style={st.memberTop}>
        <Text style={st.memberName} numberOfLines={1}>{name ? `Tarjeta de ${name}` : 'Tu tarjeta Trappi'}</Text>
        {t ? <View style={[st.tierPill, { backgroundColor: look.soft, borderColor: look.edge }]}><Text style={[st.tierPillText, { color: look.edge }]}>{t.emoji} {t.label}</Text></View> : null}
      </View>
      <Text style={st.memberPoints}>{n(p.points)}<Text style={st.memberPts}> puntos</Text></Text>
      <Text style={st.memberValue}>Valen <Text style={{ color: LIME }}>{money(p.value)}</Text> en tu próximo pedido</Text>
      {t ? (
        <View style={st.memberTier}>
          <View style={st.track}><View style={[st.fill, { width: `${fillPct * 100}%`, backgroundColor: look.edge }]} /></View>
          <Text style={st.memberNext}>
            {t.next ? `${t.next.missing === 1 ? 'Un pedido más' : `${t.next.missing} pedidos más`} y pasás a ${t.next.label} ${t.next.emoji}: sumás +${pct(t.next.bonus)} de puntos.`
              : 'Estás en el nivel más alto. Mantenelo pidiendo durante el año.'}
          </Text>
          <Text style={st.memberNow}>Hoy sumás +{pct(t.bonus)} de puntos por pedido. Llevás {t.orders} pedidos este año.</Text>
        </View>
      ) : null}
    </View>
  );
}

function Action({ icon, label, onPress }: { icon: IconName; label: string; onPress: () => void }) {
  return (
    <Pressable onPress={onPress} style={({ pressed }) => [st.action, pressed && { opacity: 0.8 }]} accessibilityRole="button" accessibilityLabel={label}>
      <View style={st.actionIcon}><Ionicons name={icon} size={22} color={colors.brand} /></View>
      <Text style={st.actionText}>{label}</Text>
    </Pressable>
  );
}

/** Premios listos para usar (sellos completos): lo más útil va arriba, con el código a mano. */
function Rewards({ cards }: { cards: MyStampCard[] }) {
  const ready = cards.flatMap(c => c.rewards.map(r => ({ ...r, store: c.store.name, reward: c.reward })));
  if (!ready.length) return null;
  return (
    <View style={{ gap: 10 }}>
      {ready.map(r => (
        <View key={r.code} style={st.ticket} accessible accessibilityLabel={`Premio listo en ${r.store}. Código ${r.code}.`}>
          <View style={st.ticketLeft}>
            <Text style={st.ticketKicker}>Premio listo en {r.store}</Text>
            <Text style={st.ticketTitle}>{r.reward || 'Tu premio por completar los sellos'}</Text>
            {r.expires_at ? <Text style={st.ticketSub}>Vence el {dateOf(r.expires_at)}</Text> : null}
          </View>
          <View style={st.ticketCut} />
          <View style={st.ticketRight}>
            <Text style={st.ticketCodeLabel}>Código</Text>
            <Text style={st.ticketCode} selectable numberOfLines={1} adjustsFontSizeToFit>{r.code}</Text>
          </View>
        </View>
      ))}
    </View>
  );
}

/** Tarjetas de sellos: cada pedido en el local suma uno; al completarla llega el premio. */
function StampCards({ cards }: { cards: MyStampCard[] }) {
  const { width } = useWindowDimensions();
  const room = Math.min(width, 520) - 64;  // ancho de la tarjeta sin márgenes
  return (
    <View style={st.card}>
      <Text style={st.h3}>Tus sellos</Text>
      {cards.map((c, i) => {
        const full = c.stamps >= c.goal;
        const size = Math.max(18, Math.min(30, Math.floor((room - 6 * (c.goal - 1)) / c.goal)));  // todos en un renglón (hasta 12)
        return (
          <View key={c.store.slug} style={[{ gap: 8 }, i > 0 && st.divider]}>
            <View style={st.rowBetween}>
              <Text style={st.rowTitle}>{c.store.name}</Text>
              <Text style={[st.count, full && { color: colors.good }]}>{full ? 'Completa' : `${c.stamps} de ${c.goal}`}</Text>
            </View>
            <View style={st.stamps} accessibilityLabel={`${c.stamps} de ${c.goal} sellos`}>
              {Array.from({ length: c.goal }, (_, k) => (
                <View key={k} style={[st.stamp, { width: size, height: size, borderRadius: size / 2 }, k < c.stamps && st.stampOn]}>
                  {k < c.stamps ? <Ionicons name="checkmark" size={size * 0.55} color="#fff" /> : null}
                </View>
              ))}
            </View>
            {c.reward ? <Text style={st.muted}>{full ? 'Ya tenés tu premio: ' : 'Al completarla: '}{c.reward}</Text> : null}
          </View>
        );
      })}
    </View>
  );
}

function History({ p }: { p: Points }) {
  const [filter, setFilter] = useState<Filter>('todos');
  const list = p.history.filter(h => filter === 'todos' || (filter === 'ganados' ? h.points > 0 : h.points < 0));
  return (
    <View style={st.card}>
      <Text style={st.h3}>Movimientos</Text>
      <View style={st.segment} accessibilityRole="radiogroup">
        {(['todos', 'ganados', 'usados'] as Filter[]).map(f => (
          <Pressable key={f} onPress={() => setFilter(f)} style={[st.segBtn, filter === f && st.segOn]} accessibilityRole="radio" accessibilityState={{ selected: filter === f }}>
            <Text style={[st.segText, filter === f && { color: colors.ink }]}>{f[0].toUpperCase() + f.slice(1)}</Text>
          </Pressable>
        ))}
      </View>
      {!list.length ? <Text style={st.muted}>{filter === 'todos' ? 'Todavía no tenés movimientos. Con tu primer pedido entregado empezás a sumar.' : 'No hay movimientos de este tipo.'}</Text> : null}
      {list.map((h, i) => {
        const k = KIND[h.kind] ?? { icon: (h.points > 0 ? 'add-circle-outline' : 'remove-circle-outline') as IconName, label: 'Movimiento' };
        const up = h.points > 0;
        return (
          <View key={`${h.created_at}-${i}`} style={[st.mv, i > 0 && st.divider]}>
            <View style={[st.mvIco, { backgroundColor: up ? colors.goodSoft : colors.badSoft }]}><Ionicons name={k.icon} size={19} color={up ? colors.good : colors.bad} /></View>
            <View style={{ flex: 1 }}>
              <Text style={st.rowTitle} numberOfLines={1}>{h.note || k.label}</Text>
              <Text style={st.muted}>{h.order_id ? `Pedido #${h.order_id}, ${dateOf(h.created_at)}` : dateOf(h.created_at)}</Text>
            </View>
            <Text style={[st.mvPts, { color: up ? colors.good : colors.bad }]}>{up ? '+' : '−'}{n(Math.abs(h.points))}</Text>
          </View>
        );
      })}
    </View>
  );
}

/** Las reglas, a mano pero sin ocupar lugar: se abren si las quiere ver. */
function Rules({ p }: { p: Points }) {
  const [open, setOpen] = useState(false);
  const r = p.rules;
  const rows: [IconName, string][] = [
    ['add-circle-outline', `Sumás 1 punto cada ${money(r.pesos_per_point)} de tus pedidos.`],
    ['cash-outline', `Cada punto vale ${money(r.point_value)} de descuento.`],
    ['cart-outline', `Los usás desde ${n(r.min)} puntos, hasta el ${pct(r.max_percent)} del pedido.`],
    ['calendar-outline', `Vencen a los ${r.months} meses de ganarlos.`],
  ];
  return (
    <View style={st.card}>
      <Pressable onPress={() => setOpen(o => !o)} style={st.rowBetween} accessibilityRole="button" accessibilityState={{ expanded: open }}>
        <Text style={st.h3}>Cómo funcionan los puntos</Text>
        <Ionicons name={open ? 'chevron-up' : 'chevron-down'} size={20} color={colors.muted} />
      </Pressable>
      {open ? rows.map(([icon, text]) => (
        <View key={icon} style={st.rule}><Ionicons name={icon} size={18} color={colors.brand} /><Text style={st.ruleText}>{text}</Text></View>
      )) : null}
    </View>
  );
}

const st = StyleSheet.create({
  top: { flexDirection: 'row', alignItems: 'center', gap: 10, paddingHorizontal: 16, paddingBottom: 8 },
  back: { width: 44, height: 44, borderRadius: 22, backgroundColor: '#fff', alignItems: 'center', justifyContent: 'center' },
  h1: { flex: 1, fontSize: 26, fontWeight: '900', color: colors.ink, letterSpacing: -0.5 },
  h3: { fontSize: 17, fontWeight: '800', color: colors.ink },
  muted: { color: colors.muted, fontSize: 13.5, lineHeight: 19 },
  card: { backgroundColor: '#fff', borderRadius: radius.lg, padding: 16, gap: 12 },
  rowBetween: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', gap: 10 },
  rowTitle: { fontWeight: '800', color: colors.ink, fontSize: 15 },
  divider: { borderTopWidth: 1, borderTopColor: colors.line, paddingTop: 12 },

  member: { backgroundColor: NIGHT, borderRadius: 28, borderWidth: 1.5, padding: 20, paddingTop: 18, overflow: 'hidden' },
  memberGlow: { position: 'absolute', right: -60, top: -80, width: 180, height: 180, borderRadius: 90, opacity: 0.7 },
  memberTop: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 10 },
  memberName: { flex: 1, color: 'rgba(255,255,255,.72)', fontWeight: '700', fontSize: 13.5 },
  tierPill: { borderRadius: radius.pill, borderWidth: 1, paddingHorizontal: 10, paddingVertical: 4 },
  tierPillText: { fontWeight: '800', fontSize: 13 },
  memberPoints: { color: '#fff', fontWeight: '900', fontSize: 52, letterSpacing: -2, marginTop: 14, lineHeight: 58 },
  memberPts: { fontSize: 18, letterSpacing: 0, color: 'rgba(255,255,255,.7)', fontWeight: '700' },
  memberValue: { color: '#fff', fontWeight: '700', fontSize: 16, marginTop: 2 },
  memberTier: { marginTop: 18, gap: 8 },
  track: { height: 8, borderRadius: 8, backgroundColor: 'rgba(255,255,255,.12)', overflow: 'hidden' },
  fill: { height: '100%', borderRadius: 8 },
  memberNext: { color: '#fff', fontWeight: '700', fontSize: 14, lineHeight: 20 },
  memberNow: { color: 'rgba(255,255,255,.6)', fontSize: 12.5 },

  expiring: { flexDirection: 'row', gap: 10, alignItems: 'center', backgroundColor: colors.warnSoft, borderRadius: radius.md, padding: 12 },
  expiringText: { flex: 1, color: colors.ink, fontSize: 14, lineHeight: 19 },

  actions: { flexDirection: 'row', gap: 10 },
  action: { flex: 1, minHeight: 92, backgroundColor: '#fff', borderRadius: radius.md, padding: 12, gap: 8, justifyContent: 'space-between' },
  actionIcon: { width: 40, height: 40, borderRadius: 12, backgroundColor: colors.brandSoft, alignItems: 'center', justifyContent: 'center' },
  actionText: { fontSize: 13.5, fontWeight: '800', color: colors.ink, lineHeight: 17 },

  ticket: { flexDirection: 'row', backgroundColor: LIME, borderRadius: radius.lg, overflow: 'hidden' },
  ticketLeft: { flex: 1, padding: 16, gap: 3 },
  ticketKicker: { color: '#3B4A12', fontWeight: '700', fontSize: 13 },
  ticketTitle: { color: NIGHT, fontWeight: '900', fontSize: 17, lineHeight: 22 },
  ticketSub: { color: '#3B4A12', fontSize: 12.5, marginTop: 2 },
  ticketCut: { width: 0, borderLeftWidth: 2, borderStyle: 'dashed', borderColor: 'rgba(22,11,46,.25)', marginVertical: 12 },
  ticketRight: { width: 132, alignItems: 'center', justifyContent: 'center', padding: 12 },
  ticketCodeLabel: { color: '#3B4A12', fontSize: 12, fontWeight: '700' },
  ticketCode: { color: NIGHT, fontWeight: '900', fontSize: 16, marginTop: 2 },

  count: { color: colors.muted, fontWeight: '700', fontSize: 13.5 },
  stamps: { flexDirection: 'row', flexWrap: 'wrap', gap: 6 },
  stamp: { borderWidth: 2, borderStyle: 'dashed', borderColor: '#C9B3F5', backgroundColor: colors.brandSoft, alignItems: 'center', justifyContent: 'center' },
  stampOn: { backgroundColor: colors.brand, borderColor: colors.brand, borderStyle: 'solid' },

  segment: { flexDirection: 'row', backgroundColor: colors.bg, borderRadius: 12, padding: 3 },
  segBtn: { flex: 1, minHeight: 36, borderRadius: 10, alignItems: 'center', justifyContent: 'center' },
  segOn: { backgroundColor: '#fff', shadowColor: '#000', shadowOpacity: 0.06, shadowRadius: 4, elevation: 1 },
  segText: { fontWeight: '800', color: colors.muted, fontSize: 13.5 },
  mv: { flexDirection: 'row', alignItems: 'center', gap: 12 },
  mvIco: { width: 40, height: 40, borderRadius: 12, alignItems: 'center', justifyContent: 'center' },
  mvPts: { fontWeight: '900', fontSize: 16 },

  rule: { flexDirection: 'row', gap: 10, alignItems: 'flex-start' },
  ruleText: { flex: 1, color: colors.ink, fontSize: 14, lineHeight: 20 },
});
