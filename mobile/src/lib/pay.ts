import * as Linking from 'expo-linking';
import { Platform } from 'react-native';
import * as WebBrowser from 'expo-web-browser';

import { API_URL } from './api';

/**
 * Pagar con Mercado Pago sin salir de la app: el pago (el Checkout de Mercado Pago, con tarjetas guardadas,
 * dinero en cuenta y cuotas) se abre en una ventana encima de la app y, al terminar, el sitio de Trappi
 * vuelve a trappi://pago y la ventana se cierra sola. La app no decide si se pagó: lo lee del servidor,
 * que se lo pregunta a Mercado Pago.
 * Termina cuando se cierra la ventana (pagó, canceló o la cerró).
 */
export async function payOnline(payPath: string): Promise<void> {
  const base = API_URL + payPath;
  if (Platform.OS === 'web') { await Linking.openURL(base); return; }
  const back = Linking.createURL('pago');
  const url = `${base}${base.includes('?') ? '&' : '?'}vuelta=${encodeURIComponent(back)}`;
  try {
    await WebBrowser.openAuthSessionAsync(url, back, { showInRecents: true });
  } catch {
    await Linking.openURL(base);  // sin ventana dentro de la app (raro): el navegador, como antes
  }
}
