"""Configuración de la plataforma que el superadmin cambia desde el panel (/admin/settings).

Cada opción tiene un valor por defecto: si nadie la tocó, la plataforma funciona como siempre.
Se guardan en la tabla settings (clave/valor) y se leen con una caché corta para no consultar
la base en cada request.
"""
import re
import threading
import time
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Setting
from .forms import parse_number

GITHUB_APK = 'https://github.com/pacomente/PidoMix/releases/download/app-android/'

MAP_STYLES = {
    'liberty': ('OpenFreeMap · Liberty (colores, recomendado)', 'https://tiles.openfreemap.org/styles/liberty'),
    'bright': ('OpenFreeMap · Bright (más contraste)', 'https://tiles.openfreemap.org/styles/bright'),
    'positron': ('OpenFreeMap · Positron (gris claro, minimalista)', 'https://tiles.openfreemap.org/styles/positron'),
    'custom': ('Otro proveedor (URL de un estilo MapLibre)', ''),
}


@dataclass
class Option:
    key: str
    kind: str  # bool, int, float, str, text, choice, url, version
    default: object
    label: str
    help: str = ''
    section: str = ''
    min: float | None = None
    max: float | None = None
    choices: dict = field(default_factory=dict)


SECTIONS = {
    'apps': ('Apps y mantenimiento', 'Apagá cualquier parte de Trappi mientras la actualizás. Los usuarios ven el mensaje que escribas; el panel y comandas siguen funcionando.'),
    'couriers': ('Repartidores', 'Cómo se ofrecen los viajes y cuánto gana cada repartidor.'),
    'maps': ('Mapas y direcciones', 'Proveedores de mapas de la app de repartidores y de la web, y el buscador de direcciones.'),
    'fleet': ('Flota Trappi y cobertura', 'Cuándo opera la flota, qué pasa fuera de cobertura y quién paga el envío. Las zonas y tarifas por km se administran en Logística → Zonas.'),
    'operating': ('Costo operativo de la flota', 'Estimación interna de lo que cuesta cada entrega (no se le cobra al cliente). Sirve para la rentabilidad.'),
    'payouts': ('Pago a repartidores (fórmula de la flota)', 'Se usa cuando "Cuánto gana el repartidor" está en "Fórmula de la flota". Pago = base + km × valor + por entrega + bonos + adicionales.'),
    'demand': ('Demanda y multiplicador', 'Cuando hay más pedidos esperando que repartidores libres, la app de repartidores muestra la zona en rojo y '
               'el viaje paga más (multiplicador sobre lo que gana). El extra lo pone Trappi: solo aplica a la flota de Trappi y tiene tope. Arranca apagado.'),
    'cash': ('Efectivo y retiro', 'Límite de efectivo que un repartidor puede tener sin rendir, cómo se le paga al local en los pedidos en efectivo y el código de retiro.'),
    'commissions': ('Comisiones por plan', 'Comisión = % sobre los productos + fijo, con mínimo y máximo opcionales (0 = sin límite). Cada comercio puede tener la suya en su ficha.'),
    'payments': ('Pagos online (Mercado Pago)', 'Las credenciales van en variables de entorno de Render (nunca acá). Cada comercio conecta su cuenta desde "Pagos y liquidaciones".'),
    'ai': ('Trappi AI (asistente)', 'El asistente de la app y la web. El modelo se configura en Render (AI_PROVIDER, AI_BASE_URL, AI_MODEL); acá se prende, se apaga y se limita el uso.'),
    'pos': ('Caja (punto de venta)', 'El programa Trappi Caja para Windows: los locales cobran en el mostrador, imprimen el ticket y el cliente suma Puntos Trappi con un QR. '
            'Lo que se cobra por usarla (hoy nada) se suma a la liquidación del local. Cada comercio puede tener lo suyo en su ficha.'),
    'merchant_ai': ('IA para comercios', 'Recomendaciones para cada local calculadas con SUS datos (qué se vende, horas pico, combos, fotos que faltan) y '
                    'textos escritos con IA (descripciones de productos). Las fotos se mejoran solas al subirlas. Todo lo controla el backend: la IA sugiere, el local decide.'),
    'loyalty': ('Puntos Trappi (fidelización)', 'Los clientes con cuenta suman puntos con cada pedido entregado y los canjean como descuento en el próximo. '
                'El descuento lo reparten Trappi y el comercio según el porcentaje que elijas (el comercio lo ve descontado en su liquidación). Arranca apagado.'),
    'retention': ('Retención (que el cliente vuelva)', 'Recordatorios para volver a pedir y descuentos de Trappi con límites de costo. '
                  'Los recordatorios por email o notificación solo les llegan a los clientes que aceptaron recibir novedades. Todo arranca apagado.'),
    'clients': ('Clientes y datos legales', 'Cuentas de clientes (entran con un código por email) y los datos del titular de Trappi que se muestran en los Términos y la Política de Privacidad.'),
    'rides': ('Trappi Viajes (autos y motos)', 'Módulo para pedir viajes a empresas de remises, taxis y motos habilitadas, con su propia flota y sus tarifas. '
              'Trappi les cobra un abono mensual por plan (sin comisión por viaje). Las empresas se dan de alta en Viajes → Empresas. Arranca apagado.'),
    'whatsapp': ('WhatsApp con agente', 'Cuánto le cobra Trappi a cada local por cada mensaje que sale por su WhatsApp (en pesos, se descuenta en su liquidación). '
                 'Cuando el número está en la cuenta de Trappi, Trappi le paga a Meta en dólares; el local solo ve este cargo. Cada local puede tener el suyo.'),
    'site': ('Web institucional', 'La página "Conocé Trappi" (/nosotros): quiénes son, zonas, y cómo se suman locales, repartidores y empresas de transporte. La tienda sigue igual.'),
    'finance': ('Finanzas', 'Lo que cuesta mantener Trappi por mes. Se carga desde el tablero financiero.'),
    'commercial': ('Configuración comercial', 'Planes de Trappi y cómo te contactan los comercios que se quieren sumar. Los comercios se dan de alta solo desde el panel, después de hablar por WhatsApp.'),
}

# que secciones muestra cada pagina de configuracion
GENERAL_SECTIONS = ('site', 'apps', 'ai', 'merchant_ai', 'pos', 'whatsapp', 'rides', 'loyalty', 'retention', 'clients', 'couriers', 'maps', 'commercial', 'payments')
LOGISTICS_SECTIONS = ('fleet', 'operating', 'payouts', 'demand', 'cash')
COMMISSION_SECTIONS = ('commissions',)

PLAY_STORE_URL = 'https://play.google.com/store/apps/details?id=ar.trappi.app'
MAINTENANCE = 'Estamos actualizando Trappi. Volvé en unos minutos 🙌'

