import { Camera, GeoJSONSource, Layer, Map, ViewAnnotation, type CameraRef } from '@maplibre/maplibre-react-native';
import { memo, useEffect, useMemo, useRef } from 'react';
import { StyleSheet, Text, View } from 'react-native';

import { useGlidingPoint } from '@/lib/glide';
import { PIN, type PinKind } from '@/lib/pins';
import { brand } from '@/lib/theme';
import { useConfig } from '@/state/config';
import { useColors } from '@/state/prefs';


type P = { lat: number; lng: number };
/** la ubicación del repartidor; heading/speed vienen del GPS (rumbo en grados y m/s) */
export type Me = P & { heading?: number | null; speed?: number | null };
export type MapTarget = { kind: PinKind; point: P; label: string };
export type MapHotspot = { lat: number; lng: number; radius_m: number; orders: number };
/** su personaje en el mapa (lo elige en «Tu estilo»); null: el punto de siempre */
export type MeStyle = { avatar: string | null; color: string | null } | null;

const lngLat = (p: P): [number, number] => [p.lng, p.lat];
const HEAT = '#FF6A2B';
const FOLLOW_MS = 900;  // lo que tarda la cámara en seguirlo; su punto se desliza en el mismo tiempo
const MOVING_MS = 1.5;  // más rápido que esto (m/s) el mapa gira hacia donde va

/** círculo como polígono (MapLibre pinta círculos en píxeles; acá tiene que ser en metros) */
function circle(h: MapHotspot, sides = 32): [number, number][] {
  const out: [number, number][] = [];
  const dLat = h.radius_m / 111_320, dLng = dLat / Math.cos(h.lat * Math.PI / 180);
  for (let i = 0; i <= sides; i++) {
    const a = (i / sides) * 2 * Math.PI;
    out.push([h.lng + dLng * Math.cos(a), h.lat + dLat * Math.sin(a)]);
  }
  return out;
}

/** Mapa a pantalla completa: el repartidor, el local y el cliente, la ruta por calle al próximo destino
 * (o una línea recta si no hay ruta) y las zonas con pedidos esperando en rojo.
 * follow: la cámara lo sigue de cerca, inclinada y girando hacia donde va (como un GPS); si mueve el mapa
 * con el dedo, avisa con onUserMove para que se apague. Sin follow muestra todo el recorrido.
 * recenter: cambiarlo vuelve a encuadrar (el botón de recentrar). */
