import Ionicons from '@expo/vector-icons/Ionicons';
import { useEffect, useState } from 'react';
import { Linking, Pressable, StyleSheet, Text, View } from 'react-native';

import type { AppConfig } from '@/lib/api';
import { load, save } from '@/lib/storage';
import { colors } from '@/lib/theme';
import { APP_VERSION, isOutdated } from '@/lib/version';

const KEY = 'update-dismissed';

/**
 * Aviso suave de versión nueva: si en el panel se cargó la última versión publicada y la instalada es más
 * vieja, se muestra un cartel con "Actualizar". Se puede cerrar; vuelve a aparecer solo con otra versión nueva.
 * (Para obligar a actualizar está la versión mínima, que bloquea la app: components/app-gate.tsx.)
 */
export function UpdateBanner({ app }: { app: AppConfig['app'] | undefined }) {
  const [dismissed, setDismissed] = useState<string | null | undefined>(undefined);
  useEffect(() => { load<string | null>(KEY, null).then(setDismissed); }, []);
  const latest = app?.latest_version;
  if (!app || !latest || dismissed === undefined || dismissed === latest || !isOutdated(APP_VERSION, latest)) return null;
  const close = () => { setDismissed(latest); save(KEY, latest); };
  return (
    <View style={st.wrap} accessibilityRole="summary">
      <View style={st.icon}><Ionicons name="arrow-up-circle" size={26} color={colors.brand} /></View>
      <View style={{ flex: 1 }}>
        <Text style={st.title}>Hay una versión nueva de Trappi</Text>
        {!!app.update_message && <Text style={st.text}>{app.update_message}</Text>}
        <Pressable onPress={() => Linking.openURL(app.download_url)} style={st.btn} accessibilityRole="button" accessibilityLabel="Actualizar la app en Google Play">
          <Text style={st.btnText}>Actualizar</Text>
        </Pressable>
      </View>
      <Pressable onPress={close} hitSlop={12} style={st.close} accessibilityRole="button" accessibilityLabel="Cerrar el aviso de versión nueva">
        <Ionicons name="close" size={20} color={colors.muted} />
      </Pressable>
    </View>
  );
}

const st = StyleSheet.create({
  wrap: { flexDirection: 'row', gap: 12, marginHorizontal: 16, marginTop: 14, padding: 14, borderRadius: 18, backgroundColor: '#fff', borderWidth: 2, borderColor: colors.brand + '33' },
  icon: { width: 40, height: 40, borderRadius: 12, backgroundColor: colors.brand + '14', alignItems: 'center', justifyContent: 'center' },
  title: { fontSize: 16, fontWeight: '800', color: colors.ink },
  text: { fontSize: 14, color: colors.muted, marginTop: 2 },
  btn: { alignSelf: 'flex-start', marginTop: 10, paddingHorizontal: 16, minHeight: 40, justifyContent: 'center', borderRadius: 12, backgroundColor: colors.brand },
  btnText: { color: '#fff', fontWeight: '800', fontSize: 15 },
  close: { width: 32, height: 32, alignItems: 'center', justifyContent: 'center' },
});
