import Ionicons from '@expo/vector-icons/Ionicons';
import { Image } from 'expo-image';
import { router } from 'expo-router';
import { useState, type ReactNode } from 'react';
import { Alert, KeyboardAvoidingView, Linking, Platform, Pressable, ScrollView, Share, StyleSheet, Switch, Text, TextInput, View, type TextInputProps } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { LoginCard } from '@/components/login-card';
import { BigStoreCard } from '@/components/store-card';
import { BirthdayCard } from '@/components/tier-card';
import { Button } from '@/components/ui';
import { api } from '@/lib/api';
import { openWebPage } from '@/lib/auth';
import { money } from '@/lib/format';
import { colors, radius } from '@/lib/theme';
import type { TierKey } from '@/lib/types';
import { useFetch } from '@/lib/useFetch';
import { APP_VERSION } from '@/lib/version';
import { useApp } from '@/state/app-state';

const TIER_EDGE: Record<TierKey, string> = { bronce: '#D98C4E', plata: '#C9D2E0', oro: '#F7C22F' };

export default function AccountScreen() {
  const { account, setAccount, signOut } = useApp();
  const [form, setForm] = useState({ first_name: '', last_name: '', phone: '', address: '', reference: '' });
  const [saving, setSaving] = useState(false);
  const points = useFetch(() => (account ? api.myPoints().catch(() => null) : Promise.resolve(null)), [account?.id]);
  const invite = useFetch(() => (account ? api.myInvite().catch(() => null) : Promise.resolve(null)), [account?.id]);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);
  const [open, setOpen] = useState<Section | null>(null);
  const insets = useSafeAreaInsets();
  const { favorites } = useApp();
  const cfg = useFetch(() => api.config(), []);
  const home = useFetch(() => (favorites.length ? api.home(null) : Promise.resolve(null)), [favorites.length]);
  const favs = (home.data?.stores ?? []).filter(x => favorites.includes(x.slug));
  const set = (k: keyof typeof form) => (v: string) => setForm(f => ({ ...f, [k]: v }));

  // el formulario arranca con los datos de la cuenta (y se vuelve a llenar si llegan datos nuevos del servidor)
  const [filledWith, setFilledWith] = useState<typeof account>(null);
  if (account && filledWith !== account) {
    setFilledWith(account);
    setForm({ first_name: account.first_name ?? '', last_name: account.last_name ?? '', phone: account.phone ?? '', address: account.address ?? '', reference: account.reference ?? '' });
  }

  const legal = (
    <View style={st.legal}>
      <Text style={st.link} onPress={() => openWebPage('/terminos')}>Términos y condiciones</Text>
      <Text style={st.link} onPress={() => openWebPage('/privacidad')}>Política de privacidad</Text>
      <Text style={st.link} onPress={() => openWebPage('/arrepentimiento')}>Botón de arrepentimiento</Text>
      <Text style={st.link} onPress={() => openWebPage('/sumate')}>¿Tenés un local? Sumalo a Trappi</Text>
    </View>
  );

  if (!account) {
    return <ScrollView style={{ backgroundColor: colors.bg }} contentContainerStyle={{ padding: 16, paddingTop: insets.top + 16, gap: 16 }}><LoginCard />{legal}</ScrollView>;
  }

  const save = async () => {
    setSaving(true); setMessage(null);
    try {
      const res = await api.updateMe(form);
      setAccount(res.account);
      setMessage({ ok: true, text: 'Datos guardados.' });
    } catch (e) {
      setMessage({ ok: false, text: e instanceof Error ? e.message : 'No se pudo guardar.' });
    } finally {
      setSaving(false);
    }
  };

  const toggle = async (data: { personalize?: boolean; marketing_opt_in?: boolean }) => {
    try {
      const res = await api.updateMe(data);
      setAccount(res.account);
    } catch (e) {
      Alert.alert('No se pudo cambiar', e instanceof Error ? e.message : 'Probá de nuevo.');
    }
  };

  const logout = (everywhere: boolean) => {
    api.logout(everywhere).catch(() => {}).finally(signOut);
  };

  const remove = () => Alert.alert('Eliminar mi cuenta', 'Borramos tu cuenta y tus datos de contacto. Los pedidos que ya hiciste se guardan solo el tiempo que exigen las normas contables. No se puede deshacer.', [
    { text: 'Cancelar', style: 'cancel' },
    { text: 'Eliminar', style: 'destructive', onPress: () => {
      api.deleteMe().then(() => { signOut(); Alert.alert('Cuenta eliminada', 'Eliminamos tu cuenta. ¡Gracias por haber usado Trappi!'); })
        .catch(e => Alert.alert('No se pudo eliminar', e instanceof Error ? e.message : 'Probá de nuevo.'));
    } },
  ]);

  const pts = points.data?.enabled ? points.data : null;
  const inv = invite.data?.enabled ? invite.data : null;
  const toggleOpen = (k: Section) => setOpen(o => (o === k ? null : k));
  const fullName = [account.first_name, account.last_name].filter(Boolean).join(' ');

  return (
    <KeyboardAvoidingView style={{ flex: 1, backgroundColor: colors.bg }} behavior={Platform.OS === 'ios' ? 'padding' : undefined} keyboardVerticalOffset={90}>
      <ScrollView contentContainerStyle={{ padding: 16, gap: 18, paddingBottom: 32 }} keyboardShouldPersistTaps="handled">
        <View style={[st.head, { paddingTop: insets.top + 4 }]}>
          {account.picture_url ? <Image source={{ uri: account.picture_url }} style={st.avatar} />
            : <View style={[st.avatar, st.avatarMono]}><Text style={st.avatarText}>{(account.first_name || account.name || account.email || 'T')[0].toUpperCase()}</Text></View>}
          <View style={{ flex: 1 }}>
            <Text style={st.name} numberOfLines={1} accessibilityRole="header">{fullName || account.name || 'Tu cuenta'}</Text>
            <Text style={st.muted} numberOfLines={1}>{account.email}</Text>
          </View>
        </View>

        {pts ? (
          <Pressable onPress={() => router.push('/billetera')} style={({ pressed }) => [st.member, { borderColor: pts.tier ? TIER_EDGE[pts.tier.key] : '#8B5CF6' }, pressed && { opacity: 0.9 }]}
            accessibilityRole="button" accessibilityLabel={`Abrir la billetera. ${pts.points} Puntos Trappi, valen ${money(pts.value)}.`}>
            <View style={{ flex: 1 }}>
              <Text style={st.memberPts}>{pts.points.toLocaleString('es-AR')}<Text style={st.memberUnit}> puntos</Text></Text>
              <Text style={st.memberValue}>Valen <Text style={{ color: '#C8F560' }}>{money(pts.value)}</Text></Text>
            </View>
            <View style={{ alignItems: 'flex-end', gap: 10 }}>
              {pts.tier ? <Text style={[st.memberTier, { color: TIER_EDGE[pts.tier.key], borderColor: TIER_EDGE[pts.tier.key] }]}>{pts.tier.emoji} {pts.tier.label}</Text> : null}
              <View style={st.memberLink}><Text style={st.memberLinkText}>Billetera</Text><Ionicons name="chevron-forward" size={16} color="#fff" /></View>
            </View>
          </Pressable>
        ) : null}

        <Group title="Beneficios">
          <Row icon="wallet-outline" title="Billetera" sub="Tus puntos, sellos y cupones" onPress={() => router.push('/billetera')} />
          {pts?.tier ? (
            <Row icon="gift-outline" title="Tu cumple" sub={pts.birthday ? `${pts.birthday.day}/${pts.birthday.month}: ese mes te regalamos ${pts.tier.birthday_points} puntos` : `Cargalo y te regalamos ${pts.tier.birthday_points} puntos`}
              onPress={() => toggleOpen('bday')} open={open === 'bday'} />
          ) : null}
          {open === 'bday' && pts ? <View style={st.inside}><BirthdayCard data={pts} onSaved={points.refresh} /></View> : null}
          {inv ? <Row icon="people-outline" title="Invitá amigos" sub={`Tu amigo gana ${inv.friend_points} puntos y vos ${inv.inviter_points}`} onPress={() => toggleOpen('invite')} open={open === 'invite'} /> : null}
          {open === 'invite' && inv ? (
            <View style={[st.inside, { gap: 10 }]}>
              <Text style={st.muted}>Tu código</Text>
              <Text selectable style={st.code}>{inv.code}</Text>
              <Button title="Compartir mi link" onPress={() => Share.share({ message: inv.share_text }).catch(() => {})} />
              {inv.friends > 0 || inv.waiting > 0 ? (
                <Text style={st.muted}>
                  {inv.friends > 0 ? `Ya sumaste ${inv.friends} ${inv.friends === 1 ? 'amigo' : 'amigos'}. ` : ''}
                  {inv.waiting > 0 ? `${inv.waiting} ${inv.waiting === 1 ? 'amigo creó' : 'amigos crearon'} su cuenta y falta su primer pedido.` : ''}
                </Text>
              ) : null}
            </View>
          ) : null}
          <Row icon="heart-outline" title="Favoritos" sub={favorites.length === 1 ? '1 local' : `${favorites.length} locales`} onPress={() => toggleOpen('favs')} open={open === 'favs'} />
          {open === 'favs' ? (
            <View style={[st.inside, { gap: 10 }]}>
              {favs.length ? favs.map(f => <BigStoreCard key={f.id} store={f} tags={false} />) : <Text style={st.muted}>Tocá el corazón de un local para tenerlo acá.</Text>}
            </View>
          ) : null}
        </Group>

        <Group title="Tus pedidos">
          <Row icon="person-outline" title="Tus datos para los pedidos" sub={[fullName, account.phone].filter(Boolean).join(', ') || 'Nombre, teléfono y dirección'} onPress={() => toggleOpen('data')} open={open === 'data'} />
          {open === 'data' ? (
            <View style={st.inside}>
              <View style={{ flexDirection: 'row', gap: 10 }}>
                <Field style={{ flex: 1, minWidth: 0 }} placeholder="Nombre" value={form.first_name} onChangeText={set('first_name')} autoComplete="given-name" accessibilityLabel="Nombre" />
                <Field style={{ flex: 1, minWidth: 0 }} placeholder="Apellido" value={form.last_name} onChangeText={set('last_name')} autoComplete="family-name" accessibilityLabel="Apellido" />
              </View>
              <Field placeholder="Teléfono (WhatsApp)" value={form.phone} onChangeText={set('phone')} keyboardType="phone-pad" autoComplete="tel" accessibilityLabel="Teléfono" />
              <Field placeholder="Dirección habitual" value={form.address} onChangeText={set('address')} autoComplete="street-address" accessibilityLabel="Dirección habitual" />
              <Field placeholder="Referencia (portón, piso, timbre…)" value={form.reference} onChangeText={set('reference')} accessibilityLabel="Referencia" />
              {message ? <Text style={{ color: message.ok ? colors.good : colors.bad, fontWeight: '700', marginBottom: 8 }}>{message.text}</Text> : null}
              <Button title="Guardar mis datos" onPress={save} loading={saving} />
            </View>
          ) : null}
          <Row icon="location-outline" title="Mis direcciones" onPress={() => router.push('/location')} />
        </Group>

        <Group title="Notificaciones">
          <SwitchRow icon="pricetags-outline" title="Novedades y descuentos" sub="Como mucho un mensaje cada dos semanas." value={!!account.marketing_opt_in} onChange={on => toggle({ marketing_opt_in: on })} />
          <SwitchRow icon="sparkles-outline" title="Recomendado para vos" sub="Usa solo tus pedidos, favoritos y calificaciones." value={account.personalize !== false} onChange={on => toggle({ personalize: on })} />
        </Group>

        <Group title="Ayuda">
          <Row icon="chatbubble-ellipses-outline" title="Escribinos" sub={cfg.data?.support_whatsapp ? 'Te respondemos por WhatsApp' : 'Preguntas frecuentes y condiciones'}
            onPress={() => (cfg.data?.support_whatsapp ? Linking.openURL(`https://wa.me/${cfg.data.support_whatsapp.replace(/\D/g, '')}`) : openWebPage('/terminos'))} />
          <Row icon="storefront-outline" title="¿Tenés un local?" sub="Sumalo a Trappi" onPress={() => openWebPage('/sumate')} />
        </Group>

        <Group title="Legal">
          <Row icon="document-text-outline" title="Términos y condiciones" onPress={() => openWebPage('/terminos')} />
          <Row icon="shield-checkmark-outline" title="Política de privacidad" onPress={() => openWebPage('/privacidad')} />
          <Row icon="return-up-back-outline" title="Botón de arrepentimiento" onPress={() => openWebPage('/arrepentimiento')} />
        </Group>

        <Group title="Sesión">
          <Row icon="log-out-outline" title="Cerrar sesión" onPress={() => logout(false)} chevron={false} />
          <Row icon="phone-portrait-outline" title="Cerrar sesión en todos lados" sub="En todos los teléfonos donde entraste" onPress={() => logout(true)} chevron={false} />
          <Row icon="trash-outline" title="Eliminar mi cuenta" sub="Se borran tu cuenta y tus datos de contacto" onPress={remove} danger chevron={false} />
        </Group>

        <Text style={st.version}>Trappi {APP_VERSION}</Text>
      </ScrollView>
    </KeyboardAvoidingView>
  );
}

