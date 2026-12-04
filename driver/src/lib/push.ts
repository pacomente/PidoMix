import * as Device from 'expo-device';
import * as Notifications from 'expo-notifications';
import { Platform } from 'react-native';

import { startOfferAlarm, stopOfferAlarm } from './sounds';

Notifications.setNotificationHandler({
  handleNotification: async () => ({ shouldShowBanner: true, shouldShowList: true, shouldPlaySound: true, shouldSetBadge: false }),
});

// canal con el sonido de oferta (el sonido de un canal no se puede cambiar: por eso es uno nuevo)
export const CHANNEL = 'viajes_nuevos';
const SOUND = 'trappi_repartidor_nuevo.wav';
const OLD_CHANNELS = ['ofertas', 'viajes'];  // los de las versiones anteriores

let channelReady: Promise<void> | null = null;
function ensureChannel() {
  channelReady ??= Platform.OS === 'android'
    ? Notifications.setNotificationChannelAsync(CHANNEL, {
        name: 'Viajes nuevos',
        importance: Notifications.AndroidImportance.MAX,
        sound: SOUND,
        vibrationPattern: [0, 400, 200, 400, 200, 400],
        lightColor: '#06C167',
        lockscreenVisibility: Notifications.AndroidNotificationVisibility.PUBLIC,
        bypassDnd: true,
      })
        .then(() => Notifications.setNotificationChannelAsync('mensajes', {  // chat con el cliente y el local
          name: 'Mensajes del pedido', importance: Notifications.AndroidImportance.HIGH, vibrationPattern: [0, 200, 120, 200], lightColor: '#06C167',
        }))
        .then(() => Promise.all(OLD_CHANNELS.map(id => Notifications.deleteNotificationChannelAsync(id).catch(() => {})))).then(() => undefined)
    : Promise.resolve();
  return channelReady;
}

/** Token de Firebase para que las ofertas suenen con la app en segundo plano. null si no hay permiso o Firebase. */
export async function getPushToken(): Promise<string | null> {
  if (Platform.OS === 'web' || !Device.isDevice) return null;
  try {
    await ensureChannel();
    let perm = await Notifications.getPermissionsAsync();
    if (!perm.granted && perm.canAskAgain) perm = await Notifications.requestPermissionsAsync();
    if (!perm.granted) return null;
    const { data } = await Notifications.getDevicePushTokenAsync();
    return typeof data === 'string' ? data : null;
  } catch {
    return null;
  }
}

/** Aviso fuerte de oferta nueva con la app abierta: suena y vibra cada pocos segundos hasta que acepte o rechace. */
export async function alertOffer() {
  await ensureChannel().catch(() => {});
  await startOfferAlarm();
}

export const stopAlert = stopOfferAlarm;

/** Tocar el aviso de un mensaje del chat abre ese chat. */
export function onChatNotificationTap(open: (orderId: number) => void) {
  const sub = Notifications.addNotificationResponseReceivedListener(r => {
    const data = r.notification.request.content.data as Record<string, unknown> | undefined;
    let body: unknown = data?.body ?? data;
    if (typeof body === 'string') { try { body = JSON.parse(body); } catch { body = null; } }
    const b = body as { kind?: string; order_id?: number } | null;
    if (b?.kind === 'chat' && b.order_id) open(Number(b.order_id));
  });
  return () => sub.remove();
}
