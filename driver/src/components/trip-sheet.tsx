import Ionicons from '@expo/vector-icons/Ionicons';
import { router } from 'expo-router';
import { useState } from 'react';
import { Linking, Pressable, ScrollView, Text, TextInput, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { Button, SlideButton } from '@/components/ui';
import { seenId, useSeenVersion } from '@/lib/chat-seen';
import { km, money } from '@/lib/format';
import { openNav } from '@/lib/nav';
import { radius, themed, type Palette } from '@/lib/theme';
import type { Stop, Trip } from '@/lib/types';
import { useColors, usePrefs } from '@/state/prefs';

type St = ReturnType<typeof useSt>;

function Action({ icon, label, onPress, st, c, primary, done, disabled, badge }: {
  icon: React.ComponentProps<typeof Ionicons>['name']; label: string; onPress: () => void; st: St; c: Palette; primary?: boolean; done?: boolean; disabled?: boolean;
  /** punto rojo: hay un mensaje nuevo */
  badge?: boolean;
}) {
  const fg = primary ? '#fff' : done ? c.moneyText : c.ink;
  return (
    <Pressable onPress={onPress} disabled={disabled} style={({ pressed }) => [st.action, primary && st.actionPrimary, done && st.actionDone, pressed && { opacity: 0.7 }]}
      accessibilityRole="button" accessibilityLabel={label} accessibilityState={{ disabled: !!disabled }}>
      <Ionicons name={icon} size={22} color={fg} />
      <Text style={[st.actionText, { color: fg }]} numberOfLines={1}>{label}</Text>
      {badge && <View style={st.badge} accessibilityLabel="Mensaje nuevo" />}
    </Pressable>
  );
}

/** Los dos pasos del viaje: retirar en el local y entregar al cliente. */
function Steps({ pickup, st }: { pickup: boolean; st: St }) {
  return (
    <View style={st.steps}>
      <View style={{ flex: 1 }}>
        <View style={[st.stepBar, st.stepOn]} />
        <Text style={[st.stepTxt, pickup && st.stepTxtOn]}>{pickup ? '1 · Retiro en el local' : '✓ Retirado'}</Text>
      </View>
      <View style={{ flex: 1 }}>
        <View style={[st.stepBar, !pickup && st.stepOn]} />
        <Text style={[st.stepTxt, !pickup && st.stepTxtOn]}>2 · Entrega al cliente</Text>
      </View>
    </View>
  );
}

/** Varios pedidos a la vez: las paradas del viaje en orden (la primera es la que estás haciendo). */
function Stops({ stops, current, st, c }: { stops: Stop[]; current: number; st: St; c: Palette }) {
  const [open, setOpen] = useState(false);
  const i = Math.max(0, stops.findIndex(s => s.order_id === current));
  return (
    <View style={st.stops}>
      <Pressable onPress={() => setOpen(o => !o)} style={st.stopsHead} accessibilityRole="button" accessibilityLabel={open ? 'Ocultar las paradas' : 'Ver las paradas del viaje'}>
        <Text style={st.stopsTitle}>📦 Pedido {i + 1} de {stops.length} · {stops.filter(s => s.stage === 'pickup').length ? 'retirás todos en el local' : 'entregás en este orden'}</Text>
        <Ionicons name={open ? 'chevron-up' : 'chevron-down'} size={16} color={c.muted} />
      </Pressable>
      {open && stops.map((s, n) => (
        <View key={s.order_id} style={[st.stopRow, s.order_id === current && st.stopNow]}>
          <Text style={st.stopNum}>{n + 1}</Text>
          <View style={{ flex: 1 }}>
            <Text style={st.stopName} numberOfLines={1}>{s.stage === 'pickup' ? 'Retirar' : 'Entregar'} #{s.order_id} · {s.customer}</Text>
            <Text style={st.collectHint} numberOfLines={1}>{s.address || 'Sin dirección'}{s.collect ? ` · cobrás ${money(s.collect)}` : ' · ya pagado'}</Text>
          </View>
          <Text style={st.stopEarn}>{money(s.earnings)}</Text>
        </View>
      ))}
    </View>
  );
}

/** Qué hacer con la plata: lo más importante al llegar a la puerta. */
function PaymentBox({ trip, st, c }: { trip: Trip; st: St; c: Palette }) {
  const p = trip.payment;
  if (p.paid) {
    return (
      <View style={[st.collect, st.paid]}>
        <Text style={[st.collectLabel, st.paidLabel]}>✓ YA PAGADO · {p.label.toUpperCase()}</Text>
        <Text style={st.collectValue}>No cobres nada</Text>
      </View>
    );
  }
  return (
    <View style={[st.collect, st.pending]}>
      <View style={st.cashRow}>
        <Text style={[st.collectLabel, st.pendingLabel, { flex: 1 }]}>{p.transfer_pending ? '⚠ TRANSFERENCIA SIN CONFIRMAR' : '💵 Cobrás en efectivo'}</Text>
        <Text style={[st.collectValue, { color: c.cashText }]}>{money(trip.collect)}</Text>
      </View>
      {trip.discounts ? <Text style={st.collectHint}>🎁 El cliente usó {money(trip.discounts)} en puntos Trappi: ya está descontado, cobrale solo {money(trip.collect)}.</Text> : null}
      {p.transfer_pending
        ? <Text style={st.collectHint}>El cliente eligió transferencia pero el local todavía no la confirmó. Cobrale o pedile al local que la confirme (se actualiza solo).</Text>
        : p.cash_with ? <Text style={st.collectHint}>Paga con {money(p.cash_with)}{p.change ? ` · llevá ${money(p.change)} de vuelto` : ''}</Text> : null}
    </View>
  );
}

/** Al retirar: la plata que le pagás al local (si es en efectivo) y lo que vas a cobrar después. */
function PickupBox({ trip, st }: { trip: Trip; st: St }) {
  const payStore = trip.pay_store || 0;
  if (payStore > 0) {
    return (
      <View style={[st.collect, st.pending]}>
        <Text style={[st.collectLabel, st.pendingLabel]}>💵 PAGALE AL LOCAL EN EFECTIVO</Text>
        <Text style={st.collectValue}>{money(payStore)}</Text>
        <Text style={st.collectHint}>Cuando le pagues, el local te dicta el código de retiro. Después, al entregar, le cobrás al cliente {money(trip.collect)}{trip.discounts ? ` (ya con ${money(trip.discounts)} de puntos Trappi descontados)` : ' (productos + envío)'}.</Text>
      </View>
    );
  }
  return (
    <View style={[st.collect, trip.payment.paid ? st.paid : st.neutral]}>
      <Text style={st.collectHint}>{trip.payment.paid ? '✓ Ya está pagado: al cliente no le cobrás nada.' : `Al entregar vas a cobrar ${money(trip.collect)}${trip.payment.transfer_pending ? ' (salvo que el local confirme la transferencia)' : ' en efectivo'}.`}</Text>
    </View>
  );
}

/** Teclado para un código de 4 números: el de retiro (lo dicta el local) o el PIN de entrega (lo ve el cliente). */
function CodeEntry({ title, hint, label, button, variant, busy, onSend, onCancel, st, c }: {
  title: string; hint: string; label: string; button: string; variant: 'go' | 'money'; busy: boolean;
  onSend: (code: string) => Promise<string | null>; onCancel: () => void; st: St; c: Palette;
}) {
  const [code, setCode] = useState('');
  const [error, setError] = useState<string | null>(null);
  const send = async () => {
    if (busy || code.length !== 4) return;
    setError(null);
    const err = await onSend(code);
    if (err) { setError(err); setCode(''); }
  };
  return (
    <View style={st.pinBox}>
      <Text style={st.pinTitle}>{title}</Text>
      <Text style={st.collectHint}>{hint}</Text>
      {/* 4 casilleros grandes; el teclado escribe en un campo invisible encima */}
      <View style={st.pinRow}>
        {[0, 1, 2, 3].map(i => (
          <View key={i} style={[st.pinCell, i < code.length && { borderColor: variant === 'money' ? c.money : c.go }, i === code.length && { borderColor: c.ink }, !!error && { borderColor: c.danger }]}>
            <Text style={st.pinDigit}>{code[i] ?? ''}</Text>
          </View>
        ))}
        <TextInput value={code} onChangeText={v => { setCode(v.replace(/\D/g, '').slice(0, 4)); setError(null); }} keyboardType="number-pad" maxLength={4} autoFocus caretHidden
          style={st.pinHidden} accessibilityLabel={label} onSubmitEditing={send} />
      </View>
      {!!error && <Text style={st.pinError}>{error}</Text>}
      <Button big variant={variant} title={button} disabled={code.length !== 4} loading={busy} onPress={send} />
      <Pressable onPress={onCancel} style={st.release}><Text style={[st.releaseText, { color: c.muted }]}>Volver</Text></Pressable>
    </View>
  );
}

/** No pudo entregar: elegir el motivo. El pedido sigue en sus manos hasta que el local lo cancela. */
function FailPicker({ trip, busy, onFail, onCancel, st, c }: { trip: Trip; busy: boolean; onFail: (reason: string) => void; onCancel: () => void; st: St; c: Palette }) {
  return (
    <View style={st.pinBox}>
      <Text style={st.pinTitle}>¿Qué pasó?</Text>
      <Text style={st.collectHint}>Antes, llamá o escribile al cliente. Le avisamos al local para que lo resuelva.</Text>
      {(trip.fail_reasons || []).map(r => (
        <Button key={r.code} title={r.label} variant="light" loading={busy} onPress={() => onFail(r.code)} />
      ))}
      <Pressable onPress={onCancel} style={st.release}><Text style={[st.releaseText, { color: c.muted }]}>Volver</Text></Pressable>
    </View>
  );
}

/** Ya reportó que no pudo entregar: volver al local con el pedido. */
function FailedBox({ trip, st }: { trip: Trip; st: St }) {
  return (
    <View style={[st.collect, st.failed]}>
      <Text style={[st.collectLabel, st.failedLabel]}>⚠ NO SE PUDO ENTREGAR · {trip.failed}</Text>
      <Text style={st.failedText}>Volvé al local con el pedido{trip.pay_store ? ` y pedile que te devuelva ${money(trip.pay_store)}` : ''}.</Text>
      <Text style={st.collectHint}>El local lo cancela cuando se lo devolvés. Si el cliente aparece, lo podés entregar igual.</Text>
    </View>
  );
}

/** Panel inferior del viaje en curso: primero retirar en el local, después entregar al cliente.
 * eta: cuánto falta según la ruta por calle (si la hay). */
export function TripSheet({ trip, stops = [], busy, eta, onPickup, onDeliver, onRelease, onFail, onArrived }: {
  trip: Trip; stops?: Stop[]; busy: boolean; eta?: { minutes: number; km: number } | null;
  onPickup: (code: string) => Promise<string | null>; onDeliver: (pin: string) => Promise<string | null>; onRelease: () => void; onFail: (reason: string) => void;
  /** «Llegué»: le avisa al cliente que está en la puerta (devuelve el error, o null) */
  onArrived?: () => Promise<string | null>;
}) {
  const insets = useSafeAreaInsets();  // Android de borde a borde: que los botones no queden bajo la barra del sistema
  const c = useColors(), st = useSt(c);
  const { navApp } = usePrefs();
  const [open, setOpen] = useState(false);
  const [mode, setMode] = useState<'main' | 'code' | 'pin' | 'fail' | 'release'>('main');
  const count = trip.items.reduce((n, i) => n + i.quantity, 0);
  const pickup = trip.stage === 'pickup';
  const place = pickup ? trip.store : trip.customer;
  // chat: en el retiro se abre el del local; en la entrega, el del cliente. Punto rojo si hay mensaje sin leer.
  useSeenVersion();
  const chatThread = pickup ? 'local' : 'cliente';
  const unread = (['cliente', 'local'] as const).some(t => (trip.chat_last?.[t] ?? 0) > seenId(trip.order_id, t));
  const openChat = () => {
    const t = (['cliente', 'local'] as const).find(x => (trip.chat_last?.[x] ?? 0) > seenId(trip.order_id, x)) ?? chatThread;
    router.push({ pathname: '/chat', params: { order: String(trip.order_id), thread: t } });
  };
  const phone = pickup ? trip.store.phone : trip.customer.phone;
  const main = mode === 'main';
  const [arriveErr, setArriveErr] = useState<string | null>(null);
  const [actionErr, setActionErr] = useState<string | null>(null);
  const slidePickup = async () => { setActionErr(null); setActionErr(await onPickup('')); };
  const slideDeliver = async () => { setActionErr(null); setActionErr(await onDeliver('')); };
  const arrivedNow = !!trip.safety?.arrived;
  const arrive = async () => { if (!onArrived) return; setArriveErr(await onArrived()); };

  return (
    <View style={[st.sheet, { paddingBottom: 18 + insets.bottom }]}>
      <View style={st.grab} />
      <Steps pickup={pickup} st={st} />
      {stops.length > 1 && main && <Stops stops={stops} current={trip.order_id} st={st} c={c} />}
      <View style={st.row}>
        <Text style={st.order}>Pedido #{trip.order_id}{eta ? ` · ${Math.max(1, Math.round(eta.minutes))} min · ${km(eta.km)}` : ''}</Text>
        <Text style={st.earn}>+{money(trip.earnings)}</Text>
      </View>
      <Text style={st.title} numberOfLines={1}>{pickup ? trip.store.name : trip.customer.name}</Text>
      <Text style={st.address} numberOfLines={2}>{place.address || 'Sin dirección'}{!pickup && trip.customer.reference ? ` · ${trip.customer.reference}` : ''}</Text>
      {pickup && !trip.errand && <Text style={[st.ready, trip.ready && { color: c.moneyText }]}>{trip.ready ? '✓ El pedido está listo para retirar' : '⏳ El local lo está preparando'}</Text>}
      {!!trip.errand && main && (
        <View style={st.errandBox}>
          <Text style={st.errandTitle}>📦 {trip.errand.kind_label.replace(/^\S+\s/, '')} · {trip.errand.size_label}</Text>
          {!!trip.errand.what && <Text style={st.errandText}>{trip.errand.what}</Text>}
          <Text style={st.errandText}>{pickup ? `Te lo entrega ${trip.errand.pickup.name || 'quien lo manda'}${trip.errand.pickup.note ? ` · ${trip.errand.pickup.note}` : ''}`
            : `Lo recibe ${trip.errand.recipient.name || 'el destinatario'}: te tiene que dar el código de 4 números${trip.errand.recipient.note ? ` · ${trip.errand.recipient.note}` : ''}`}</Text>
        </View>
      )}
      {!pickup && main && (trip.failed ? <FailedBox trip={trip} st={st} /> : <PaymentBox trip={trip} st={st} c={c} />)}
      {pickup && main && <PickupBox trip={trip} st={st} />}

      {main && (
        <View style={st.actions}>
          <Action primary icon="navigate" label="Navegar" onPress={() => openNav(place, navApp)} st={st} c={c} />
          {!!phone && <Action icon="call" label="Llamar" onPress={() => Linking.openURL(`tel:${phone}`)} st={st} c={c} />}
          {!!trip.chat && <Action icon="chatbubbles" label="Chat" onPress={openChat} badge={unread} st={st} c={c} />}
          {!pickup && !!onArrived && !trip.failed && (
            <Action icon={arrivedNow ? 'checkmark-circle' : 'home'} label={arrivedNow ? 'Avisado' : 'Llegué'} done={arrivedNow} disabled={arrivedNow || busy} onPress={arrive} st={st} c={c} />
          )}
        </View>
      )}
      {main && !pickup && arrivedNow && <Text style={st.arrivedTxt}>🚪 Le avisamos al cliente que estás en la puerta.</Text>}
      {main && !!arriveErr && !arrivedNow && <Text style={st.pinError}>{arriveErr}</Text>}

      {main && !!trip.chat && !!trip.chat_preview && (
        <Pressable onPress={() => router.push({ pathname: '/chat', params: { order: String(trip.order_id), thread: trip.chat_preview!.thread } })} style={st.preview}
          accessibilityRole="button" accessibilityLabel={`Mensaje de ${trip.chat_preview.from}: ${trip.chat_preview.text}. Abrir el chat`}>
          <Ionicons name="chatbubble-ellipses-outline" size={18} color={c.go} />
          <Text style={st.previewText} numberOfLines={1}><Text style={st.previewFrom}>{trip.chat_preview.from}: </Text>{trip.chat_preview.text}</Text>
          {unread && <View style={st.previewDot} />}
        </Pressable>
      )}
      {main && <Text style={st.privacy}>📍 El cliente ve en el mapa dónde estás hasta que le entregues.</Text>}
      {main && !trip.errand && (
        <Pressable onPress={() => setOpen(o => !o)} style={st.detailsToggle} accessibilityRole="button" accessibilityLabel={open ? 'Ocultar productos' : 'Ver productos'}>
          <Text style={st.detailsText}>{count} {count === 1 ? 'producto' : 'productos'}{trip.trip_km ? ` · ${km(trip.trip_km)} de viaje` : ''}{trip.notes ? ' · 💬 tiene nota' : ''}</Text>
          <Ionicons name={open ? 'chevron-down' : 'chevron-up'} size={18} color={c.muted} />
        </Pressable>
      )}
      {open && main && (
        <ScrollView style={{ maxHeight: 160 }}>
          {trip.items.map((it, i) => <Text key={i} style={st.item}>{it.quantity}× {it.name}{it.modifiers_text ? ` (+ ${it.modifiers_text})` : ''}</Text>)}
          {!!trip.notes && <Text style={st.notes}>💬 {trip.notes}</Text>}
        </ScrollView>
      )}

      {mode === 'code' ? (
        <CodeEntry st={st} c={c} variant="go" busy={busy} label="Código de retiro" title={`Pedile el código de retiro a ${trip.store.name}`}
          hint={trip.pay_store ? `Pagale ${money(trip.pay_store)} al local y pedile el código: lo tiene en la comanda.` : 'Lo tiene en la comanda. Sin el código no se puede marcar retirado.'}
          button={trip.pay_store ? `Pagué ${money(trip.pay_store)} y retiré` : 'Confirmar retiro'}
          onSend={async code => { const err = await onPickup(code); if (!err) setMode('main'); return err; }} onCancel={() => setMode('main')} />
      ) : mode === 'pin' ? (
        <CodeEntry st={st} c={c} variant="money" busy={busy} label="PIN de entrega" title={`Pedile el PIN a ${trip.customer.name.split(' ')[0]}`}
          hint="Lo ve en su pedido (en la app o la web). Sin el PIN no se puede marcar entregado."
          button={trip.collect ? `Cobré ${money(trip.collect)} y entregué` : 'Confirmar entrega'} onSend={onDeliver} onCancel={() => setMode('main')} />
      ) : mode === 'fail' ? (
        <FailPicker st={st} c={c} trip={trip} busy={busy} onFail={reason => { setMode('main'); onFail(reason); }} onCancel={() => setMode('main')} />
      ) : mode === 'release' ? (
        <View style={st.pinBox}>
          <Text style={st.pinTitle}>¿No podés llevarlo?</Text>
          <Text style={st.collectHint}>El pedido se le ofrece a otro repartidor.</Text>
          <Button title="Sí, liberar el pedido" variant="danger" loading={busy} onPress={() => { setMode('main'); onRelease(); }} />
          <Pressable onPress={() => setMode('main')} style={st.release}><Text style={[st.releaseText, { color: c.muted }]}>Volver</Text></Pressable>
        </View>
      ) : pickup ? (
        <>
          {trip.pickup_code_required
            ? <Button big variant="go" icon="keypad" title="Retirar · cargar el código" loading={busy} onPress={() => setMode('code')} />
            : <SlideButton title={trip.pay_store ? `Pagué ${money(trip.pay_store)} y retiré` : 'Retiré el pedido'} loading={busy} onConfirm={slidePickup} />}
          {!!actionErr && <Text style={st.pinError}>{actionErr}</Text>}
          <Pressable onPress={() => setMode('release')} style={st.release}><Text style={st.releaseText}>No puedo llevar este pedido</Text></Pressable>
        </>
      ) : (
        <>
          {trip.pin_required
            ? <Button big variant="money" icon="keypad" title="Entregar · pedir PIN" loading={busy} onPress={() => setMode('pin')} />
            : <SlideButton variant="money" title={trip.collect ? `Cobré ${money(trip.collect)} y entregué` : 'Entregué el pedido'} loading={busy} onConfirm={slideDeliver} />}
          {!!actionErr && <Text style={st.pinError}>{actionErr}</Text>}
          {!trip.failed && !!trip.fail_reasons?.length && (
            <Pressable onPress={() => setMode('fail')} style={st.release}><Text style={st.releaseText}>No pude entregar</Text></Pressable>
          )}
        </>
      )}
    </View>
  );
}

const useSt = themed(c => ({
  badge: { position: 'absolute', top: 6, right: 10, width: 11, height: 11, borderRadius: 6, backgroundColor: c.danger, borderWidth: 2, borderColor: c.card },
  sheet: { backgroundColor: c.card, borderTopLeftRadius: radius.lg, borderTopRightRadius: radius.lg, padding: 18, paddingTop: 10, gap: 6, shadowColor: '#000', shadowOpacity: c.shadow, shadowRadius: 16, elevation: 12 },
  grab: { alignSelf: 'center', width: 40, height: 5, borderRadius: 3, backgroundColor: c.line, marginBottom: 6 },
  steps: { flexDirection: 'row', gap: 6, marginBottom: 6 },
  stepBar: { height: 4, borderRadius: 2, backgroundColor: c.line },
  stepOn: { backgroundColor: c.go },
  stepTxt: { fontSize: 11.5, fontWeight: '700', color: c.muted, marginTop: 4 },
  stepTxtOn: { color: c.ink },
  row: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  order: { color: c.muted, fontWeight: '700', flex: 1 },
  earn: { fontWeight: '900', fontSize: 22, color: c.moneyText, fontVariant: ['tabular-nums'] },
  title: { fontSize: 24, fontWeight: '900', color: c.ink, letterSpacing: -0.4, marginTop: 2 },
  address: { fontSize: 15.5, color: c.ink, opacity: 0.85 },
  errandBox: { backgroundColor: c.infoBg, borderRadius: 14, padding: 12, marginTop: 8, gap: 3 },
  errandTitle: { fontWeight: '900', color: c.ink },
  errandText: { color: c.ink, fontSize: 13.5 },
  ready: { fontWeight: '700', color: c.cashText, marginTop: 2 },
  collect: { marginTop: 6, padding: 12, borderRadius: radius.sm, borderWidth: 1, gap: 2 },
  collectLabel: { fontWeight: '800' },
  cashRow: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  collectValue: { fontSize: 28, fontWeight: '900', color: c.ink },
  collectHint: { color: c.muted, fontSize: 13 },
  paid: { backgroundColor: c.paidBg, borderColor: c.paidLine },
  paidLabel: { color: c.moneyText },
  pending: { backgroundColor: c.cashBg, borderColor: c.cashLine },
  pendingLabel: { color: c.cashText },
  neutral: { backgroundColor: c.card2, borderColor: c.line },
  failed: { backgroundColor: c.failBg, borderColor: c.failLine },
  failedLabel: { color: c.dangerText },
  failedText: { fontSize: 18, fontWeight: '800', color: c.ink },
  pinBox: { marginTop: 6, gap: 8 },
  pinTitle: { fontSize: 20, fontWeight: '900', color: c.ink },
  pinRow: { flexDirection: 'row', justifyContent: 'center', gap: 12, marginVertical: 4 },
  pinCell: { width: 62, height: 72, borderRadius: radius.md, borderWidth: 2.5, borderColor: c.line, backgroundColor: c.card2, alignItems: 'center', justifyContent: 'center' },
  pinDigit: { fontSize: 34, fontWeight: '900', color: c.ink },
  pinHidden: { position: 'absolute', top: 0, left: 0, right: 0, bottom: 0, opacity: 0.02, color: 'transparent', fontSize: 1 },
  pinError: { color: c.dangerText, fontWeight: '700', textAlign: 'center' },
  actions: { flexDirection: 'row', gap: 8, marginVertical: 10 },
  action: { flex: 1, minHeight: 62, borderRadius: radius.md, backgroundColor: c.card2, alignItems: 'center', justifyContent: 'center', gap: 3, paddingHorizontal: 4 },
  actionPrimary: { backgroundColor: c.go },
  actionDone: { backgroundColor: c.paidBg },
  actionText: { fontSize: 12.5, fontWeight: '800', color: c.ink },
  arrivedTxt: { color: c.moneyText, fontWeight: '800', fontSize: 13.5, marginTop: -4, marginBottom: 4 },
  detailsToggle: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', paddingVertical: 8, borderTopWidth: 1, borderTopColor: c.line },
  detailsText: { color: c.muted, fontWeight: '600' },
  item: { fontSize: 15, color: c.ink, paddingVertical: 2 },
  notes: { marginTop: 6, padding: 10, borderRadius: 8, backgroundColor: c.cashBg, color: c.cashText, fontWeight: '700' },
  stops: { backgroundColor: c.card2, borderRadius: radius.sm, paddingHorizontal: 12, paddingVertical: 8, marginBottom: 4 },
  stopsHead: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 8 },
  stopsTitle: { color: c.ink, fontWeight: '800', fontSize: 13.5, flex: 1 },
  stopRow: { flexDirection: 'row', alignItems: 'center', gap: 10, paddingVertical: 7, borderTopWidth: 1, borderTopColor: c.line, marginTop: 6 },
  stopNow: { opacity: 1 },
  stopNum: { width: 22, height: 22, borderRadius: 11, backgroundColor: c.inverse, color: c.onInverse, textAlign: 'center', fontWeight: '900', lineHeight: 22, overflow: 'hidden' },
  stopName: { color: c.ink, fontWeight: '800' },
  stopEarn: { color: c.moneyText, fontWeight: '900' },
  privacy: { color: c.muted, fontSize: 12, marginBottom: 2 },
  preview: { flexDirection: 'row', alignItems: 'center', gap: 10, minHeight: 44, borderRadius: radius.sm, backgroundColor: c.card2, paddingHorizontal: 12, marginBottom: 8 },
  previewText: { flex: 1, color: c.ink, fontSize: 14.5 },
  previewFrom: { fontWeight: '800', color: c.go },
  previewDot: { width: 10, height: 10, borderRadius: 5, backgroundColor: c.danger },
  release: { alignItems: 'center', paddingVertical: 10 },
  releaseText: { color: c.dangerText, fontWeight: '700' },
}));