type Section = 'bday' | 'invite' | 'favs' | 'data';
type IconName = keyof typeof Ionicons.glyphMap;

/** Un grupo de opciones con su título (como los ajustes del teléfono). */
function Group({ title, children }: { title: string; children: ReactNode }) {
  return (
    <View style={{ gap: 8 }}>
      <Text style={st.groupTitle}>{title}</Text>
      <View style={st.group}>{children}</View>
    </View>
  );
}

function Row({ icon, title, sub, onPress, open, danger, chevron = true }: {
  icon: IconName; title: string; sub?: string; onPress: () => void; open?: boolean; danger?: boolean; chevron?: boolean;
}) {
  const tint = danger ? colors.bad : colors.brand;
  return (
    <Pressable onPress={onPress} style={({ pressed }) => [st.row, pressed && { backgroundColor: '#FAF9FC' }]} accessibilityRole="button"
      accessibilityState={open === undefined ? undefined : { expanded: open }} accessibilityLabel={sub ? `${title}. ${sub}` : title}>
      <View style={[st.rowIcon, { backgroundColor: danger ? colors.badSoft : colors.brandSoft }]}><Ionicons name={icon} size={20} color={tint} /></View>
      <View style={{ flex: 1 }}>
        <Text style={[st.rowTitle, danger && { color: colors.bad }]}>{title}</Text>
        {sub ? <Text style={st.rowSub} numberOfLines={2}>{sub}</Text> : null}
      </View>
      {chevron ? <Ionicons name={open === undefined ? 'chevron-forward' : open ? 'chevron-up' : 'chevron-down'} size={18} color="#B5AEC4" /> : null}
    </Pressable>
  );
}