OPTIONS = [
    # --- apps ---
    Option('web_enabled', 'bool', True, 'Tienda web activa', 'Apagada, la web muestra el mensaje de mantenimiento (el panel /admin sigue andando).', 'apps'),
    Option('web_message', 'str', MAINTENANCE, 'Mensaje de la web apagada', section='apps'),
    Option('orders_enabled', 'bool', True, 'Recibir pedidos', 'Apagado, nadie puede hacer pedidos (ni por la web ni por la app), pero se puede navegar.', 'apps'),
    Option('orders_message', 'str', 'Por un momento no estamos tomando pedidos. Volvé a intentar en unos minutos.', 'Mensaje de pedidos pausados', section='apps'),
    Option('app_clientes_enabled', 'bool', True, 'App de clientes activa', 'Apagada, la app muestra el mensaje de mantenimiento.', 'apps'),
    Option('app_clientes_message', 'str', MAINTENANCE, 'Mensaje de la app de clientes apagada', section='apps'),
    Option('app_clientes_min_version', 'version', '1.0.0', 'Versión mínima de la app de clientes', 'Las versiones anteriores tienen que actualizar para seguir usándola (ej: 1.2.0).', 'apps'),
    Option('fixed_monthly_cost', 'float', 0.0, 'Costo fijo mensual de la plataforma ($)',
           'Servidor, base de datos, dominio y servicios. El tablero financiero lo resta del resultado y calcula cuántos pedidos hacen falta para no perder.',
           'finance', min=0, max=1_000_000_000),
    Option('market_enabled', 'bool', True, 'Trappi Market activo en la app',
           'Apagado, la tarjeta de Trappi Market desaparece del inicio (el local y su comandera siguen igual). Sirve para cortar el Market sin borrar el slug.', 'apps'),
    Option('market_store_slug', 'str', '', 'Trappi Market: el local de Trappi',
           'El slug del local propio de Trappi (por ejemplo "trappi-market"). Sale arriba de todo en el inicio de la app, con su diseño noche y lima. Vacío: sin Market.', 'apps'),
    Option('gtm_id', 'str', 'GTM-WFM2D3XP', 'Google Tag Manager de la web',
           'El ID del contenedor (GTM-XXXXXXX). Se carga solo en la web pública (no en el panel ni en la app). Vacío: sin Tag Manager.', 'apps'),
    Option('tiendas_enabled', 'bool', True, 'Sección Tiendas en la app',
           'Junta los comercios que no son comida (ferretería, librería, regalos, mascotas, celulares, vivero, ropa) en su propia sección del inicio.', 'apps'),
    Option('app_clientes_latest_version', 'version', '', 'Última versión publicada de la app de clientes',
           'Las versiones anteriores ven un aviso que se puede cerrar: "Hay una versión nueva" con el botón Actualizar (no bloquea). '
           'Cargala recién cuando Google Play ya la tenga publicada. Vacío: sin aviso.', 'apps'),
    Option('app_clientes_update_message', 'str', 'Tiene mejoras para pedir y pagar más rápido.', 'Texto del aviso de versión nueva', section='apps'),
    Option('app_clientes_download_url', 'url', PLAY_STORE_URL, 'Link de descarga de la app de clientes', 'Google Play (el cartel "Descargá Trappi" de la web en Android y el botón "Actualizar" de la app).', 'apps'),
    # publicidad de la app en los tickets (pedido hecho por la web y venta en Trappi Caja)
    Option('ticket_app_promo', 'bool', True, 'Publicidad de la app en los tickets',
           'Al final del ticket: "¡Ya estamos en Google Play!" con un QR. En los pedidos hechos desde la app no sale (ya la tienen).', 'apps'),
    Option('ticket_app_url', 'url', PLAY_STORE_URL, 'Link del QR del ticket', 'Trappi en Google Play.', 'apps'),
    Option('ticket_app_title', 'str', '¡YA ESTAMOS EN GOOGLE PLAY!', 'Título en el ticket de los pedidos online', section='apps'),
    Option('ticket_app_text', 'text', 'Bajate la app Trappi y pedí más rápido: Puntos Trappi y seguimiento en vivo.', 'Texto en el ticket de los pedidos online', section='apps'),
    Option('ticket_app_pos_title', 'str', '¡PEDÍ DESDE TU CASA!', 'Título en el ticket de Trappi Caja', section='apps'),
    Option('ticket_app_pos_text', 'text', 'Ahora {local} está en la app Trappi. Bajala de Google Play:', 'Texto en el ticket de Trappi Caja',
           '{local} se reemplaza por el nombre del comercio.', 'apps'),
    Option('app_repartidor_enabled', 'bool', True, 'App de repartidores activa', 'Apagada, los repartidores quedan desconectados y no reciben viajes (los locales asignan a mano).', 'apps'),
    Option('app_repartidor_message', 'str', 'Estamos actualizando la app de repartidores. Volvé en unos minutos.', 'Mensaje de la app de repartidores apagada', section='apps'),
    Option('app_repartidor_min_version', 'version', '1.0.0', 'Versión mínima de la app de repartidores', section='apps'),
    Option('app_repartidor_download_url', 'url', GITHUB_APK + 'trappi-repartidor.apk', 'Link de descarga de la app de repartidores', section='apps'),
    # --- Trappi AI ---
    Option('pos_enabled', 'bool', False, 'Caja activa', 'Los locales ven "Caja (punto de venta)" en su panel, con la descarga del programa y sus cajeros.', 'pos'),
    Option('pos_plans', 'choice', 'all', 'Para qué planes', section='pos',
           choices={'all': 'Todos los planes', 'comercio': 'Solo Trappi Comercio', 'delivery': 'Solo Trappi Delivery'}),
    Option('pos_points', 'bool', True, 'Puntos Trappi en las ventas del mostrador', 'Cada venta trae un QR para que el cliente sume puntos (necesita los Puntos Trappi prendidos). '
           'Usa la misma regla de puntos; el descuento cuando se canjean lo pone el local.', 'pos'),
    Option('pos_qr_days', 'int', 7, 'El QR de puntos vence a los (días)', 'Un solo uso, por una sola cuenta.', 'pos', min=1, max=90),
    Option('pos_daily_points_cap', 'int', 5000, 'Tope de puntos por local por día', 'Para que nadie se regale puntos con ventas inventadas. 0 = sin tope.', 'pos', min=0, max=10_000_000),
    Option('pos_points_pay', 'bool', True, 'Pagar con Puntos Trappi en el mostrador',
           'El cliente escanea el QR del mostrador y usa sus puntos como descuento (con el mismo mínimo y tope % que en los pedidos).', 'pos'),
    Option('pos_points_trappi_percent', 'int', 0, 'Parte del descuento por puntos en el mostrador que pone Trappi (%)',
           '0 = lo pone todo el comercio. Lo que ponga Trappi se le acredita al local en la liquidación ("Puntos en el mostrador").', 'pos', min=0, max=100),
    Option('pos_commission_percent', 'float', 0.0, 'Comisión de Trappi por venta en la caja (%)', '0 = gratis. Se suma a la liquidación del local como "Comisión caja".', 'pos', min=0, max=50),
    Option('table_commission_percent', 'float', 3.0, 'Comisión de Trappi por pedido desde la mesa (QR) (%)', 'Más baja que la de la app: al cliente lo trajo el local. Se cobra sobre los productos. Cada local puede tener la suya (Caja → condiciones).', 'pos', min=0, max=50),
    Option('wa_message_price', 'float', 0.0, 'Cargo por mensaje de WhatsApp ($)',
           '0 = gratis. Cuenta cada mensaje que sale por el WhatsApp del local (agente, dueño o avisos del pedido). Se suma por día en la liquidación como "WhatsApp".',
           'whatsapp', min=0, max=100_000),
    Option('pos_monthly_fee', 'float', 0.0, 'Abono mensual por usar la caja ($)', '0 = gratis. Se carga una vez por mes, con la primera venta del mes.', 'pos', min=0, max=10_000_000),
    Option('pos_download_url', 'url', 'https://github.com/pacomente/PidoMix/releases/download/caja-windows/trappi-caja-setup.exe', 'Link de descarga de Trappi Caja (Windows)', section='pos'),
    # --- Trappi Viajes ---
    Option('errands_enabled', 'bool', False, 'Mandados activo', 'Prendido, la app de clientes muestra "Mandados": mandar algo de una dirección a otra con la flota de Trappi (donde haya zonas de la flota).', 'apps'),
    Option('rides_enabled', 'bool', False, 'Viajes activo', 'Prendido, la app de clientes muestra el módulo "Viajes" (si en su ciudad hay alguna empresa aprobada).', 'rides'),
    Option('rides_offer_seconds', 'int', 20, 'Segundos para aceptar un viaje', 'Después se le ofrece al siguiente conductor de la empresa, del más cercano al más lejano.', 'rides', min=8, max=90),
    Option('rides_search_minutes', 'int', 5, 'Minutos buscando conductor', 'Si ningún conductor de la empresa acepta en ese tiempo, el viaje queda "sin conductor" y se le avisa al pasajero.', 'rides', min=1, max=30),
    Option('rides_wait_free_minutes', 'int', 3, 'Minutos de espera gratis en la puerta', 'Después se cobra el "minuto de espera" de la tarifa de la empresa.', 'rides', min=0, max=30),
    Option('rides_max_km', 'int', 60, 'Distancia máxima de un viaje (km)', section='rides', min=1, max=500),
    Option('rides_cap_inicial', 'int', 5, 'Plan Flota Inicial: conductores', section='rides', min=1, max=1000),
    Option('rides_cap_pro', 'int', 20, 'Plan Flota Pro: conductores', section='rides', min=1, max=1000),
    Option('rides_fee_inicial', 'float', 0.0, 'Plan Flota Inicial: abono mensual ($)', '0 = a definir. Cada empresa puede tener el suyo en su ficha.', 'rides', min=0, max=100_000_000),
    Option('rides_fee_pro', 'float', 0.0, 'Plan Flota Pro: abono mensual ($)', section='rides', min=0, max=100_000_000),
    Option('rides_fee_plus', 'float', 0.0, 'Plan Flota Plus: abono mensual ($)', 'Más de los conductores del plan Pro.', 'rides', min=0, max=100_000_000),
    Option('rides_fee_extra_driver', 'float', 0.0, 'Plan Flota Plus: por cada conductor extra ($)', 'Por encima de los conductores del plan Pro.', 'rides', min=0, max=100_000_000),
    Option('merchant_ai_enabled', 'bool', False, 'IA para comercios activa', 'Prendido, cada local ve "IA del local" en su panel: recomendaciones con sus datos y el botón "Escribir con IA". '
           'Los textos con IA usan el modelo de Render (AI_PROVIDER); sin modelo, se escriben con plantillas.', 'merchant_ai'),
    Option('photo_enhance', 'bool', True, 'Mejorar las fotos al subirlas', 'Color, luz y nitidez automáticos (Cloudinary), y se guardan livianas.', 'merchant_ai'),
    Option('photo_white_bg', 'bool', False, 'Fondo blanco automático en fotos de productos',
           'Le saca el fondo a la foto (IA de Cloudinary) y la deja centrada sobre blanco. Usa la función "Background Removal" de tu cuenta de Cloudinary: '
           'si tu plan no la tiene, la foto se guarda igual pero sin cambiar el fondo.', 'merchant_ai'),
    Option('ai_enabled', 'bool', True, 'Asistente activo', 'Apagado, el botón del asistente desaparece de la app y la web. Solo funciona si el modelo está configurado en Render.', 'ai'),
    Option('ai_messages_per_hour', 'int', 30, 'Mensajes por hora por cliente', 'Frena el abuso y controla el costo si el modelo es pago.', 'ai', min=1, max=1000),
    Option('ai_welcome', 'str', '¡Hola! Soy Trappi AI. Contame qué tenés ganas de pedir y te ayudo a encontrarlo en los comercios de tu zona.',
           'Mensaje de bienvenida', section='ai'),
    # --- puntos ---
    Option('loyalty_enabled', 'bool', False, 'Puntos activos', 'Prendido, los clientes con cuenta ganan puntos al recibir su pedido y los pueden usar en el checkout. '
           'Si lo apagás, los puntos ya ganados se guardan pero no se pueden usar ni sumar.', 'loyalty'),
    Option('loyalty_pesos_per_point', 'float', 100.0, 'Pesos de productos para ganar 1 punto', 'Ej: 100 = un pedido de $10.000 en productos suma 100 puntos (el envío no suma).', 'loyalty', min=1, max=1_000_000),
    Option('loyalty_point_value', 'float', 1.0, 'Cuánto vale 1 punto al canjearlo ($)', 'Ej: 1 = 500 puntos son $500 de descuento.', 'loyalty', min=0.01, max=1000),
    Option('loyalty_min_redeem', 'int', 500, 'Puntos mínimos para canjear', section='loyalty', min=1, max=1_000_000),
    Option('loyalty_max_percent', 'int', 10, 'Máximo de la compra que se puede pagar con puntos (%)',
           'Sobre los productos, en los pedidos y en el mostrador. Ej: 10 = en una compra de $20.000 se descuentan hasta $2.000.', 'loyalty', min=1, max=100),
    Option('loyalty_trappi_funded', 'bool', False, 'Trappi paga los puntos (sale del bolsillo de Trappi)',
           'Prendido, Trappi pone el 100 % del descuento por puntos, en los pedidos y en el mostrador, y se lo acredita al local en la liquidación. '
           'El tope es el máximo % de arriba. Apagado, se reparte con el % de abajo y la parte de Trappi nunca supera lo que gana en ese pedido.', 'loyalty'),
    Option('loyalty_trappi_percent', 'int', 50, 'Parte del descuento que pone Trappi (%)',
           'El resto lo pone el comercio (se descuenta de su parte). 50 = mitad y mitad; 100 = todo Trappi; 0 = todo el comercio. '
           'Se guarda en cada pedido al hacerlo: si lo cambiás, los pedidos ya hechos no se tocan.', 'loyalty', min=0, max=100),
    # niveles de cliente: Bronce, Plata y Oro según los pedidos entregados en los últimos 12 meses
    Option('loyalty_tiers_enabled', 'bool', True, 'Niveles de cliente (Bronce, Plata y Oro)',
           'Según cuántos pedidos recibió en los últimos 12 meses. Plata y Oro suman más puntos por pedido y un regalo mayor en su cumpleaños. '
           'Funciona con los Puntos Trappi prendidos. Los puntos extra se canjean como cualquier punto (con el reparto Trappi/comercio de arriba).', 'loyalty'),
    Option('loyalty_tier_silver_orders', 'int', 5, 'Plata: pedidos recibidos en 12 meses', section='loyalty', min=1, max=1000),
    Option('loyalty_tier_gold_orders', 'int', 15, 'Oro: pedidos recibidos en 12 meses', section='loyalty', min=2, max=5000),
    Option('loyalty_tier_silver_bonus', 'int', 25, 'Plata: puntos extra por pedido (%)', 'Ej: 25 = un pedido que da 100 puntos le da 125.', 'loyalty', min=0, max=300),
    Option('loyalty_tier_gold_bonus', 'int', 50, 'Oro: puntos extra por pedido (%)', section='loyalty', min=0, max=300),
    Option('loyalty_birthday_points', 'int', 300, 'Regalo de cumpleaños (puntos, nivel Bronce)',
           'Se acredita una vez por año en el mes de su cumpleaños (con el extra de su nivel). 0 = sin regalo. '
           'Para que no se pueda hacer trampa, el cumpleaños se carga una sola vez y el regalo llega si lo cargó hace más de 30 días.', 'loyalty', min=0, max=100_000),
    Option('loyalty_expiry_months', 'int', 12, 'Los puntos vencen a los (meses)', '0 = no vencen.', 'loyalty', min=0, max=120),
    Option('loyalty_expiry_reminder_days', 'int', 7, 'Avisar los puntos por vencer (días antes)',
           'Notificación al celular del cliente: "Tus puntos vencen el …". Una sola vez por vencimiento. 0 = no avisar.', 'loyalty', min=0, max=60),
    Option('referral_enabled', 'bool', False, 'Invitá a un amigo',
           'Cada cliente tiene un link propio en Mi cuenta. Cuando un amigo crea su cuenta desde ese link y recibe su primer pedido, los dos ganan puntos. '
           'Necesita los puntos prendidos. Solo cuentas nuevas.', 'loyalty'),
    Option('referral_points_inviter', 'int', 500, 'Puntos para el que invita', section='loyalty', min=0, max=1_000_000),
    Option('referral_points_friend', 'int', 500, 'Puntos para el amigo', section='loyalty', min=0, max=1_000_000),
    Option('referral_min_order', 'float', 5000.0, 'Pedido mínimo del amigo para que cuente ($ en productos)', section='loyalty', min=0, max=100_000_000),
    Option('referral_monthly_cap', 'int', 10, 'Máximo de amigos premiados por mes para cada cliente que invita',
           'Pasado el tope, el amigo igual recibe sus puntos; el que invita no. Frena el abuso con cuentas inventadas.', 'loyalty', min=0, max=1000),
    # --- retencion ---
    Option('retention_reminders', 'bool', False, 'Recordatorio "¿Querés pedir de nuevo?"',
           'Muestra en el inicio de la web y la app qué pidió y dónde, y se lo manda por email o notificación a quien aceptó novedades.', 'retention'),
    Option('retention_reminder_days', 'int', 7, 'Recordar a los (días sin pedir)', section='retention', min=1, max=180),
    Option('retention_send_every_days', 'int', 14, 'Como mucho un recordatorio por cliente cada (días)', 'Para no cansar: aunque siga sin pedir, no se le vuelve a escribir antes.', 'retention', min=1, max=365),
    Option('retention_vouchers', 'bool', False, 'Descuentos para volver', 'Le da al cliente un descuento de Trappi para su próximo pedido, dentro del presupuesto.', 'retention'),
    Option('retention_voucher_amount', 'float', 2000.0, 'Monto del descuento ($)', section='retention', min=1, max=1_000_000),
    Option('retention_voucher_min_order', 'float', 8000.0, 'Pedido mínimo para usarlo ($, en productos)', section='retention', min=0, max=10_000_000),
    Option('retention_voucher_days', 'int', 14, 'Vence a los (días)', section='retention', min=1, max=180),
    Option('retention_after_first', 'bool', True, 'Dárselo después del primer pedido', 'Para que el que probó una vez, vuelva.', 'retention'),
    Option('retention_after_inactive_days', 'int', 30, 'Dárselo también si lleva (días) sin pedir', '0 = no.', 'retention', min=0, max=365),
    Option('retention_voucher_every_days', 'int', 60, 'Como mucho un descuento por cliente cada (días)', section='retention', min=1, max=730),
    Option('retention_monthly_budget', 'float', 50000.0, 'Presupuesto por mes ($)',
           'Lo máximo que Trappi compromete en descuentos por mes (los entregados y sin vencer). Al llegar, no se dan más hasta el mes siguiente.', 'retention', min=0, max=100_000_000),
    # --- clientes y datos legales ---
    Option('customer_login_required', 'bool', True, 'Pedir cuenta para hacer pedidos',
           'Prendido, para pedir (web y app) hay que entrar con un código por email. Solo se aplica si el envío de emails (EMAIL_PROVIDER, EMAIL_API_KEY, EMAIL_FROM) está configurado en Render.', 'clients'),
    Option('legal_name', 'str', '', 'Titular (razón social o nombre y apellido)', 'Quién es responsable de Trappi y de la base de datos de clientes.', 'clients'),
    Option('legal_cuit', 'str', '', 'CUIT del titular', section='clients'),
    Option('legal_address', 'str', '', 'Domicilio legal', 'Calle, número, ciudad y provincia.', 'clients'),
    Option('legal_email', 'str', '', 'Email para consultas legales y de datos personales', 'Ahí te piden acceso, corrección o baja de sus datos.', 'clients'),
    Option('legal_jurisdiction', 'str', '', 'Ciudad de los tribunales (si no es la del domicilio legal)', 'Ej: Bahía Blanca, provincia de Buenos Aires.', 'clients'),
    # --- repartidores ---
    Option('dispatch_auto', 'bool', True, 'Ofrecer los viajes automáticamente', 'Apagado, ningún viaje se ofrece solo: cada local los asigna desde comandas.', 'couriers'),
    Option('arrive_radius_m', 'int', 200, 'Distancia para marcar "Llegué" (metros)', 'El cadete solo puede avisar que llegó si el GPS lo ubica a esta distancia de la entrega.', 'couriers', min=30, max=2000),
    Option('noshow_wait_minutes', 'int', 5, 'Minutos de espera en la puerta', 'Después de marcar "Llegué", si el cliente no aparece en este tiempo, el cadete puede cancelar el pedido con una foto de prueba. Se le avisa al local y al cliente.', 'couriers', min=1, max=30),
    Option('delivery_photo_required', 'bool', False, 'Foto obligatoria al entregar', 'Prendido, el cadete tiene que sacar una foto de la entrega antes de marcarla.', 'couriers'),
    Option('order_chat_enabled', 'bool', True, 'Chat del pedido', 'El cadete chatea (con fotos) con el cliente y con el local mientras lleva el pedido, sin pasarse los teléfonos.', 'couriers'),
    Option('photo_retention_days', 'int', 60, 'Días que se guardan las fotos de los pedidos', 'Fotos de prueba y del chat. Después se borran solas.', 'couriers', min=7, max=365),
    Option('dispatch_offer_seconds', 'int', 35, 'Segundos para aceptar una oferta', section='couriers', min=10, max=120),
    Option('dispatch_radius_km', 'float', 8.0, 'Radio máximo desde el local (km)', 'Repartidores más lejos no reciben la oferta.', 'couriers', min=0.5, max=50),
    Option('dispatch_batch', 'bool', False, 'Varios pedidos a la vez', 'Al repartidor que va a retirar a un local se le puede ofrecer otro pedido del mismo local con entrega cerca. Se suma antes de retirar: retira todos juntos y los entrega en el orden en que los aceptó.', 'couriers'),
    Option('dispatch_batch_max', 'int', 2, 'Máximo de pedidos por viaje', section='couriers', min=2, max=3),
    Option('dispatch_batch_km', 'float', 1.5, 'Distancia máxima entre las entregas de un mismo viaje (km)', 'En línea recta entre las direcciones de los clientes.', 'couriers', min=0.2, max=10),
    Option('dispatch_reoffer_minutes', 'int', 3, 'Volver a ofrecer a quien no respondió después de (minutos)', section='couriers', min=0, max=120),
    Option('dispatch_location_minutes', 'int', 5, 'Ubicación válida durante (minutos)', 'Si la app del repartidor no reporta su ubicación en este tiempo, deja de recibir ofertas.', 'couriers', min=1, max=60),
    Option('courier_pulse_seconds', 'int', 4, 'Cada cuántos segundos la app manda la ubicación', 'Menos segundos = ofertas más rápidas, pero más batería y datos.', 'couriers', min=3, max=30),
    Option('delivery_pin_required', 'bool', True, 'Pedir el PIN de entrega', 'El cliente recibe un PIN de 4 números con su pedido y el repartidor lo tiene que cargar para marcarlo entregado.', 'couriers'),
    Option('courier_pay_mode', 'choice', 'shipping', 'Cuánto gana el repartidor por viaje', section='couriers',
           choices={'shipping': 'El costo de envío completo', 'percent': 'Un porcentaje del costo de envío', 'fixed': 'Un monto fijo por viaje',
                    'formula': 'Fórmula de la flota (base + km + entrega + bonos; ver Logística → Configuración)'}),
    Option('courier_pay_value', 'float', 100.0, 'Porcentaje o monto', 'Con "porcentaje": ej. 80 (= 80 % del envío). Con "monto fijo": ej. 1500.', 'couriers', min=0, max=1_000_000),
    # --- mapas ---
    Option('driver_map_style', 'choice', 'liberty', 'Mapa de la app de repartidores', section='maps', choices={k: v[0] for k, v in MAP_STYLES.items()}),
    Option('driver_map_style_url', 'url', '', 'URL del estilo (si elegiste "Otro proveedor")', 'Ej: un estilo de MapTiler o Stadia con tu clave: https://api.maptiler.com/maps/streets-v2/style.json?key=…', 'maps'),
    Option('driver_map_style_night_url', 'url', '', 'Mapa de noche de la app de repartidores (opcional)', 'URL de un estilo MapLibre oscuro. Se usa cuando el repartidor tiene el modo oscuro; vacío: el mismo mapa de día.', 'maps'),
    Option('web_tiles_url', 'url', 'https://tile.openstreetmap.org/{z}/{x}/{y}.png', 'Mosaicos del mapa de la web', 'Plantilla {z}/{x}/{y} (Leaflet). Con mucho tráfico conviene un proveedor con plan propio.', 'maps'),
    Option('web_tiles_attribution', 'str', '&copy; OpenStreetMap', 'Atribución del mapa de la web', section='maps'),
    Option('geocoder_url', 'url', 'https://nominatim.openstreetmap.org/', 'Buscador de direcciones (Nominatim)', 'URL base de un servidor compatible con Nominatim (/search y /reverse).', 'maps'),
    # --- contacto ---
    # --- flota y cobertura ---
    Option('fleet_active', 'bool', True, 'Flota Trappi activa', 'Apagada, ningún comercio puede elegir "Entrega Trappi" (los que la usan pasan a la regla de fuera de cobertura).', 'fleet'),
    Option('fleet_start_time', 'str', '', 'La flota trabaja desde (HH:MM)', 'Vacío = todo el día. Además, cada zona tiene sus días y horarios.', 'fleet'),
    Option('fleet_end_time', 'str', '', 'La flota trabaja hasta (HH:MM)', section='fleet'),
    Option('out_of_coverage_policy', 'choice', 'pickup', 'Si la dirección está fuera de cobertura de la flota', section='fleet',
           choices={'pickup': 'Ofrecer solo retiro en el local', 'merchant': 'Permitir que entregue el propio comercio (con su envío)', 'reject': 'No permitir el pedido con envío'}),
    Option('delivery_fee_payer', 'choice', 'CUSTOMER', 'Quién paga el envío de la flota (por defecto)', 'Cada comercio puede tener otra regla en su ficha.', 'fleet',
           choices={'CUSTOMER': 'El cliente', 'MERCHANT': 'El comercio (envío gratis para el cliente)', 'TRAPPI': 'Trappi (envío bonificado)', 'SHARED': 'Compartido cliente / comercio'}),
    Option('fee_share_mode', 'choice', 'percent', 'Compartido: cómo se divide', section='fleet', choices={'percent': 'El cliente paga un % del envío', 'amount': 'El cliente paga un monto fijo (el resto, el comercio)'}),
    Option('fee_share_value', 'float', 50.0, 'Compartido: % o monto que paga el cliente', section='fleet', min=0, max=1_000_000),
    Option('routing_fallback', 'choice', 'estimate', 'Si el servicio de rutas no responde', section='fleet',
           choices={'estimate': 'Estimar la distancia (línea recta × factor) y marcarla como estimada', 'reject': 'No ofrecer la flota hasta que vuelva'}),
    Option('routing_detour_factor', 'float', 1.35, 'Factor para estimar la ruta desde la línea recta', 'Solo si el servicio de rutas falla. Ej: 1,35 = la ruta es 35 % más larga que la línea recta.', 'fleet', min=1, max=3),
    Option('fleet_extra_minutes', 'int', 10, 'Minutos extra en la demora estimada de la flota', 'Demora = preparación del local + viaje por ruta + estos minutos.', 'fleet', min=0, max=120),
    # --- costo operativo ---
    Option('operating_cost_per_km', 'float', 0.0, 'Costo operativo estimado por km ($)', 'Sobre el recorrido operativo (cadete → local → cliente).', 'operating', min=0, max=1_000_000),
    Option('operating_cost_min', 'float', 0.0, 'Costo operativo mínimo por viaje ($)', section='operating', min=0, max=1_000_000),
    # --- pago a repartidores ---
    Option('payout_base', 'float', 0.0, 'Pago base por viaje ($)', section='payouts', min=0, max=1_000_000),
    Option('payout_per_km', 'float', 0.0, 'Pago por km ($)', 'Sobre los km facturados local → cliente.', 'payouts', min=0, max=1_000_000),
    Option('payout_per_delivery', 'float', 0.0, 'Pago por entrega ($)', section='payouts', min=0, max=1_000_000),
    Option('payout_night_start', 'str', '', 'Tarifa nocturna desde (HH:MM)', 'Vacío = sin tarifa nocturna.', 'payouts'),
    Option('payout_night_end', 'str', '', 'Tarifa nocturna hasta (HH:MM)', section='payouts'),
    Option('payout_night_bonus', 'float', 0.0, 'Bono nocturno por viaje ($)', section='payouts', min=0, max=1_000_000),
    Option('payout_high_demand', 'bool', False, 'Alta demanda (activar a mano)', 'Prendido, cada viaje suma el bono de alta demanda.', 'payouts'),
    Option('payout_high_demand_bonus', 'float', 0.0, 'Bono de alta demanda por viaje ($)', section='payouts', min=0, max=1_000_000),
    Option('payout_long_km', 'float', 0.0, 'Adicional por viaje largo: desde (km)', '0 = sin adicional.', 'payouts', min=0, max=100),
    Option('payout_long_amount', 'float', 0.0, 'Adicional por viaje largo ($)', section='payouts', min=0, max=1_000_000),
    # --- demanda y multiplicador (solo flota de Trappi; el extra lo pone Trappi) ---
    Option('surge_enabled', 'bool', False, 'Multiplicador por demanda', 'Prendido, con mucha demanda cada viaje de la flota paga más y la app muestra la zona en rojo.', 'demand'),
    Option('surge_mode', 'choice', 'auto', 'Cómo se calcula', section='demand',
           choices={'auto': 'Automático: según pedidos esperando y repartidores libres', 'manual': 'Fijo: el multiplicador de abajo, siempre que esté prendido'}),
    Option('surge_manual_multiplier', 'float', 1.2, 'Multiplicador fijo', 'Solo en modo fijo. Ej: 1,2 = paga 20 % más.', 'demand', min=1, max=3),
    Option('surge_min_orders', 'int', 3, 'Pedidos esperando para que cuente como demanda', 'Con menos pedidos esperando no se sube nada (evita picos por un solo pedido).', 'demand', min=1, max=100),
    Option('surge_high_ratio', 'float', 1.5, 'Demanda alta: pedidos por repartidor libre', 'Ej: 1,5 = hay 3 pedidos esperando y 2 repartidores libres.', 'demand', min=0.5, max=20),
    Option('surge_high_multiplier', 'float', 1.2, 'Demanda alta: multiplicador', section='demand', min=1, max=3),
    Option('surge_very_high_ratio', 'float', 3.0, 'Demanda muy alta: pedidos por repartidor libre', section='demand', min=0.5, max=50),
    Option('surge_very_high_multiplier', 'float', 1.5, 'Demanda muy alta: multiplicador', section='demand', min=1, max=3),
    Option('surge_max_multiplier', 'float', 2.0, 'Tope del multiplicador', 'Nunca se paga más que esto, aunque la configuración de arriba diga otra cosa.', 'demand', min=1, max=3),
    Option('surge_max_extra', 'float', 0.0, 'Tope del extra por viaje ($)', 'Lo máximo que suma el multiplicador en un viaje. 0 = sin tope en pesos (rige solo el tope del multiplicador).', 'demand', min=0, max=1_000_000),
    # --- efectivo ---
    Option('courier_cash_limit', 'float', 50000.0, 'Límite de efectivo por repartidor ($)', 'Efectivo cobrado sin rendir. Al llegar, deja de recibir pedidos en efectivo. Cada repartidor puede tener el suyo.', 'cash', min=0, max=100_000_000),
    Option('cash_block_allows_online', 'bool', True, 'Al llegar al límite puede seguir con pedidos pagados online', section='cash'),
    Option('fleet_cash_pay_store', 'bool', True, 'El cadete de la flota le paga al local al retirar (pedidos en efectivo)',
           'Como en las apps de delivery: el cadete de Trappi le paga al local en efectivo al retirar y después le cobra al cliente los productos más el envío.', 'cash'),
    Option('fleet_cash_store_amount', 'choice', 'products', 'Cuánto le paga el cadete al local', section='cash',
           choices={'products': 'El valor de los productos (la comisión queda en la liquidación del comercio)', 'net': 'Los productos menos la comisión de Trappi'}),
    Option('failed_delivery_pay_courier', 'bool', True, 'Si no se pudo entregar, el cadete cobra el viaje igual',
           'Cuando se cancela un pedido que el cadete de Trappi ya había retirado (por ejemplo, el cliente no atiende), se le paga el viaje.', 'cash'),
    Option('pickup_code_enabled', 'bool', True, 'Código de retiro', 'El cadete le muestra al local un código de 4 números que también sale en la comanda y en el ticket: el local entrega el pedido solo a quien tenga ese código.', 'cash'),
    # --- comisiones por plan ---
    Option('plan_comercio_commission', 'float', 0.0, 'Trappi Comercio: comisión (%)', section='commissions', min=0, max=100),
    Option('commission_comercio_fixed', 'float', 0.0, 'Trappi Comercio: comisión fija por venta ($)', section='commissions', min=0, max=1_000_000),
    Option('commission_comercio_min', 'float', 0.0, 'Trappi Comercio: comisión mínima ($)', section='commissions', min=0, max=1_000_000),
    Option('commission_comercio_max', 'float', 0.0, 'Trappi Comercio: comisión máxima ($, 0 = sin tope)', section='commissions', min=0, max=100_000_000),
    Option('commission_delivery_fixed', 'float', 0.0, 'Trappi Delivery: comisión fija por venta ($)', 'El % está en Configuración comercial.', 'commissions', min=0, max=1_000_000),
    Option('commission_delivery_min', 'float', 0.0, 'Trappi Delivery: comisión mínima ($)', section='commissions', min=0, max=1_000_000),
    Option('commission_delivery_max', 'float', 0.0, 'Trappi Delivery: comisión máxima ($, 0 = sin tope)', section='commissions', min=0, max=100_000_000),
    # --- pagos online ---
    Option('mp_enabled', 'bool', True, 'Ofrecer pago con Mercado Pago', 'Solo aparece en los comercios que conectaron su cuenta y si las credenciales están cargadas en el servidor.', 'payments'),
    Option('online_payment_minutes', 'int', 30, 'Minutos para pagar antes de que se cancele el pedido', section='payments', min=5, max=1440),
    # --- comercial (planes, alta de comercios) ---
    Option('platform_whatsapp', 'str', '', 'WhatsApp de contacto comercial', 'Abre el botón "Sumá tu comercio" de la web y "Solicitar cambio de plan" del panel de cada local (sin espacios ni +, ej: 5492911234567). También es el contacto de soporte de las apps.', 'commercial'),
    Option('commercial_message', 'str', 'Hola, quiero sumar mi comercio a Trappi. Me gustaría conocer los planes y cómo comenzar.', 'Mensaje predefinido de WhatsApp', 'El texto que ya aparece escrito al abrir WhatsApp desde la web.', 'commercial'),
    Option('new_stores_open', 'bool', True, 'Recibir nuevos comercios', 'Apagado, la web muestra que por ahora no estamos sumando comercios y el botón de WhatsApp no aparece.', 'commercial'),
    Option('stores_self_signup', 'bool', True, 'Los comercios se dan de alta solos', 'Prendido, en /sumate el comercio crea su contraseña y en el momento se le arma el local (oculto) para que cargue su menú; vos lo aprobás en Solicitudes y recién ahí se publica. Solo en ciudades donde ya está Trappi.', 'commercial'),
    # --- web institucional (/nosotros) ---
    Option('site_tagline', 'str', 'El delivery de tu ciudad, hecho por gente de tu ciudad.', 'Frase principal', 'El título grande de la portada de /nosotros.', 'site'),
    Option('site_about', 'str', 'Trappi nació para que los locales de la ciudad vendan más sin regalar su ganancia, y para que pedir sea fácil, rápido y justo para todos: el cliente, el local y el repartidor.', 'Quiénes somos', 'El texto de la sección "Nosotros".', 'site'),
    Option('site_email', 'str', '', 'Email de contacto', 'Se muestra en "Nosotros". Vacío: no se muestra.', 'site'),
    Option('site_instagram', 'str', '', 'Instagram (sin @)', section='site'),
    Option('site_show_stats', 'bool', False, 'Mostrar los números (locales, ciudades, pedidos)', 'Se calculan solos de la base. Prendelo cuando los números ya luzcan bien.', 'site'),
    Option('site_couriers_open', 'bool', True, 'Recibir postulaciones de repartidores', 'Apagado, la página de repartidores dice que por ahora no estamos sumando.', 'site'),
    Option('site_fleets_open', 'bool', True, 'Recibir empresas de transporte', 'Apagado, la página de empresas dice que por ahora no estamos sumando.', 'site'),
    Option('signup_nudges', 'bool', True, 'Recordarles a los locales que terminen de armarse', 'A los locales que se dieron de alta solos y todavía no avisaron que están listos: un mail al día, a los 3 y a los 7 días con lo que les falta (y una notificación en su panel si la activaron).', 'commercial'),
    Option('plan_comercio_price', 'float', 10000.0, 'Abono mensual del plan Trappi Comercio ($)', '0 % de comisión y cadetes propios. Es el valor que se propone al dar de alta; cada comercio puede tener el suyo.', 'commercial', min=0, max=100_000_000),
    Option('plan_delivery_commission', 'float', 15.0, 'Comisión del plan Trappi Delivery (%)', 'Sin abono y con la flota de Trappi. Se cobra sobre los productos (sin el envío). Es la comisión que se propone al dar de alta; cada comercio puede tener la suya.', 'commercial', min=0, max=100),
]
BY_KEY = {o.key: o for o in OPTIONS}
# lo que cada ciudad puede tener distinto (vacio: el valor general). Se guarda como "city.<id>.<clave>".
CITY_KEYS = tuple(o.key for o in OPTIONS if o.section in LOGISTICS_SECTIONS) + (
    'courier_pay_mode', 'courier_pay_value', 'dispatch_radius_km', 'plan_delivery_commission', 'plan_comercio_price')
