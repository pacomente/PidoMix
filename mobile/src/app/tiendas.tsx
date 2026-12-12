import Ionicons from '@expo/vector-icons/Ionicons';
import { router, Stack } from 'expo-router';
import { setStatusBarStyle } from 'expo-status-bar';
import { useEffect, useState } from 'react';
import { Pressable, RefreshControl, ScrollView, StyleSheet, Text, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { Ill, lookOf } from '@/components/kit';
import { BigStoreCard } from '@/components/store-card';
import { Empty, ErrorState, Loading } from '@/components/ui';
import { api } from '@/lib/api';
import { colors } from '@/lib/theme';
import { useFetch } from '@/lib/useFetch';
import { useApp } from '@/state/app-state';

/** Tiendas: los comercios de la ciudad que no son comida (ferretería, librería, regalos, mascotas…). */
export default function TiendasScreen() {
  const insets = useSafeAreaInsets();
  const { location } = useApp();
  const [rubro, setRubro] = useState<number | null>(null);
  const res = useFetch(() => api.tiendas(location, rubro), [rubro, location?.lat, location?.lng]);
  useEffect(() => { setStatusBarStyle('dark'); }, []);
  const rubros = res.data?.rubros ?? [];
  const stores = res.data?.stores ?? [];
  const open = stores.filter(s => s.is_open);
  const later = stores.filter(s => !s.is_open);

  return (
    <View style={{ flex: 1, backgroundColor: colors.bg }}>
      <Stack.Screen options={{ headerShown: false }} />
      <ScrollView contentContainerStyle={{ paddingTop: insets.top + 8, paddingBottom: insets.bottom + 30 }}
        refreshControl={<RefreshControl refreshing={res.refreshing} onRefresh={res.refresh} tintColor={colors.brand} />}>
        <View style={st.head}>
          <Pressable onPress={() => (router.canGoBack() ? router.back() : router.replace('/'))} style={st.back} accessibilityRole="button" accessibilityLabel="Volver">
            <Ionicons name="chevron-back" size={22} color={colors.ink} />
          </Pressable>
          <View style={{ flex: 1 }}>
            <Text style={st.title} accessibilityRole="header">Tiendas</Text>
            <Text style={st.sub}>Lo de los comercios de tu ciudad, en tu puerta</Text>
          </View>
        </View>

        {rubros.length ? (
          <View style={st.grid}>
            {rubros.map(r => {
              const on = rubro === r.id;
              return (
                <Pressable key={r.id} onPress={() => setRubro(on ? null : r.id)} style={[st.rubro, { backgroundColor: lookOf(r.key).soft }, on && st.rubroOn]}
                  accessibilityRole="radio" accessibilityState={{ checked: on }} accessibilityLabel={`${r.label}, ${r.count} ${r.count === 1 ? 'comercio' : 'comercios'}`}>
                  <Text style={st.rubroName}>{r.label}</Text>
                  <Text style={st.rubroCount}>{r.count === 1 ? '1 comercio' : `${r.count} comercios`}</Text>
                  <Ill e={r.emoji} size={44} style={st.rubroIll} />
                </Pressable>
              );
            })}
          </View>
        ) : null}

        {res.loading && !res.data ? <Loading /> : res.error && !res.data ? <ErrorState message={res.error} onRetry={res.reload} />
          : !stores.length ? <Empty emoji="🛍️" title="Todavía no hay tiendas en tu zona" text="Estamos sumando ferreterías, librerías y más. ¿Tenés un comercio? Sumalo desde trappi.com.ar/sumate." />
          : (
            <>
              {open.length ? <Text style={st.h2}>Abiertos ahora</Text> : null}
              {open.map(s => <BigStoreCard key={s.id} store={s} tags={false} />)}
              {later.length ? <Text style={st.h2}>Abren más tarde</Text> : null}
              {later.map(s => <BigStoreCard key={s.id} store={s} tags={false} />)}
            </>
          )}
      </ScrollView>
    </View>
  );
}

const st = StyleSheet.create({
  head: { flexDirection: 'row', alignItems: 'center', gap: 10, paddingHorizontal: 16 },
  back: { width: 44, height: 44, borderRadius: 22, backgroundColor: '#fff', alignItems: 'center', justifyContent: 'center' },
  title: { fontSize: 28, fontWeight: '900', color: colors.ink, letterSpacing: -0.6 },
  sub: { fontSize: 13.5, color: colors.muted, marginTop: 1 },
  grid: { flexDirection: 'row', flexWrap: 'wrap', gap: 10, paddingHorizontal: 16, marginTop: 16 },
  rubro: { width: '31%', flexGrow: 1, minHeight: 100, borderRadius: 18, padding: 12, overflow: 'hidden', borderWidth: 2, borderColor: 'transparent' },
  rubroOn: { borderColor: colors.ink },
  rubroName: { fontSize: 14.5, fontWeight: '900', color: colors.ink },
  rubroCount: { fontSize: 11.5, fontWeight: '700', color: colors.muted, marginTop: 1 },
  rubroIll: { position: 'absolute', right: 8, bottom: 8 },
  h2: { fontSize: 19, fontWeight: '900', color: colors.ink, paddingHorizontal: 16, marginTop: 22, marginBottom: 2 },
});