function SwitchRow({ icon, title, sub, value, onChange }: { icon: IconName; title: string; sub: string; value: boolean; onChange: (v: boolean) => void }) {
  return (
    <View style={st.row}>
      <View style={[st.rowIcon, { backgroundColor: colors.brandSoft }]}><Ionicons name={icon} size={20} color={colors.brand} /></View>
      <View style={{ flex: 1 }}>
        <Text style={st.rowTitle}>{title}</Text>
        <Text style={st.rowSub}>{sub}</Text>
      </View>
      <Switch value={value} onValueChange={onChange} trackColor={{ true: colors.brand, false: colors.line }} thumbColor="#fff" accessibilityLabel={title} />
    </View>
  );
}

function Field({ style, ...props }: TextInputProps) {
  return <TextInput placeholderTextColor={colors.muted} {...props} style={[st.input, style]} />;
}

const st = StyleSheet.create({
  head: { flexDirection: 'row', alignItems: 'center', gap: 14 },
  avatar: { width: 60, height: 60, borderRadius: 30 },
  avatarMono: { backgroundColor: colors.brand, alignItems: 'center', justifyContent: 'center' },
  avatarText: { color: '#fff', fontSize: 26, fontWeight: '900' },
  name: { fontSize: 22, fontWeight: '900', color: colors.ink, letterSpacing: -0.4 },
  muted: { color: colors.muted, fontSize: 13.5, lineHeight: 19 },

  member: { flexDirection: 'row', alignItems: 'center', gap: 12, backgroundColor: '#160B2E', borderRadius: 22, borderWidth: 1.5, padding: 18 },
  memberPts: { color: '#fff', fontWeight: '900', fontSize: 32, letterSpacing: -1 },
  memberUnit: { fontSize: 15, letterSpacing: 0, color: 'rgba(255,255,255,.7)', fontWeight: '700' },
  memberValue: { color: '#fff', fontWeight: '700', fontSize: 14.5, marginTop: 2 },
  memberTier: { borderWidth: 1, borderRadius: radius.pill, paddingHorizontal: 10, paddingVertical: 3, fontWeight: '800', fontSize: 13, overflow: 'hidden' },
  memberLink: { flexDirection: 'row', alignItems: 'center', gap: 2 },
  memberLinkText: { color: '#fff', fontWeight: '800', fontSize: 14 },

  groupTitle: { fontSize: 14, fontWeight: '800', color: colors.muted, paddingHorizontal: 4 },
  group: { backgroundColor: '#fff', borderRadius: radius.lg, overflow: 'hidden' },
  row: { flexDirection: 'row', alignItems: 'center', gap: 12, minHeight: 60, paddingHorizontal: 14, paddingVertical: 10 },
  rowIcon: { width: 38, height: 38, borderRadius: 11, alignItems: 'center', justifyContent: 'center' },
  rowTitle: { fontWeight: '800', color: colors.ink, fontSize: 15.5 },
  rowSub: { color: colors.muted, fontSize: 13, marginTop: 1, lineHeight: 18 },
  inside: { paddingHorizontal: 14, paddingBottom: 14, paddingTop: 2 },
  input: { backgroundColor: '#fff', borderWidth: 1, borderColor: colors.line, borderRadius: radius.sm, paddingHorizontal: 14, paddingVertical: 12, fontSize: 16, color: colors.ink, marginBottom: 10 },
  code: { fontSize: 26, fontWeight: '900', letterSpacing: 3, color: colors.brand },
  legal: { alignItems: 'center', gap: 10, paddingVertical: 8 },
  link: { color: colors.brand, fontWeight: '700' },
  version: { textAlign: 'center', color: '#A39DB2', fontSize: 12.5 },
});