CITY_PREFIX = 'city.'

_cache: dict = {'at': 0.0, 'values': None, 'cities': {}}
_lock = threading.Lock()
CACHE_SECONDS = 5


def _parse(opt: Option, raw):
    """Valor guardado (texto) -> tipo de la opcion. Ante cualquier cosa rara, el valor por defecto."""
    if raw is None or (raw == '' and opt.kind in ('str', 'url') and opt.default):
        return opt.default
    try:
        if opt.kind == 'bool':
            return str(raw).lower() in ('1', 'true', 'on', 'si', 'sí')
        if opt.kind in ('int', 'float'):
            num = parse_number(str(raw))  # formato argentino: "1.000" es mil, "3,5" es tres y medio
            if num is None:
                return opt.default
            if opt.min is not None: num = max(opt.min, num)
            if opt.max is not None: num = min(opt.max, num)
            return int(num) if opt.kind == 'int' else num
        if opt.kind == 'choice':
            return raw if raw in opt.choices else opt.default
        if opt.kind == 'version':
            return raw if re.fullmatch(r'\d+(\.\d+){0,2}', str(raw)) else opt.default
        return str(raw)
    except (TypeError, ValueError):
        return opt.default


def _load(db: Session) -> None:
    rows = dict(db.execute(select(Setting.key, Setting.value).where(Setting.key.in_(list(BY_KEY)))).all())
    values = {o.key: _parse(o, rows.get(o.key)) for o in OPTIONS}
    by_city: dict[int, dict] = {}
    for key, raw in db.execute(select(Setting.key, Setting.value).where(Setting.key.like(CITY_PREFIX + '%'))).all():
        try:
            _, cid, name = key.split('.', 2)
            if name in CITY_KEYS:
                by_city.setdefault(int(cid), {})[name] = _parse(BY_KEY[name], raw)
        except ValueError:
            continue
    with _lock:
        _cache.update(at=time.monotonic(), values=values, cities=by_city)


