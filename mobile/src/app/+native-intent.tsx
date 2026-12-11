import { webLinkTarget } from '@/lib/links';

/**
 * Links que abren la app. trappi://auth (vuelta del ingreso con código por email) y trappi://pago (vuelta de
 * pagar con Mercado Pago) los resuelve WebBrowser.openAuthSessionAsync (lib/auth.ts y lib/pay.ts), así que el
 * router no navega a ningún lado.
 */
function isAuthReturn(path: string): boolean {
  if (/^trappi:\/\/(auth|pago)([/?#]|$)/i.test(path)) return true;  // trappi://auth?code=... / trappi://pago?order=...
  const rest = path.replace(/^[a-z][\w+.-]*:\/\/[^/]*/i, '');   // exp://192.168.0.2:8081/--/auth?code=... (Expo Go)
  return /(^|\/)(--\/)?(auth|pago)([/?#]|$)/.test(rest);
}

export function redirectSystemPath({ path, initial }: { path: string; initial: boolean }) {
  try {
    if (isAuthReturn(path)) return initial ? '/' : null;
    const web = webLinkTarget(path);
    if (web) return web;
    return path;
  } catch {
    return '/';
  }
}
