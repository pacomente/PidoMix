import Ionicons from '@expo/vector-icons/Ionicons';
import { router, useLocalSearchParams } from 'expo-router';
import { useCallback, useEffect, useRef, useState } from 'react';
import { ActivityIndicator, FlatList, Image, KeyboardAvoidingView, Platform, Pressable, ScrollView, Text, TextInput, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { api, authImage } from '@/lib/api';
import { takePhoto } from '@/lib/camera';
import { markSeen } from '@/lib/chat-seen';
import { radius, themed } from '@/lib/theme';
import type { ChatMessage, ChatThread } from '@/lib/types';
import { useColors } from '@/state/prefs';

const POLL_MS = 4000;
const QUICK: Record<ChatThread, string[]> = {
  cliente: ['Ya estoy llegando 🛵', 'Estoy en la puerta', '¿Podés bajar?', 'No encuentro la dirección, ¿me ayudás?', 'Llego en 5 minutos'],
  local: ['Voy en camino al local', 'Llegué, ¿está listo?', 'Falta un producto', 'El cliente no responde'],
};

/** Chat del pedido: con el cliente o con el local, con fotos. Sin pasarse los teléfonos. */
export default function ChatScreen() {
  const c = useColors(), st = useSt(c);
  const insets = useSafeAreaInsets();
  const params = useLocalSearchParams<{ order: string; thread?: string }>();
  const orderId = Number(params.order);
  const [thread, setThread] = useState<ChatThread>(params.thread === 'local' ? 'local' : 'cliente');
  const [msgs, setMsgs] = useState<Record<ChatThread, ChatMessage[]>>({ cliente: [], local: [] });
  const [canWrite, setCanWrite] = useState(true);
  const [text, setText] = useState('');
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);
  const list = useRef<FlatList<ChatMessage>>(null);
  const lastId = useRef<Record<ChatThread, number>>({ cliente: 0, local: 0 });

  const add = useCallback((t: ChatThread, items: ChatMessage[]) => {
    if (!items.length) return;
    lastId.current[t] = Math.max(lastId.current[t], ...items.map(m => m.id));
    markSeen(orderId, t, lastId.current[t]);
    setMsgs(m => ({ ...m, [t]: [...m[t], ...items.filter(n => !m[t].some(o => o.id === n.id))] }));
  }, [orderId]);

  const poll = useCallback(async () => {
    try {
      const r = await api.chat(orderId, thread, lastId.current[thread]);
      add(thread, r.messages);
      setCanWrite(r.can_write);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'No se pudo cargar el chat.');
    } finally {
      setLoaded(true);
    }
  }, [orderId, thread, add]);

  useEffect(() => {
    poll();
    const t = setInterval(poll, POLL_MS);
    return () => clearInterval(t);
  }, [poll]);

  const send = async (value = text.trim()) => {
    if (!value || sending) return;
    setSending(true);
    try {
      add(thread, [(await api.chatSend(orderId, thread, value)).message]);
      setText('');
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'No se pudo mandar.');
    } finally { setSending(false); }
  };

  const sendPhoto = async () => {
    const uri = await takePhoto();
    if (!uri) return;
    setSending(true);
    try {
      add(thread, [(await api.chatPhoto(orderId, thread, uri)).message]);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'No se pudo mandar la foto.');
    } finally { setSending(false); }
  };

  const time = (at: string) => new Date(at).toLocaleTimeString('es-AR', { hour: '2-digit', minute: '2-digit' });

  return (
    <KeyboardAvoidingView style={{ flex: 1, backgroundColor: c.bg }} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
      <View style={[st.head, { paddingTop: insets.top + 6 }]}>
        <Pressable onPress={() => router.back()} style={st.back} accessibilityRole="button" accessibilityLabel="Volver" hitSlop={8}>
          <Ionicons name="chevron-back" size={26} color={c.ink} />
        </Pressable>
        <View style={{ flex: 1 }}>
          <Text style={st.headTitle}>Chat del pedido #{orderId}</Text>
          <Text style={st.headSub}>Sin pasarse los teléfonos</Text>
        </View>
      </View>
      <View style={st.tabs} accessibilityRole="tablist">
        {(['cliente', 'local'] as ChatThread[]).map(t => (
          <Pressable key={t} onPress={() => setThread(t)} style={[st.tab, thread === t && st.tabOn]} accessibilityRole="tab" accessibilityState={{ selected: thread === t }}>
            <Ionicons name={t === 'cliente' ? 'person' : 'storefront'} size={16} color={thread === t ? c.onInverse : c.muted} />
            <Text style={[st.tabText, thread === t && st.tabTextOn]}>{t === 'cliente' ? 'Cliente' : 'Local'}</Text>
          </Pressable>
        ))}
      </View>

      {!loaded ? <ActivityIndicator style={{ marginTop: 40 }} color={c.go} /> : (
        <FlatList
          ref={list}
          data={msgs[thread]}
          keyExtractor={m => String(m.id)}
          contentContainerStyle={{ padding: 14, gap: 8, flexGrow: 1 }}
          onContentSizeChange={() => list.current?.scrollToEnd({ animated: true })}
          ListEmptyComponent={
            <View style={st.empty}>
              <Ionicons name="chatbubbles-outline" size={40} color={c.muted} />
              <Text style={st.emptyText}>{thread === 'cliente'
                ? 'Escribile al cliente si no encontrás la dirección o para avisarle que llegaste.'
                : 'Hablá con el local si falta algo o el pedido no está listo.'}</Text>
            </View>
          }
          renderItem={({ item }) => {
            const mine = item.sender === 'courier', sys = item.sender === 'system';
            return (
              <View style={[st.bubble, mine ? st.mine : sys ? st.sys : st.theirs]}>
                {!!item.photo && <Image source={authImage(item.photo)} style={st.photo} resizeMode="cover" accessibilityLabel="Foto" />}
                {!!item.text && <Text style={[st.text, mine && { color: '#fff' }, sys && st.sysText]}>{item.text}</Text>}
                <Text style={[st.time, mine && { color: 'rgba(255,255,255,.75)' }]}>{time(item.at)}</Text>
              </View>
            );
          }}
        />
      )}

      {!!error && <Text style={st.error}>{error}</Text>}
      {canWrite ? (
        <View style={[st.compose, { paddingBottom: insets.bottom + 8 }]}>
          <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ paddingHorizontal: 12, gap: 6 }} keyboardShouldPersistTaps="handled">
            {QUICK[thread].map(q => (
              <Pressable key={q} onPress={() => send(q)} disabled={sending} style={st.chip} accessibilityRole="button" accessibilityLabel={`Mandar: ${q}`}>
                <Text style={st.chipText}>{q}</Text>
              </Pressable>
            ))}
          </ScrollView>
          <View style={st.inputRow}>
            <Pressable onPress={sendPhoto} disabled={sending} style={st.iconBtn} accessibilityRole="button" accessibilityLabel="Mandar una foto">
              <Ionicons name="camera" size={22} color={c.ink} />
            </Pressable>
            <TextInput value={text} onChangeText={setText} placeholder="Escribí un mensaje" placeholderTextColor={c.muted} style={st.input} multiline maxLength={600} accessibilityLabel="Mensaje" />
            <Pressable onPress={() => send()} disabled={sending || !text.trim()} style={[st.send, (!text.trim() || sending) && { opacity: 0.4 }]} accessibilityRole="button" accessibilityLabel="Enviar">
              {sending ? <ActivityIndicator color="#fff" /> : <Ionicons name="send" size={20} color="#fff" />}
            </Pressable>
          </View>
        </View>
      ) : <Text style={[st.closed, { paddingBottom: insets.bottom + 14 }]}>El chat se cerró: el pedido ya terminó.</Text>}
    </KeyboardAvoidingView>
  );
}