def get_all(db: Session) -> dict:
    """La configuracion general (sin lo propio de cada ciudad)."""
    with _lock:
        if _cache['values'] is not None and time.monotonic() - _cache['at'] < CACHE_SECONDS:
            return _cache['values']
    _load(db)
    return _cache['values']


def city_overrides(db: Session, city_id: int | None) -> dict:
    """Lo que la ciudad tiene distinto de la configuracion general."""
    get_all(db)
    return dict(_cache.get('cities', {}).get(city_id, {})) if city_id else {}


def for_city(db: Session, city_id: int | None) -> dict:
    """Configuracion que rige en una ciudad: la general con lo propio de la ciudad encima."""
    base = get_all(db)
    own = city_overrides(db, city_id)
    return {**base, **own} if own else base


def save_city(db: Session, city_id: int, form: dict) -> dict:
    """Guarda lo propio de una ciudad. Por cada clave: inherit_<clave> marcado = usa la general (se borra).
    Devuelve {clave: (antes, despues)} para la auditoria. Hace commit."""
    before = for_city(db, city_id)
    rows = {s.key: s for s in db.scalars(select(Setting).where(Setting.key.like(f'{CITY_PREFIX}{city_id}.%')))}
    for key in CITY_KEYS:
        opt, name = BY_KEY[key], f'{CITY_PREFIX}{city_id}.{key}'
        if form.get(f'inherit_{key}') in ('1', 'on', 'true'):
            if name in rows:
                db.delete(rows[name])
            continue
        if opt.kind == 'bool':
            value = '1' if form.get(key) in ('1', 'on', 'true') else '0'
        elif key in form and str(form[key]).strip() != '':
            value = str(_parse(opt, str(form[key]).strip()))
        else:
            continue
        if name in rows:
            rows[name].value = value
        else:
            db.add(Setting(key=name, value=value))
    db.commit()
    invalidate()
    after = for_city(db, city_id)
    return {k: (before[k], after[k]) for k in CITY_KEYS if before[k] != after[k]}