export const DriverMap = memo(function DriverMap({ me, meStyle = null, targets, bottomInset, path, hotspots = [], follow = false, recenter = 0, onUserMove }: {
  me: Me | null; meStyle?: MeStyle; targets: MapTarget[]; bottomInset: number; path?: [number, number][] | null; hotspots?: MapHotspot[];
  follow?: boolean; recenter?: number; onUserMove?: () => void;
}) {
  const { map_style: day, map_style_night: night } = useConfig();  // proveedor elegido en el panel (por defecto OpenFreeMap)
  const c = useColors();
  const mapStyle = c.dark && night ? night : day;
  const camera = useRef<CameraRef>(null);
  const shownMe = useGlidingPoint(me, FOLLOW_MS);
  const points = useMemo(() => [...(me ? [me] : []), ...targets.map(t => t.point)], [me, targets]);
  const key = points.map(p => `${p.lat.toFixed(4)},${p.lng.toFixed(4)}`).join('|');
  const padding = { top: 140, left: 60, right: 60, bottom: bottomInset + 40 };

  // seguirlo: centrado en él, más cerca y mirando para adelante
  const moving = !!me && (me.speed ?? 0) > MOVING_MS && me.heading !== null && me.heading !== undefined && me.heading >= 0;
  useEffect(() => {
    if (!follow || !me || !camera.current) return;
    camera.current.easeTo({ center: lngLat(me), zoom: 16.5, pitch: 45, ...(moving ? { bearing: me.heading! } : {}),
      padding: { top: 0, left: 0, right: 0, bottom: bottomInset * 0.6 }, duration: FOLLOW_MS });
  }, [follow, me?.lat, me?.lng, moving, bottomInset, recenter]); // eslint-disable-line react-hooks/exhaustive-deps

  // vista general: todos los puntos en pantalla
  useEffect(() => {
    if (follow || !camera.current || !points.length) return;
    if (points.length === 1) {
      camera.current.easeTo({ center: lngLat(points[0]), zoom: 15, pitch: 0, bearing: 0, duration: 600 });
      return;
    }
    const lngs = points.map(p => p.lng), lats = points.map(p => p.lat);
    camera.current.fitBounds([Math.min(...lngs), Math.min(...lats), Math.max(...lngs), Math.max(...lats)], { padding, duration: 700 });
  }, [follow, key, bottomInset, recenter]); // eslint-disable-line react-hooks/exhaustive-deps

  // lo que se le pasa al mapa nativo se arma de nuevo solo si cambió (no con cada movimiento del GPS)
  const next = targets[0];
  const real = !!path && path.length > 1;
  const realRoute = useMemo(() => (real ? { type: 'Feature' as const, properties: {}, geometry: { type: 'LineString' as const, coordinates: path! } } : null), [real, path]);
  const lineKey = !real && me && next ? `${me.lat.toFixed(4)},${me.lng.toFixed(4)}>${next.point.lat},${next.point.lng}` : '';
  const straight = useMemo(() => (lineKey && me && next
    ? { type: 'Feature' as const, properties: {}, geometry: { type: 'LineString' as const, coordinates: [lngLat(me), lngLat(next.point)] } } : null), [lineKey]); // eslint-disable-line react-hooks/exhaustive-deps
  const route = realRoute ?? straight;
  const zonesKey = hotspots.map(h => `${h.lat},${h.lng},${h.radius_m}`).join('|');
  const zones = useMemo(() => ({
    type: 'FeatureCollection' as const,
    features: hotspots.map((h, i) => ({ type: 'Feature' as const, id: i, properties: { orders: h.orders }, geometry: { type: 'Polygon' as const, coordinates: [circle(h)] } })),
  }), [zonesKey]); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <Map style={StyleSheet.absoluteFill} mapStyle={mapStyle} logo={false} compass={false} attributionPosition={{ top: 8, right: 8 }}
      onRegionWillChange={e => { if (e.nativeEvent.userInteraction) onUserMove?.(); }}>
      <Camera ref={camera} initialViewState={{ center: me ? lngLat(me) : [-62.2663, -38.7183], zoom: 14 }} />
      {hotspots.length > 0 && (
        <GeoJSONSource id="demanda" data={zones}>
          {/* mapa de calor: naranja donde hay pedidos esperando */}
          <Layer id="demanda-relleno" type="fill" paint={{ 'fill-color': HEAT, 'fill-opacity': 0.32 }} />
          <Layer id="demanda-borde" type="line" paint={{ 'line-color': HEAT, 'line-width': 2, 'line-opacity': 0.45, 'line-blur': 3 }} />
        </GeoJSONSource>
      )}
      {route && (
        <GeoJSONSource id="ruta" data={route}>
          <Layer id="ruta-borde" type="line" paint={{ 'line-color': c.dark ? '#0B1A33' : '#FFFFFF', 'line-width': real ? 11 : 8 }} layout={{ 'line-cap': 'round', 'line-join': 'round' }} />
          {real
            ? <Layer id="ruta-linea" type="line" paint={{ 'line-color': brand.go, 'line-width': 7 }} layout={{ 'line-cap': 'round', 'line-join': 'round' }} />
            : <Layer id="ruta-linea" type="line" paint={{ 'line-color': c.ink, 'line-width': 4, 'line-dasharray': [1.5, 1.5] }} layout={{ 'line-cap': 'round' }} />}
        </GeoJSONSource>
      )}
      {targets.map(t => (
        <ViewAnnotation key={t.kind} id={t.kind} lngLat={lngLat(t.point)} anchor="bottom">
          <View style={st.pinWrap}>
            <View style={[st.pin, !!PIN[t.kind].color && { backgroundColor: PIN[t.kind].color! }]}>
              <Text style={st.pinIcon}>{PIN[t.kind].icon}</Text>
            </View>
            <View style={[st.pinTail, !!PIN[t.kind].color && { borderTopColor: PIN[t.kind].color! }]} />
          </View>
        </ViewAnnotation>
      ))}
      {shownMe && (
        <ViewAnnotation id="yo" lngLat={lngLat(shownMe)} anchor="center">
          {meStyle?.avatar
            ? <View style={[st.avatarHalo, { backgroundColor: (meStyle.color || brand.go) + '40' }]}><View style={[st.avatar, { backgroundColor: meStyle.color || brand.go }]}><Text style={st.avatarTxt}>{meStyle.avatar}</Text></View></View>
            : moving && follow
              ? <View style={st.arrow}><Text style={st.arrowTxt}>▲</Text></View>  // la cámara ya gira con él: la flecha apunta para arriba
              : <View style={st.meHalo}><View style={st.me} /></View>}
        </ViewAnnotation>
      )}
    </Map>
  );
});

const st = StyleSheet.create({
  pinWrap: { alignItems: 'center' },
  pin: { width: 40, height: 40, borderRadius: 12, backgroundColor: '#000', alignItems: 'center', justifyContent: 'center', borderWidth: 3, borderColor: '#fff' },
  pinIcon: { fontSize: 18 },
  pinTail: { width: 0, height: 0, borderLeftWidth: 7, borderRightWidth: 7, borderTopWidth: 9, borderLeftColor: 'transparent', borderRightColor: 'transparent', borderTopColor: '#000', marginTop: -2 },
  meHalo: { width: 34, height: 34, borderRadius: 17, backgroundColor: 'rgba(108,43,217,.22)', alignItems: 'center', justifyContent: 'center' },
  me: { width: 18, height: 18, borderRadius: 9, backgroundColor: brand.go, borderWidth: 3, borderColor: '#fff' },
  arrow: { width: 36, height: 36, borderRadius: 18, backgroundColor: brand.go, borderWidth: 3, borderColor: '#fff', alignItems: 'center', justifyContent: 'center' },
  arrowTxt: { color: '#fff', fontSize: 16, marginTop: -2 },
  avatarHalo: { width: 60, height: 60, borderRadius: 30, alignItems: 'center', justifyContent: 'center' },
  avatar: { width: 44, height: 44, borderRadius: 22, borderWidth: 3, borderColor: '#fff', alignItems: 'center', justifyContent: 'center', shadowColor: '#000', shadowOpacity: 0.4, shadowRadius: 6, elevation: 6 },
  avatarTxt: { fontSize: 24 },
});
