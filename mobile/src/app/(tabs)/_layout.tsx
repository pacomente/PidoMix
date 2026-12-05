import Ionicons from '@expo/vector-icons/Ionicons';
import { Tabs } from 'expo-router/js-tabs';
import type { ColorValue } from 'react-native';

import { colors } from '@/lib/theme';

// íconos de línea (más nítidos que los dibujos chicos): lleno el de la pestaña elegida
type IconName = React.ComponentProps<typeof Ionicons>['name'];
const icon = (on: IconName, off: IconName) => {
  const TabIcon = ({ focused, color }: { focused: boolean; color: ColorValue }) => <Ionicons name={focused ? on : off} size={25} color={color} />;
  return TabIcon;
};

export default function TabsLayout() {
  return (
    <Tabs screenOptions={{ tabBarActiveTintColor: colors.brand, tabBarInactiveTintColor: '#9A93A8', headerTitleStyle: { fontWeight: '800', color: colors.ink }, headerTitleAlign: 'center',
      tabBarLabelStyle: { fontWeight: '800', fontSize: 11.5 }, tabBarStyle: { height: 68, paddingTop: 7, paddingBottom: 9, borderTopColor: colors.line, backgroundColor: '#fff' } }}>
      <Tabs.Screen name="index" options={{ title: 'Inicio', headerShown: false, tabBarIcon: icon('home', 'home-outline') }} />
      <Tabs.Screen name="search" options={{ title: 'Buscar', headerShown: false, tabBarIcon: icon('search', 'search-outline') }} />
      <Tabs.Screen name="orders" options={{ title: 'Pedidos', headerShown: false, tabBarIcon: icon('receipt', 'receipt-outline') }} />
      <Tabs.Screen name="account" options={{ title: 'Cuenta', headerShown: false, tabBarIcon: icon('person', 'person-outline') }} />
      {/* promos y el carrito se abren desde el inicio (banner, ícono de arriba y la barra «Ver mi pedido») */}
      <Tabs.Screen name="promos" options={{ title: 'Promos', headerShown: false, href: null }} />
      <Tabs.Screen name="cart" options={{ title: 'Tu pedido', href: null, headerShown: false, tabBarStyle: { display: 'none' } }} />
    </Tabs>
  );
}