def get(db: Session, key: str):
    return get_all(db)[key]


def invalidate() -> None:
    with _lock:
        _cache.update(at=0.0, values=None)


def save(db: Session, form: dict, sections: set[str] | None = None) -> dict:
    """Guarda lo que vino del formulario (los checkbox apagados no vienen: se guardan como apagados). Hace commit.
    Con sections, solo toca las opciones de esas secciones (paginas que muestran una parte).
    Devuelve {clave: (antes, despues)} de lo que cambio, para la auditoria."""
    rows = {s.key: s for s in db.scalars(select(Setting).where(Setting.key.in_(list(BY_KEY))))}
    before = get_all(db)
    changed = {}
    for opt in OPTIONS:
        if sections is not None and opt.section not in sections:
            continue
        if opt.kind == 'bool':
            value = '1' if form.get(opt.key) in ('1', 'on', 'true') else '0'
        elif opt.key in form:
            value = str(form[opt.key]).strip()
            parsed = _parse(opt, value if value != '' else None)
            value = '' if value == '' and opt.kind in ('str', 'url') else str(parsed)
        else:
            continue
        if opt.key in rows:
            rows[opt.key].value = value
        else:
            db.add(Setting(key=opt.key, value=value))
        new_value = _parse(opt, value if value != '' else None)
        if new_value != before[opt.key]:
            changed[opt.key] = (before[opt.key], new_value)
    db.commit()
    invalidate()
    return changed