const useSt = themed(c => ({
  head: { flexDirection: 'row', alignItems: 'center', gap: 6, paddingHorizontal: 10, paddingBottom: 10, backgroundColor: c.bg },
  back: { padding: 4 },
  headTitle: { color: c.ink, fontWeight: '900', fontSize: 18 },
  headSub: { color: c.muted, fontSize: 12.5, fontWeight: '600' },
  tabs: { flexDirection: 'row', gap: 8, paddingHorizontal: 14, paddingBottom: 10, borderBottomWidth: 1, borderBottomColor: c.line },
  tab: { flex: 1, flexDirection: 'row', gap: 6, alignItems: 'center', justifyContent: 'center', paddingVertical: 10, borderRadius: radius.pill, backgroundColor: c.card2 },
  tabOn: { backgroundColor: c.inverse },
  tabText: { fontWeight: '800', color: c.muted, fontSize: 15 },
  tabTextOn: { color: c.onInverse },
  empty: { flex: 1, alignItems: 'center', justifyContent: 'center', gap: 10, paddingHorizontal: 30 },
  emptyText: { color: c.muted, textAlign: 'center', fontSize: 15, lineHeight: 21 },
  bubble: { maxWidth: '82%', borderRadius: radius.md, paddingHorizontal: 12, paddingVertical: 9, gap: 4 },
  mine: { alignSelf: 'flex-end', backgroundColor: c.go, borderBottomRightRadius: 4 },
  theirs: { alignSelf: 'flex-start', backgroundColor: c.card2, borderBottomLeftRadius: 4 },
  sys: { alignSelf: 'center', backgroundColor: c.cashBg },
  text: { fontSize: 15.5, color: c.ink, lineHeight: 21 },
  sysText: { fontWeight: '700', textAlign: 'center' },
  time: { fontSize: 11, color: c.muted, alignSelf: 'flex-end' },
  photo: { width: 220, height: 220, borderRadius: radius.sm, backgroundColor: c.line },
  error: { color: c.dangerText, textAlign: 'center', paddingHorizontal: 12, paddingVertical: 4, fontWeight: '700' },
  compose: { borderTopWidth: 1, borderTopColor: c.line, paddingTop: 8, gap: 8, backgroundColor: c.card },
  chip: { backgroundColor: c.card2, borderRadius: radius.pill, paddingHorizontal: 13, paddingVertical: 8 },
  chipText: { fontWeight: '700', color: c.ink, fontSize: 13.5 },
  inputRow: { flexDirection: 'row', alignItems: 'flex-end', gap: 8, paddingHorizontal: 10 },
  iconBtn: { width: 46, height: 46, borderRadius: 23, backgroundColor: c.card2, alignItems: 'center', justifyContent: 'center' },
  input: { flex: 1, minHeight: 46, maxHeight: 110, borderRadius: 23, backgroundColor: c.card2, paddingHorizontal: 16, paddingVertical: 11, fontSize: 15.5, color: c.ink },
  send: { width: 46, height: 46, borderRadius: 23, backgroundColor: c.money, alignItems: 'center', justifyContent: 'center' },
  closed: { textAlign: 'center', color: c.muted, paddingTop: 14, fontWeight: '600' },
}));