def map_style_night_url(values: dict) -> str | None:
    url = values['driver_map_style_night_url']
    return url if url.startswith('https://') else None


def map_style_url(values: dict) -> str:
    if values['driver_map_style'] == 'custom' and values['driver_map_style_url'].startswith('https://'):
        return values['driver_map_style_url']
    return MAP_STYLES.get(values['driver_map_style'], MAP_STYLES['liberty'])[1] or MAP_STYLES['liberty'][1]


def app_status(values: dict, app: str) -> dict:
    """Bloque que consultan las apps al abrir: si están activas, la versión mínima y de dónde bajar la nueva."""
    return {'enabled': values[f'app_{app}_enabled'], 'message': values[f'app_{app}_message'] or MAINTENANCE,
            'min_version': values[f'app_{app}_min_version'], 'download_url': values[f'app_{app}_download_url'],
            # aviso suave (se puede cerrar): solo la app de clientes lo tiene
            'latest_version': values.get(f'app_{app}_latest_version') or None, 'update_message': values.get(f'app_{app}_update_message') or None}


def courier_pay(values: dict, shipping) -> "Decimal":
    """Lo que gana el repartidor por un viaje, según la regla configurada."""
    from decimal import ROUND_HALF_UP, Decimal
    ship = Decimal(str(shipping or 0))
    mode, value = values['courier_pay_mode'], Decimal(str(values['courier_pay_value']))
    if mode == 'fixed':
        pay = value
    elif mode == 'percent':
        pay = ship * value / 100
    else:
        pay = ship
    return max(Decimal('0'), pay).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


_refreshing = threading.Event()


def _refresh_in_background() -> None:
    from ..db import SessionLocal
    try:
        with SessionLocal() as db:
            _load(db)
    except Exception:  # la base no responde: se sigue con lo último que había, se reintenta en la próxima
        pass
    finally:
        _refreshing.clear()


def current() -> dict:
    """Para plantillas y middlewares que no tienen una sesion a mano (usa la cache).

    Nunca espera a la base si ya hay una configuración guardada: devuelve la última y la refresca en otro hilo.
    Esto importa bajo mucha carga: el middleware de la web corre en el hilo principal del servidor y, si ahí se
    esperara una conexión libre mientras las conexiones esperan a ese mismo hilo para terminar, el servidor quedaba
    trabado para siempre ("conexión perdida" hasta reiniciarlo). Solo la primera vez (sin nada guardado) va a la base.
    """
    with _lock:
        values, fresh = _cache['values'], time.monotonic() - _cache['at'] < CACHE_SECONDS
    if values is not None:
        if not fresh and not _refreshing.is_set():
            _refreshing.set()
            threading.Thread(target=_refresh_in_background, daemon=True, name='config-refresh').start()
        return values
    from ..db import SessionLocal
    with SessionLocal() as db:
        return get_all(db)


def app_promo(db: Session, store_name: str = '', pos: bool = False) -> dict | None:
    """Lo que va al final del ticket para que bajen la app (None si está apagado). pos: el ticket de Trappi Caja."""
    cfg = get_all(db)
    if not cfg['ticket_app_promo'] or not cfg['ticket_app_url']:
        return None
    title = cfg['ticket_app_pos_title'] if pos else cfg['ticket_app_title']
    text = (cfg['ticket_app_pos_text'] if pos else cfg['ticket_app_text']).replace('{local}', store_name or 'este local')
    return {'title': title, 'text': text, 'url': cfg['ticket_app_url'],
            'iphone': 'Pedí también en trappi.com.ar' if pos else '¿Tenés iPhone? Pedí en trappi.com.ar'}


def gtm_id(cfg: dict | None = None) -> str:
    """ID de Google Tag Manager para la web pública, solo si tiene el formato GTM-XXXX (nada raro en el <script>)."""
    raw = ((cfg or current()).get('gtm_id') or '').strip().upper()
    return raw if re.fullmatch(r'GTM-[A-Z0-9]{4,12}', raw) else ''
