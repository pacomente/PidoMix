# Trappi

Marketplace local multi-tienda construido con **Python + FastAPI + PostgreSQL + Jinja2**, con imágenes en **Cloudinary** y cierre de pedidos mediante **WhatsApp**.

## MVP actual
- Home comercial con banners, categorías, tiendas y productos destacados.
- Marketplace `/tiendas` con búsqueda y filtros reales.
- Página `/tienda/{slug}` con catálogo por categorías.
- Búsqueda global `/buscar`.
- Carrito por sesión, limitado a una sola tienda, con cantidades, vaciado y totales.
- Checkout con delivery/retiro, pedido mínimo y cálculo de total.
- Registro del pedido en PostgreSQL + enlace de WhatsApp.
- Panel `/admin` con login y autorización backend.
- Gestión de tiendas, categorías de tiendas, categorías de productos, productos, banners, clientes, usuarios y estados de pedidos.
- Imágenes validadas y almacenadas en Cloudinary.
- Alembic para migraciones.
- Health check `/health`.
- Configuración `render.yaml` para Render.

## Versiones de producción

PidoMix fija **Python 3.12** mediante `.python-version` para evitar depender del runtime por defecto de Render. Las dependencias críticas están controladas en `requirements.txt`: SQLAlchemy 2.0.44, Alembic 1.17.2 y Psycopg 3.

## Producción / Render

**Importante para el servicio existente:** `render.yaml` solo puede corregir el servicio si Render está usando ese Blueprint/configuración. En el Dashboard, el servicio debe tener exactamente el mismo Build, Pre-Deploy y Start Command de este archivo. Si el repositorio está dentro de una carpeta `PidoMix_project`, el Root Directory de Render debe apuntar a esa carpeta.

No debe existir `python -m app.seed` como Start Command ni como tarea independiente. El seed debe ejecutarse únicamente después de Alembic.

Render separa el despliegue en build, pre-deploy y start. El `preDeployCommand` aplica Alembic, verifica que la base de producción esté realmente en el `head` esperado y que las tablas principales (incluido `users`) existan, y solo entonces ejecuta el seed idempotente:
```bash
python -m alembic upgrade head && python -m app.verify_database && python -m app.seed
```

El `startCommand` queda reservado para FastAPI:
```bash
python -m uvicorn app.main:app --host 0.0.0.0 --port $PORT
```

Así una migración fallida detiene el deploy antes de ejecutar el seed o arrancar la nueva versión. Render documenta `preDeployCommand` específicamente para migraciones y tareas previas al arranque. En planes donde esta función no esté disponible, configurá el mismo comando desde la configuración de deploy de Render; no agregues el seed antes de Alembic.

`migrations/env.py` resuelve la raíz del proyecto de forma portable antes de importar `app`, por lo que Alembic no depende del directorio de trabajo del proceso. En Render también se declara `PYTHONPATH=.` como configuración explícita del entorno.

El proyecto acepta URLs PostgreSQL de Render (`postgres://` / `postgresql://`) y las normaliza internamente para usar **Psycopg 3**. La dependencia requerida es:
```text
psycopg[binary]>=3.2.0,<4.0.0
```

## Desarrollo local

Usar Python 3.12 para mantener el mismo runtime que producción.
```bash
cp .env.example .env
docker compose up -d db
python -m venv .venv
# Windows: .venv\Scripts\activate
# Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
alembic upgrade head
python -m app.seed
uvicorn app.main:app --reload
```

Abrir `http://127.0.0.1:8000`. Panel: `http://127.0.0.1:8000/admin/login`.

## Modo comandas (PC o tablet del local)
`/admin/comandas` es una pantalla para dejar abierta en el local: los pedidos nuevos aparecen solos con una alarma que suena hasta que se aceptan, una notificación del sistema (aunque la ventana esté minimizada) y la opción de imprimir el ticket de 80 mm al aceptarlo.

Se instala como app desde Chrome o Edge (botón «Instalar app»): queda el ícono **Trappi Comandas** en el escritorio y abre en su propia ventana. Para imprimir sin el diálogo de impresión, agregar `--kiosk-printing` al acceso directo de la app y dejar la impresora térmica como predeterminada. La guía completa está en la misma pantalla, en «⚙ Ajustes → Cómo instalar e imprimir».

## Trappi Caja (punto de venta para Windows)

Programa para la compu del mostrador (`pos/`, Flutter): corre a pantalla completa, vende con teclado y lector de código de barras,
imprime en térmica de 58/80 mm y **funciona sin internet** (las ventas se guardan y se suben solas). Cada venta genera un QR
de **Puntos Trappi**: el cliente lo escanea, entra a `/puntos/q/{código}` y los suma a su cuenta (un solo uso, vence en `pos_qr_days`).

- **Panel del local → Caja (punto de venta):** botón de descarga, cajeros con PIN (dueño o cajero), caja abierta, últimas ventas,
  cierres con diferencia de efectivo y "Desvincular todas las cajas".
- **Superadmin → Configuración → Caja:** prender la caja (`pos_enabled`), para qué planes, puntos por venta y tope diario,
  y la **comisión futura** por usarla: `pos_commission_percent` (% por venta) y `pos_monthly_fee` (abono mensual). Arrancan en 0;
  cada comercio puede tener sus propias condiciones desde el mismo panel. Se descuentan en el ledger del comercio (`pos_commission`,
  `pos_fee`) y anular una venta devuelve su comisión.
- **API:** `/api/pos/v1` (`app/routers/pos_api.py`). El servidor recalcula los precios con el menú (solo el "monto libre" lo pone la caja)
  y no duplica ventas (`client_uuid`). La contraseña del local no se guarda en la compu: la caja recibe un token propio.
- **Pagar con Puntos Trappi en el mostrador:** cada local tiene un QR fijo (`/puntos/local/{código}`, panel → Caja → Imprimir QR
  del mostrador). En la caja se toca **Puntos Trappi (F4)** y aparece un código de 4 números que vale 3 minutos; el cliente escanea
  el QR (cámara o app Trappi → "Escaneá el QR en el local"), pone el código, ve cuánto se descuenta y confirma. Los puntos se
  descuentan al confirmar y vuelven si la caja cancela, si la venta no llega en 24 h o si se anula. Usa el mismo mínimo y tope %
  de los pedidos (`loyalty_min_redeem`, `loyalty_max_percent`). Lo que pone Trappi del descuento (`pos_points_trappi_percent`,
  arranca en 0) se le acredita al local en la liquidación (`pos_points`). Se apaga con `pos_points_pay`. Lógica en `app/services/pos_points.py`.
- **Gastronomía** (`app/services/pos.py`, `app/services/pos_phone.py`):
  - **Opciones y aclaraciones:** la caja ofrece las mismas opciones del menú online (gustos, punto, extras; las agotadas no) y una aclaración por producto (F5). El precio de las opciones lo pone el servidor.
  - **Número para llamar, nombre y acá / para llevar:** salen grandes en el ticket y en la comanda.
  - **Comanda de cocina** (F12, configuración): se imprime sin precios (en la impresora de la cocina o la de tickets) y/o aparece en **Comandas** del panel (cocina → listo → entregado).
  - **Pago mixto** (Alt+4) y billetes rápidos (Ctrl+1…5).
  - **Tickets en espera** (F11) y **más vendidos** (teclas 1 a 9 y botón ⭐).
  - **Retiros e ingresos de efectivo** (Ctrl+E): el retiro lo autoriza el dueño y los dos cuentan en el cierre. El **cierre** se hace con arqueo por billetes y se puede imprimir.
  - **Descuentos de más del 10 %** (`FREE_DISCOUNT_PCT`) los autoriza el dueño con su PIN. Si llega uno sin autorización (por ejemplo, de una caja vieja) la venta entra igual y queda en auditoría (`pos.discount.unapproved`).
  - **Reimpresiones:** desde la segunda, también con el PIN del dueño.
  - **Pedido por teléfono** (F1): con lo cargado en el ticket crea un pedido aceptado (`origin='caja'`) que reparten los repartidores del local. El envío es el fijo o el de la zona que elige el cajero, y la comisión es la de la caja. Devuelve el link de seguimiento y un QR de WhatsApp para mandárselo al cliente.
- **Salón y más** (Caja 1.3, `app/services/pos_salon.py`):
  - **Mesas:** el plano se arma en el panel (Caja → Armar mesas y promos) por zona, columna y fila. En la caja, **Ctrl+S** abre el salón. Cada mesa guarda su cuenta en la compu.
    - Desde la mesa: **Ctrl+M** manda lo nuevo a la cocina (comanda impresa y/o tarjeta "🍽 Mesa" en Comandas), **Ctrl+P** imprime la pre-cuenta, **Ctrl+D** divide la cuenta (por productos, o en partes iguales con un pago por persona) y **Mover** la pasa a otra mesa (o junta dos).
    - Sacar algo que ya fue a la cocina lo autoriza el dueño.
  - **Promos del mostrador:** 2x1 / 3x2, % o combo a precio fijo, con días y horario (`PosPromo`). La caja las muestra y el servidor las vuelve a calcular con la hora de la venta (`pos/lib/promos.dart` hace la misma cuenta). Por ahora no aplican a los pedidos de la app.
  - **Propina** al cobrar (10 %, 15 % u otro monto): va aparte del total, sin comisión ni puntos, y figura en el cierre.
  - **Cliente frecuente (Ctrl+K):** se busca por teléfono la cuenta Trappi y se ve lo que compró en este local. Se puede repetir su último pedido y los puntos se suman directo a su cuenta, sin QR. La caja no ve su saldo de puntos, solo le puede sumar al cliente que buscó por teléfono (permiso firmado que vence a las 12 horas) y tiene un límite de 30 búsquedas por hora.
  - **Agotar desde la caja:** con clic derecho sobre el producto, también en la app y la web.
  - **Resumen del día (Ctrl+R, solo el dueño):** comparación con el mismo día de la semana anterior, ventas por hora, más vendidos y corte parcial (X) impreso.
  - **Llamador para la tele:** `/llamador/{código}` (link en Caja, se puede cambiar). Muestra "Preparando" y "¡Listo!" con número y nombre de pila, y suena cuando sale uno.
- **Instalador:** `.github/workflows/caja-windows.yml` compila en Windows y publica `trappi-caja-setup.exe` en el release `caja-windows`
  (el link que usa el panel, `pos_download_url`). Detalles y teclas en `pos/README.md`.

## Zonas de entrega y ubicación
Cada local marca su ubicación en el mapa y define anillos de entrega desde **Mi local → 📍 Zona** (`/admin/stores/{id}/zona`): por ejemplo «hasta 2 km: $900, hasta 4 km: $1.600». Más allá del último anillo el local no entrega (el cliente puede retirar). Los locales sin zona siguen con su envío fijo y sin límite.

El cliente elige su ubicación desde el botón 📍 del encabezado (GPS, búsqueda de dirección o tocando el mapa). Se guarda en su sesión y con eso ve la distancia a cada comercio, cuáles le llegan, el envío exacto y puede ordenar por «Más cerca». En el checkout se valida que esté dentro de la zona, y el pedido guarda las coordenadas: el panel y la pantalla de comandas abren la ubicación exacta en el mapa.

Los mapas usan Leaflet (incluido en `app/static/vendor/leaflet`) con mosaicos de OpenStreetMap, y la búsqueda de direcciones usa Nominatim desde el navegador del usuario: no hace falta ninguna clave de API. Con mucho tráfico conviene pasar a un proveedor de mosaicos y geocodificación con plan propio (MapTiler, Mapbox, etc.). `MAP_DEFAULT_CENTER` (por defecto Bahía Blanca, `-38.7183,-62.2663`) define dónde se abre el mapa.

## App móvil (Android / iOS)
En `mobile/` está la app nativa para clientes, hecha con Expo + React Native. Consume la API JSON `/api/v1` (catálogo, cotización del carrito, pedidos, seguimiento y opiniones), que comparte la lógica de carrito y checkout con la web (`app/services/cart.py` y `app/services/checkout.py`). Los pedidos de la app entran a comandas igual que los de la web. Cómo correrla y publicarla en las tiendas: [mobile/README.md](mobile/README.md).

## Repartidores (app y asignación de viajes)
En `driver/` está **Trappi Repartidor**, la app nativa para repartidores con estilo Uber Driver: mapa, botón GO, ofertas con cuenta regresiva, retiro, entrega y ganancias. La flota es mixta: cada local puede tener repartidores propios (que reciben primero sus pedidos) y además está la flota de Trappi.

- **Asignación:** al confirmarse un delivery se le ofrece a un repartidor por vez (`app/services/dispatch.py`). Si nadie acepta, se asigna a mano desde comandas.
- **Ganancia:** cada repartidor gana el costo de envío.
- **Alta:** los repartidores se dan de alta en **/admin/repartidores**.
- **Demanda y multiplicador** (`app/services/demand.py`, Logística → Configuración → *Demanda y multiplicador*, arranca apagado):
  - demanda = pedidos esperando repartidor de la flota / repartidores de la flota libres, por ciudad;
  - la app pinta en rojo las zonas con pedidos esperando y al que está libre le sugiere a cuál ir (botón *Llevame*);
  - con el multiplicador prendido, los viajes de la flota pagan más (x1,2 con demanda alta, x1,5 con muy alta, configurables), con tope de multiplicador y de pesos por viaje. El extra lo pone Trappi, queda fijo en la oferta (lo que ve el repartidor es lo que cobra) y se resta en la rentabilidad. Los cadetes propios de un local no tienen multiplicador;
  - en **/admin/logistica** se ve la demanda del momento y lo que costó el multiplicador en 30 días.
- **Varios pedidos a la vez** (opcional, apagado de fábrica). Para la flota de Trappi se prende en el panel general (Repartidores → "Varios pedidos a la vez"); para los **repartidores propios de un local**, lo decide cada local en su panel (**Repartidores → Varios pedidos a la vez**: prendido, máximo 2 o 3, km entre entregas; queda en la auditoría). Mismas reglas para los dos: al repartidor que todavía no retiró se le ofrece otro pedido del **mismo local** si la entrega queda cerca de la suya (`dispatch_batch_km`, 1,5 km) y no llegó al máximo (`dispatch_batch_max`, 2). Retira todos juntos y los entrega en el orden en que los aceptó; la app le muestra "Pedido 1 de 2" y las paradas. El límite de efectivo cuenta lo que ya lleva en ese viaje. Cada pedido se paga con su regla de siempre.
- **Mapa en vivo en el panel** (Repartidores → En vivo): los repartidores conectados y lo que lleva cada uno, actualizado cada 10 s. El local ve solo a los suyos y sus pedidos; el superadmin, los de la ciudad elegida.
- **Seguimiento en vivo para el cliente** (web y app de clientes 1.12.0): mapa con el local, su casa y el repartidor moviéndose, y cuántos minutos faltan (`services/tracking.py`, se recalcula como mucho una vez por minuto por pedido). Mapa gratis: en la app, MapLibre con el mismo estilo de la app de repartidores; en la web, Leaflet con `web_tiles_url`. La ubicación solo se ve mientras el pedido está en curso y si es reciente; si el repartidor primero entrega otro pedido, este cliente ve "está entregando otro pedido cerca" sin la ubicación.
- **Ruta paso a paso:** `GET /api/courier/v1/route` devuelve el recorrido por calle y los giros en castellano hasta el local, el cliente o la zona sugerida (el destino lo decide el backend). Usa el servidor OSRM de `ROUTING_URL`, con cache. Todo gratis, sin Google: si no responde, se prueba solo el OSRM de OpenStreetMap (`ROUTING_FALLBACK_URLS`) y, si cargaste `ORS_API_KEY`, OpenRouteService. El que falla se saltea 2 minutos para no esperar su timeout en cada pedido. Sin servidor de rutas, la app dibuja la línea recta y siguen los botones de Google Maps y Waze.
- **Sonidos:** oferta nueva = `trappi_repartidor_nuevo` (tres notas agudas, se repite cada 4 s con vibración hasta aceptar o rechazar, con la app abierta); aceptar, retirar y entregar = `trappi_repartidor_aceptado`. Con la app en segundo plano suena la notificación del canal `viajes_nuevos`. Las apps anteriores a la 1.5.0 siguen recibiendo el canal `ofertas` con su sonido de antes (el servidor sabe cuál tiene cada una).
- **Seguridad de la entrega** (`app/services/delivery_safety.py`, Configuración → Repartidores):
  - el local solo **rechaza** pedidos nuevos; una vez aceptado lo cancela Trappi (el local tiene un link de WhatsApp para pedirlo). Excepciones: el retiro listo que nadie buscó y la devolución cuando el cadete no pudo entregar;
  - **chat del pedido** (app de repartidores 1.10.0+): cadete ↔ cliente (app y web de seguimiento) y cadete ↔ local (comandera), con fotos y avisos push; reemplaza al botón de WhatsApp. Prendido por defecto (`order_chat_enabled`). La app manda `X-Trappi-Chat: 1`: si el cadete asignado tiene una versión vieja, el chat no se le ofrece al cliente (no le escribiría a nadie).
  - la foto obligatoria al entregar sigue apagada por defecto (`delivery_photo_required`).
- **Detalles:** [driver/README.md](driver/README.md).

## Sumá tu comercio (formulario de solicitud)

Los comercios con local completan el formulario público **/sumate** (link en el inicio, el pie de la web, el login del
panel y "Mi perfil" de la app): nombre del local, rubro, qué vende, provincia, ciudad, código postal, dirección,
dueño, WhatsApp y email (más Instagram, CUIT, delivery y horarios opcionales). Reciben un número de trámite (SOL-XXXXXX).

- **No crea nada solo**: queda una solicitud en *Catálogo → Solicitudes de comercios* (con el número de nuevas en el menú).
  Ahí la ves, le escribís por WhatsApp (mensaje ya armado) o email, la marcás contactada, la rechazás o tocás
  **"Crear el comercio con estos datos"**: se abre el alta de *Comercios y planes* ya completa y, al guardarla, la
  solicitud queda aprobada con el comercio vinculado (el plan, el usuario y la contraseña los definís vos).
- Protección: token CSRF, campo oculto contra robots, límite de 4 envíos por hora por IP y no se duplica la misma solicitud.
- Si el envío de emails está configurado, te llega un aviso al email legal de Configuración (o `ADMIN_EMAIL`).
- Respeta "Recibir nuevos comercios" de la configuración comercial. Migración `0036_merchant_applications`.

## Trappi Viajes (autos y motos de empresas habilitadas)

Un módulo más de la app de clientes (en el inicio aparecen **Comida** y **Viajes**): el cliente elige a dónde va, ve las
empresas de su ciudad con el **precio estimado** y cuánto tarda el conductor más cercano, y pide con su cuenta.

- **Empresas** (remises, taxis, motos): las da de alta el superadmin en *Viajes (empresas)* con un usuario propio
  (rol `RIDE_ADMIN`). Entran por `/admin/login` a su panel `/admin/empresa`: **En vivo** (mapa y viajes esperando),
  **Viajes**, **Conductores** (patente, modelo, auto o moto; el PIN de la app se muestra una sola vez), **Tarifas**
  (cada empresa decide si ofrece auto, moto o los dos: bajada de bandera, km, minuto de espera, mínimo y recargo
  nocturno) y **Habilitación y plan**. No ven nada del panel de comercios.
- **Habilitación**: solo aparecen empresas aprobadas por Trappi, activas y con el seguro de pasajeros vigente
  (habilitación municipal y póliza obligatorias para aprobar). Una vez aprobada, los datos legales solo los cambia Trappi.
  Suspender una empresa la saca de la app y cancela los viajes que estaban buscando conductor.
- **Precio**: lo calcula siempre el servidor (lo que mande la app no se usa) y queda fijo al pedir. Al terminar solo se
  suma la espera en la puerta (pasados los minutos gratis, por minuto completo). Por ahora se paga en efectivo al conductor.
- **Conductores**: usan la app Trappi Conductor (la misma de los repartidores) y solo reciben viajes de su empresa, del
  más cercano al más lejano y del vehículo pedido; nunca pedidos de comida (y no aparecen en Repartidores). Cada
  conductor trabaja para una sola empresa. La llegada a la puerta la marca el GPS solo; el viaje arranca con el
  **PIN** que el pasajero le dice al subir (5 intentos). Si suelta el viaje antes de que suba, se busca otro conductor.
- **Pasajero**: ve al conductor (nombre, patente, modelo, calificación) y su ubicación solo mientras dura el viaje;
  puede cancelar hasta que sube, compartir el viaje, llamar al 911 o a la base, y calificar al llegar.
- **Cobro de Trappi**: abono mensual por plan, sin comisión por viaje: *Flota Inicial* (hasta 5 conductores),
  *Flota Pro* (hasta 20) y *Flota Plus* (más, con un valor por conductor extra). Los montos y topes se configuran en
  *Configuración → Trappi Viajes* y cada empresa puede tener los suyos en su ficha.
- Todo arranca **apagado** (`rides_enabled`). Migración `0035_rides`.

## Configuración de la plataforma (superadmin)
Desde **/admin/settings** (`app/services/platform.py`; los valores se guardan en la tabla `settings` y se aplican en unos segundos):
- **Apps y mantenimiento:**
  - Apagar por separado la tienda web, la app de clientes y la app de repartidores, cada una con su mensaje. El panel y comandas siguen andando.
  - Pausar los pedidos en toda la plataforma.
  - Versión mínima de cada app, que obliga a actualizar, y el link de descarga.
- **Repartidores:** ofertas automáticas sí o no, segundos para aceptar, radio en km, cuándo volver a ofrecer, cuánto dura la ubicación, cada cuánto manda el GPS y la regla de ganancia (envío completo, porcentaje o monto fijo). La ganancia queda fijada al asignar el viaje.
- **Mapas:** estilo del mapa de la app de repartidores (OpenFreeMap u otro proveedor MapLibre), mosaicos del mapa de la web y buscador de direcciones (Nominatim).

Las apps consultan `/api/v1/config` y `/api/courier/v1/config` al abrir, al volver y cada 2 minutos. Con una app apagada, el resto de su API responde `503 {"maintenance": true}`.

## Modelo comercial y alta de comercios
Los comercios **no se registran solos**. El botón "Sumá tu comercio" de la web abre WhatsApp con el número y el mensaje de **Configuración → Configuración comercial**. Después de acordar las condiciones, el superadmin los da de alta en **/admin/comercios/nuevo** con su plan y su usuario; la contraseña se genera sola si no se carga, y se muestra una sola vez con un botón para mandarla por WhatsApp. El comercio queda *pendiente* hasta que se activa desde su ficha, con al menos un producto.

- **Trappi Comercio:** abono mensual (por defecto $10.000), 0 % de comisión y cadetes propios. La flota de Trappi solo entra si se elige la logística "propios y flota".
- **Trappi Delivery:** sin abono, comisión por venta configurable (sobre los productos, sin el envío) y la flota de Trappi.

Cada comercio tiene sus condiciones acordadas: plan, abono, comisión, logística y estado (pendiente, activo, suspendido o desactivado). Hay historial de cambios de plan y registro manual de abonos (período, importe, pendiente o pagado), sin cobro automático.

Cada pedido guarda las condiciones vigentes al crearse: plan, % de comisión y logística. Con eso se calculan:
- la comisión;
- el pago al cadete;
- el neto del comercio;
- el ingreso de Trappi.

Si reparte la flota, Trappi cobra el envío y le paga al cadete. Si reparte un cadete propio, el envío es del comercio. Cambiar después el plan no toca los pedidos ya hechos. Los comercios anteriores a los planes quedan "sin plan": sin comisión y con la logística de siempre, hasta que se les asigne uno.

Cada local ve sus condiciones en **/admin/mi-plan**, con un botón "Solicitar cambio de plan" que abre WhatsApp. No las puede cambiar.

**IA para comercios** (superadmin → Configuración → *IA para comercios*, arranca apagada): cada local ve **IA del local** (`/admin/ia`, `app/ai/merchant.py`) con recomendaciones calculadas con sus propios pedidos, menú y reseñas: productos sin foto o sin descripción, combos que se piden juntos, productos sin ventas, horas fuertes, el día flojo (sugiere un cupón automático), demora en aceptar y reseñas sin responder. El botón **✨ Escribir con IA** propone la descripción de un producto (con el modelo de `AI_PROVIDER`; sin modelo, una plantilla) y nunca inventa precios. La IA sugiere; el local decide.

**Fotos** (Cloudinary): al subir se achican, se recomprimen y, con *Mejorar las fotos*, se corrigen luz, color y nitidez. Con *Fondo blanco automático*, las fotos de productos quedan sin fondo, centradas sobre blanco (usa *Background Removal* de Cloudinary; si la cuenta no lo tiene, queda la foto mejorada). El local puede tildar "Mantener el fondo original". Al reemplazar o eliminar una foto (producto, banner, categoría, logo, portada, reinicio del comercio) se borra también de Cloudinary, y en **Imágenes (Cloudinary)** (`/admin/imagenes`) el superadmin limpia las que quedaron sin usar.

**Los que pidieron esto también llevaron**: en el checkout (y en `together` de `/api/v1/cart/quote`) se sugieren productos del mismo local que se suelen pedir juntos, con los pedidos del local en conjunto (sin datos de ningún cliente).

**Cupones** (`/admin/coupons`): cada local crea, edita, pausa y elimina los suyos (al eliminar, los pedidos donde se usó conservan el descuento). Un cupón marcado **Automático** se muestra en la tienda y en las tarjetas (web y app, "🎟️ 10% OFF") y se aplica solo en el checkout si el pedido cumple el mínimo (`app/services/coupons.py`); si el cliente escribe un código válido, manda ese. El descuento lo calcula siempre el backend.

**Reiniciar un comercio** (solo superadmin, en la ficha → *Zona peligrosa*): borra sus pedidos, estadísticas, comisiones, movimientos de saldo, liquidaciones, pagos registrados y reseñas, y opcionalmente los abonos. Antes muestra qué se borra y avisa si tiene saldo con Trappi, liquidaciones sin pagar, efectivo de cadetes sin rendir o pagos aprobados en Mercado Pago (allá no cambia nada). Con pedidos en curso no deja. Hay que escribir el nombre del comercio para confirmar y queda en la auditoría. Productos, plan, horarios, cupones y usuarios siguen igual; la plata de los cadetes tampoco se toca.

**Eliminar productos:** el local puede eliminar sus productos desde **Productos**. Si nunca se vendió se borra del todo; si ya se vendió queda oculto para que los pedidos viejos lo sigan mostrando.

## Logística: flota, zonas y envío por km
El superadmin maneja todo en **/admin/logistica**:
- **Zonas** (`/admin/logistica/zonas`): mapa con zonas de radio o polígono, prioridad (si se superponen gana la de mayor prioridad y, a igual prioridad, la más chica), días y horario, tope de km y tarifa. Cada cambio guarda una versión (historial de tarifas) y queda en la auditoría.
- **Tarifa**: `base + max(0, km por ruta − km incluidos) × precio por km`, con mínimo, máximo y redondeo hacia arriba. La distancia es **por calle** (servicio de rutas, `app/services/routing.py`); si el servicio no responde se usa una estimación (línea recta × factor de desvío) marcada como `estimate`, o se rechaza, según la configuración.
- **Configuración** (`/admin/logistica/configuracion`): flota activa y horario, qué pasa fuera de cobertura (solo retiro, entrega el comercio o rechazar), quién paga el envío por defecto (cliente, comercio, Trappi o compartido), costo operativo por km, fórmula de pago al repartidor (base, por km, por entrega, nocturno, alta demanda, viaje largo) y límite de efectivo.
- **Rentabilidad** (`/admin/logistica/rentabilidad`): por pedido, envío cobrado, pago al cadete, costo operativo (km operativos: cadete → local → cliente) y margen.

Cada comercio elige en **/admin/pagos** si entrega con sus cadetes (COMERCIO) o con la flota (TRAPPI), si el superadmin le habilitó la flota en su ficha. Cada pedido guarda una copia del cálculo (zona, km, tarifa, quién paga, comisión, pago estimado): cambiar tarifas o comisiones no toca los pedidos ya hechos. Si no hay ninguna zona cargada, los comercios con flota siguen con su envío de siempre.

Las comisiones (% + fijo, con mínimo y máximo, por plan y por comercio) están en **/admin/configuracion/comisiones**.

## Multi-ciudad
Las ciudades se administran en **/admin/ciudades**:
- **Datos de cada ciudad:** nombre, provincia, centro en el mapa, radio con el que se reconoce por la ubicación del cliente, WhatsApp comercial propio ("Sumá tu comercio") y si está activa.
- **Qué es de una ciudad:** cada comercio, cada repartidor de la flota, cada zona de cobertura y cada pedido. Lo que no tiene ciudad, lo anterior a multi-ciudad, se comparte entre todas.
- **Cómo se decide la ciudad del cliente:**
  1. la que eligió (selector en la web y en la app, visible solo con más de una ciudad activa);
  2. si no eligió, la que contiene su ubicación;
  3. si no hay ubicación, la principal.

  Los listados, la búsqueda y las ofertas muestran solo los comercios de esa ciudad. El link directo a un comercio sigue funcionando.
- **Flota:** la flota de cada ciudad lleva solo los pedidos de su ciudad, y las zonas de una ciudad no se usan en otra.
- **Configuración por ciudad:** en la ficha de cada ciudad se puede tener una configuración propia de flota (horario, cobertura, quién paga el envío), costo operativo, pago al repartidor, efectivo, retiro, radio de ofertas y valores del plan. Lo que queda "como la general" usa Logística → Configuración.
- **Filtro del panel:** el superadmin puede mirar una sola ciudad desde el selector del menú. Se filtran pedidos, comandas, comercios, repartidores, finanzas, logística y liquidaciones.
- **Ciudades nuevas:** se crean ocultas. Conviene cargar comercios, repartidores y zonas, y después activarlas.

La migración 0017 crea la ciudad principal (la de `MAP_DEFAULT_CENTER`; por defecto, Bahía Blanca) y le asigna todo lo que ya existe.

## Pagos online (Mercado Pago Split) y finanzas
Cada comercio conecta **su** cuenta de Mercado Pago por OAuth desde **/admin/pagos** (no se le pide ningún token). El cliente paga con el token del comercio y Trappi se lleva su parte con `marketplace_fee` (comisión + envío de la flota). El pedido no se acepta ni se despacha hasta que Mercado Pago aprueba el pago: el webhook valida la firma `x-signature`, descarta avisos repetidos y **consulta el pago a la API** antes de tocar nada (pedido, importe, moneda y cuenta tienen que coincidir). Los pedidos sin pagar a tiempo se cancelan solos. Las devoluciones se hacen desde **/admin/finanzas/pagos**. Los tokens se guardan cifrados.

Configurar Mercado Pago:
1. En Mercado Pago Developers, crear la aplicación de Trappi (producto *Checkout Pro*, modelo *Marketplace*).
2. Redirect URL de OAuth: `https://<dominio>/admin/pagos/mercadopago/callback` (igual a `MERCADOPAGO_REDIRECT_URI`). Hoy: `https://trappi.com.ar/admin/pagos/mercadopago/callback`. Si el comercio entra por otro dominio (www, onrender.com), "Conectar Mercado Pago" lo pasa primero a ese, así no pierde la sesión a la vuelta.
   Trappi manda PKCE (S256) siempre, así que funciona con PKCE prendido o apagado en la aplicación (`MERCADOPAGO_PKCE=false` lo apaga).
3. Webhooks: URL `https://<dominio>/api/payments/mercadopago/webhook`, evento *Pagos*; copiar la clave secreta a `MERCADOPAGO_WEBHOOK_SECRET`.
4. Cargar `MERCADOPAGO_CLIENT_ID` y `MERCADOPAGO_CLIENT_SECRET` en Render. Para pruebas, `MERCADOPAGO_ENVIRONMENT=sandbox` con usuarios de prueba (vendedor = comercio, comprador = cliente); para cobrar de verdad, `production`.
5. Revisar **Finanzas → Mercado Pago** (`/admin/pagos/diagnostico`): muestra qué variable falta o está mal (sin mostrar secretos), tiene un botón para probar las credenciales con Mercado Pago y lista los últimos avisos recibidos (401 = clave de Webhooks distinta).

**Finanzas** (`/admin/finanzas`): movimientos por cuenta (comercio, caja del repartidor, ganancias del repartidor), que no se borran ni se editan; los ajustes llevan motivo.
- **Efectivo**: el efectivo que cobra un cadete de la flota queda pendiente de rendir. Al llegar a su límite no recibe pedidos en efectivo (sí online, si está configurado así). El cadete ve "Mi caja" en su app.
- **Según el plan**: el pago al local al retirar, el código de retiro y "no se pudo entregar" son solo para **Trappi Delivery** (los cadetes de la flota). En Trappi Delivery no se ofrece transferencia ni se muestra el alias del local: se paga en efectivo con la flota o con Mercado Pago. La transferencia al alias del local es solo para **Trappi Comercio** (y los comercios sin plan de antes).
- **Pago al local al retirar** (como en las apps de delivery): en un pedido en efectivo que lleva la flota, el cadete le paga al local el valor de los productos al retirar (o los productos menos la comisión, según la configuración) y después le cobra al cliente productos + envío. La comanda y el ticket muestran si el pedido es en efectivo o ya está pagado, y cuánto le paga el cadete.
- **No se pudo entregar**: si el cliente no atiende, la dirección está mal o rechaza el pedido, el cadete lo reporta desde la app ("No pude entregar") y vuelve al local. La comanda muestra el aviso. Cuando el local recibe el pedido y le devuelve al cadete lo que le había pagado, lo cancela con "Me devolvió el pedido y le devolví $X": la caja del cadete vuelve a cero y se anula la comisión de esa venta. Si el local se queda con la plata, solo Trappi puede cancelarlo así, y al cadete se le devuelve en su liquidación. Configurable: si el cadete cobra el viaje igual. Un pedido que el cadete ya le pagó al local no se puede volver a "Listo" ni marcar "ya pagó".
- **Código de retiro (anti robo)**: cada delivery de Trappi Delivery tiene un código de 4 números que está solo en la comanda y el ticket del local (en una parte para cortar, que no va en la bolsa). Cuando el cadete de la flota le paga y retira, el local le dicta el código y el cadete lo carga en la app: sin el código correcto no se puede marcar retirado (con límite de intentos), y el local tampoco puede marcarlo "en camino" por su cuenta.
- **Efectivo a rendir**: lo que el cadete tiene que rendir de cada pedido sale de los movimientos de su caja (cobrado al cliente − lo que le pagó al local) y vuelve a $0 cuando rinde. El límite de efectivo cuenta solo eso, no lo que puso de su bolsillo para pagarle al local.
- **Rendiciones** (`/admin/finanzas/rendiciones`): se registran con lo recibido; la diferencia queda como deuda o saldo a favor.
- **Liquidaciones** (`/admin/finanzas/liquidaciones`): de comercios (lo cobrado en efectivo por la flota menos la comisión, o la comisión que adeuda) y de repartidores (viajes + bonos + ajustes). Estados: pendiente, en proceso, pagada, fallida y cancelada. No hay transferencias automáticas: se paga por fuera y se carga el comprobante.
- **Compensar efectivo con la liquidación**: al liquidar a un repartidor, si tiene efectivo sin rendir, se le descuenta de lo que cobra (hasta ese monto) y queda registrado como una rendición compensada. Le transferís solo la diferencia. Si la liquidación falla o se cancela, el efectivo vuelve a quedar sin rendir.
- Los datos de cobro del repartidor (CBU/CVU) se guardan cifrados, se muestran enmascarados y tienen historial.

Toda acción sobre plata queda en **/admin/finanzas/auditoria**.

### Rentabilidad y tablero financiero (superadmin)
`app/services/profit.py` calcula con los números guardados en cada pedido (`plans.breakdown`) cuánto ganó o perdió Trappi: comisión + (envío cobrado − pago al cadete − costo operativo) si repartió la flota. La comisión de Mercado Pago la paga el comercio y los cupones los pone cada comercio, así que no restan a Trappi. Si un pedido da pérdida o $0 dice por qué ("Trappi puso $X del envío", "Al cadete se le paga $X más de lo que se cobró de envío", "Sin comisión"). Solo calcula y muestra: no edita importes.
- **Finanzas → Tablero financiero** (`/admin/finanzas/tablero`): facturación, resultado de Trappi (pedidos + abonos cobrados − costo de cancelados), margen %, pedidos, ticket promedio y pedidos con pérdida, contra el período anterior; ganancia y facturación por día, por comercio y por ciudad, y los saldos de hoy.
- **Rentabilidad por pedido** (`/admin/finanzas/rentabilidad`): cada pedido entregado con su ganancia, margen y causa; filtro por comercio y "solo con pérdida", y CSV (la descarga queda en la auditoría).
- El inicio del panel avisa si hubo pedidos con pérdida en los últimos 7 días, y el detalle de cada pedido muestra su resultado.

### Puntos Trappi (fidelización)
`app/services/loyalty.py`. Se prende y se configura en **Configuración → Puntos Trappi** (arranca apagado): pesos de productos por punto, cuánto vale un punto, mínimo para canjear, máximo del pedido (%) y vencimiento en meses.
- Se ganan al **entregarse** el pedido (sobre los productos, sin envío ni lo pagado con puntos) y vencen; lo usado consume primero lo más viejo.
- Se canjean en el checkout (web y app, `use_points`); el descuento lo calcula el backend con tope por % del pedido y por el doble de lo que Trappi gana en ese pedido.
- El descuento lo reparten Trappi y el comercio según **"Parte del descuento que pone Trappi (%)"** (50 = mitad y mitad). El % queda guardado en cada pedido (`pricing_snapshot`), así cambiarlo no toca pedidos ya hechos. `plans.breakdown` lo resta de cada parte y el efectivo, las liquidaciones y el Split de Mercado Pago quedan bien solos.
- **Trappi paga los puntos** (`loyalty_trappi_funded`, arranca apagado): Trappi pone el 100 % del descuento, de su bolsillo, en los pedidos y en el mostrador, sin el tope de lo que gana en el pedido (así funciona también en Trappi Comercio, con 0 % de comisión). El único tope es el máximo % de la compra (`loyalty_max_percent`, 10 % por defecto). Lo que pone Trappi se le acredita al local en la liquidación.
- Cancelado: vuelven los puntos usados. Devuelto: además se descuentan los ganados. El superadmin puede ajustar puntos con motivo desde la ficha del cliente (queda en la auditoría). Migración 0027.

### Retención (que el cliente vuelva)
`app/services/retention.py`. Se prende en **Configuración → Retención** (todo apagado) y se sigue en **Panel → Retención**.
- **Recordatorio**: "Hace 7 días pediste Fugazzeta en Pizzería La Esquina. ¿Querés pedir de nuevo?". Se muestra en el inicio (web y app, con sus propios pedidos) y se manda por email o notificación **solo a quien aceptó novedades** en "Mi cuenta" (`marketing_opt_in`), como mucho cada N días, con link de baja.
- **Descuento para volver** ("Tenés $2.000 de descuento en tu próximo pedido"): lo pone **Trappi**. Monto, pedido mínimo, vencimiento, uno activo a la vez y uno cada N días por cliente; después del primer pedido y/o tras N días sin pedir. **Presupuesto por mes**: se suma lo comprometido (activos sin vencer + usados del mes) y al llegar no se dan más. En cada pedido nunca descuenta más de lo que Trappi gana en ese pedido; el comercio cobra lo mismo. Si se cancela, el descuento vuelve. Se puede dar uno a mano desde la ficha del cliente (con motivo, cuenta para el presupuesto) y anular desde Retención.
- **Envío automático**: `POST /tareas/retencion` con el header `X-Cron-Token` = `RETENTION_CRON_TOKEN` (variable de Render). El workflow `retencion.yml` lo llama una vez por día si cargás el mismo valor como secreto en GitHub. Sin el token, se manda solo con el botón del panel. Migración 0028.

### Búsqueda inteligente y analítica
- `app/services/search.py`: errores de tipeo (contra las palabras del catálogo de la ciudad), plurales, sinónimos, antojos ("algo dulce") y filtros dichos en lenguaje natural (precio, abierto, con envío, en promo, barato, cerca). Web, app y Trappi AI. Las búsquedas se guardan sin datos de quién buscó (`search_logs`, migración 0026).
- **Analítica** (`/admin/analitica`, superadmin): clientes nuevos y recurrentes, retención, en riesgo, mejores clientes, comercios que crecen o caen, horas pico y lo que buscan y no encuentran.

## Herramientas para el comercio y el cliente

- **Estoy a full** (comandas): +15 / +30 min de demora o *Pausar 1 h*. Vuelve solo a lo normal a la hora. El cliente ve la demora real y un aviso de "Mucha demanda" (web y app); con la pausa no entran pedidos nuevos. Queda en la auditoría.
- **Agotados** (comandas): un toque marca un producto sin stock (stock 0) y otro lo vuelve a habilitar. El backend no deja agregarlo al carrito ni pedirlo.
- **Avisos al dueño**: desde comandas → ⚙ → *Avisarme en este dispositivo* (celular o PC; en iPhone, primero "Agregar a inicio"). Llegan como notificación web (gratis, Web Push con claves VAPID que se generan solas y se guardan cifradas): pedido nuevo, pedido sin aceptar a los 3 minutos y resumen del día a las 23 h. Corre en un hilo de fondo cada 20 s (`OWNER_ALERTS_ENABLED`).
  - **WhatsApp (opcional)**: con `WHATSAPP_CLOUD_TOKEN`, `WHATSAPP_CLOUD_PHONE_ID` y las plantillas aprobadas en Meta (`WHATSAPP_TEMPLATE_NEW_ORDER` {{1}} local {{2}} pedido {{3}} total; `WHATSAPP_TEMPLATE_LATE_ORDER` {{1}} local {{2}} pedido {{3}} minutos; `WHATSAPP_TEMPLATE_SUMMARY` {{1}} local {{2}} día {{3}} pedidos {{4}} ventas) también llegan al WhatsApp del local. El token queda solo en Render.
- **Pedidos programados**: el cliente elige hoy, mañana o pasado, cada 15 minutos, según el horario y la demora del local; se puede programar aunque el local esté cerrado ahora. El backend valida el horario. Comandas lo muestra como "Programado para las HH:MM" y el repartidor se busca 25 minutos antes.
- **Direcciones guardadas**: Casa, Trabajo, etc. en "Mi cuenta" (web) o en la pantalla de ubicación (app); se eligen con un toque en el checkout. API: `GET/POST /api/v1/me/addresses`, `PUT/DELETE /api/v1/me/addresses/{id}` (hasta 10).
- **Stock**: el que está cargado con número baja con cada pedido (sin poder venderse dos veces la última unidad) y vuelve si el pedido se cancela. Agotar y volver a habilitar desde comandas recupera la cantidad que tenía.
- **Pulso del servidor**: `.github/workflows/pulso.yml` llama cada 10 minutos, de 10 a 2 (hora argentina), a `GET /tareas/pulso`, para que el plan gratis de Render no se duerma y salgan los avisos y las ofertas a repartidores. Gratis porque el repositorio es público.
- **Aceptar con tiempo** (comandas): "Aceptar · listo en 20 / 30 / 45" (según la demora del local). El cliente ve "Llega aprox. HH:MM–HH:MM" o "Listo para retirar aprox. a las HH:MM" en la web y la app.
- **Sugerencia "a full"**: con 6 o más pedidos entre nuevos y en cocina, comandas propone sumar +15 / +30 min. Al subir la demora, los pedidos abiertos sin tiempo elegido reciben un aviso con la hora nueva.
- **Agotar hasta mañana**: queda agotado hasta que el local abre el próximo día y vuelve solo (con la cantidad que tenía).
- **Resumen del día**: suma la comparación con el mismo día de la semana pasada, lo más pedido y los cancelados.
- **Locales cerrados**: en las listas (web y app) dice "Programalo para hoy 12:30" si se puede programar.
- **Repetir pedido** (app): con los precios de hoy y la misma dirección; avisa qué ya no está, qué cambió de precio y qué tiene opciones para volver a elegir.
- **Puntos**: "Te faltan X puntos para tu primer descuento" y "con este pedido sumás X más".
- **QR del menú** (panel → Mi local → "QR del menú para imprimir"): apunta a `trappi.com.ar/tienda/<local>`. Con la app de Trappi instalada se abre el local en la app (Android App Links); si no, la tienda web. El escáner de la app también lo reconoce, sin necesidad de cuenta. Para activarlo: cargar en Render `ANDROID_APP_SHA256` con las huellas SHA-256 separadas por coma (la de "firma de apps" de Play Console → Integridad de la app, y la de los APK de prueba, que aparece en el paso "Huella del certificado" del workflow del APK). Se sirve en `/.well-known/assetlinks.json`.
- **Panel del local**:
  - *Productos*: "Cambiar precios de a muchos" (porcentaje, por sección, redondeo a $10/$50/$100, con vista previa antes de guardar) y precio/stock editables en la tabla.
  - *Inicio*: "Para hacer hoy" con lo pendiente (reseñas sin responder, agotados, productos sin foto, horarios, ubicación, avisos al celular) y el botón para resolverlo.
  - *Reportes*: horas pico (día × hora) y la descarga para Excel (punto y coma, con productos).
  - *Reseñas*: "Sugerir respuesta" (IA del local si está prendida; si no, una plantilla). No se publica sola. Las de 1–2 estrellas avisan al celular.
  - *Clientes*: grupos (nuevos, frecuentes, hace más de 30 días que no piden) e "Invitar a volver" por WhatsApp con un cupón del local.
  - *Horarios*: copiar el lunes a toda la semana, días cerrados (feriados, vacaciones: ese día no se puede pedir ni programar) y aviso al celular si el local figura abierto pero hace 20 minutos nadie mira los pedidos.
  - *Pedidos*: filtro por delivery/retiro, detalle de productos en el historial y reimprimir ticket.
- **Comercio (más)**:
  - *Stock único*: las ventas de la caja del local también descuentan stock (sin rechazar la venta y sin bajar de 0; vuelve si se anula).
  - *Opciones agotadas*: en comandas → Agotados también se agotan opciones (Cheddar, Papas grandes); dejan de aparecer para elegir.
  - *Demora real*: con 8 pedidos o más, "Para hacer hoy" compara lo que tarda de verdad el local (de aceptado a listo) con lo que muestra y ofrece ajustarlo con un toque.
  - *Cupones*: resultado de cada cupón (pedidos, ventas y costo del descuento) y "solo primera compra" (por cuenta o teléfono; no puede ser automático).
  - *Menú por horario*: en "Armar el menú", cada sección puede tener una franja (por ejemplo desayunos de 08:00 a 12:00). Se ve en el menú y el backend no deja pedirla fuera de horario (sí programarla para ese horario). Reordenar arrastrando ya existía ahí.
  - *Pagos*: vencimiento del abono y cada liquidación con su detalle para imprimir o guardar en PDF.
  - *Repartidores*: tiempo promedio por entrega, entregas fallidas y efectivo que tiene encima cada uno.
  - *Mi equipo*: el dueño da acceso a su personal (rol "Personal del local"): solo comandas y pedidos, sin plata, precios, clientes ni configuración. Se le puede quitar el acceso o cambiar la contraseña.
- **Te puede gustar**: en el checkout (web y app), lo que más se pide junto con lo del carrito en el mismo local.

## Copias de seguridad

Todos los días GitHub Actions saca una copia **cifrada** de la base (`.github/workflows/backup-db.yml`), prueba que se puede restaurar y la guarda 35 días (la del domingo, 90). Se configura con dos secretos del repositorio, `BACKUP_DATABASE_URL` y `BACKUP_PASSPHRASE`. Cómo configurarlo y cómo restaurar: [docs/copias-de-seguridad.md](docs/copias-de-seguridad.md).

## Variables de entorno
- `DATABASE_URL`
- `SECRET_KEY`
- `ENVIRONMENT`
- `ALLOWED_ORIGINS`
- `CLOUDINARY_CLOUD_NAME`
- `CLOUDINARY_API_KEY`
- `CLOUDINARY_API_SECRET`
- `WHATSAPP_DEFAULT_NUMBER`
- `ADMIN_EMAIL`
- `ADMIN_PASSWORD`
- `MAP_DEFAULT_CENTER` (opcional, `lat,lng`)
- `SENTRY_DSN` (opcional): DSN del proyecto de Sentry del backend; activa el reporte de errores. `SENTRY_TRACES_SAMPLE_RATE` (por defecto `0.05`) es la fracción de requests que se miden. La versión se toma de `RENDER_GIT_COMMIT`.
- `FIREBASE_SERVICE_ACCOUNT` (opcional): el JSON de la cuenta de servicio de Firebase, para mandar notificaciones push a la app cuando cambia el estado de un pedido. Ver [mobile/README.md](mobile/README.md#notificaciones-push).

- `PUBLIC_BASE_URL` (recomendada): URL pública del sitio, para los avisos y las vueltas de Mercado Pago.
- `FIELD_ENCRYPTION_KEY` (recomendada): clave Fernet para cifrar tokens de Mercado Pago y CBU/CVU (`python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`). Sin ella se deriva de `SECRET_KEY`; si se cambia, hay que volver a conectar las cuentas y a cargar los datos de cobro.
- `MERCADOPAGO_ENVIRONMENT` (`sandbox` o `production`), `MERCADOPAGO_CLIENT_ID`, `MERCADOPAGO_CLIENT_SECRET`, `MERCADOPAGO_PUBLIC_KEY`, `MERCADOPAGO_REDIRECT_URI`, `MERCADOPAGO_WEBHOOK_SECRET`. Sin `CLIENT_ID`, `CLIENT_SECRET` y `REDIRECT_URI` no se ofrece el pago online. Sin `WEBHOOK_SECRET` los avisos solo se aceptan en sandbox.
- `EMAIL_PROVIDER` (`brevo`, `resend` o `smtp`), `EMAIL_API_KEY`, `EMAIL_FROM`, `EMAIL_FROM_NAME` (Trappi) y, con SMTP, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`: envío del código para que los clientes entren (ver "Cuentas de clientes"). En desarrollo, `EMAIL_PROVIDER=console` escribe el email en el log.
- `RETENTION_CRON_TOKEN`: clave larga al azar para que el cron diario mande los recordatorios de retención (opcional; ver "Retención").
- `AI_PROVIDER` (`ollama` u `openai`), `AI_BASE_URL`, `AI_MODEL`, `AI_API_KEY` (solo proveedores externos), `AI_TIMEOUT_SECONDS` (60), `AI_TEMPERATURE` (0.2), `AI_MAX_TOKENS` (2048, largo máximo de cada respuesta), `AI_CF_ACCESS_CLIENT_ID` y `AI_CF_ACCESS_CLIENT_SECRET` (servidor propio detrás de Cloudflare Access): modelo de Trappi AI (ver "Trappi AI"). Sin `AI_PROVIDER` el asistente no aparece.
- `ADMIN_2FA_REQUIRED` (opcional): verificación en dos pasos obligatoria para el superadmin. Vacía: sí en producción, no en desarrollo.
- `ROUTING_PROVIDER` (`osrm` o `none`), `ROUTING_URL` (servidor OSRM; el público `router.project-osrm.org` es de demostración, para producción conviene uno propio), `ROUTING_API_KEY` (opcional), `ROUTING_TIMEOUT_SECONDS` (por defecto 4), `ROUTING_FALLBACK_URLS` (respaldos OSRM separados por coma; por defecto `https://routing.openstreetmap.de/routed-car`, el de openstreetmap.org, gratis para uso moderado; vacío = sin respaldo) y `ORS_API_KEY` (opcional: clave gratis de [OpenRouteService](https://openrouteservice.org), unas 2000 rutas por día; queda solo en el backend).

Nunca subir `.env` al repositorio ni secretos a `render.yaml`.

## Cloudinary
Las imágenes persistentes del marketplace se almacenan en Cloudinary; PostgreSQL guarda URL segura y `public_id`. En producción no se depende del filesystem local de Render.

## Migraciones
```bash
alembic upgrade head
```
No se ejecutan operaciones destructivas automáticamente.

La migración `0005_performance_indexes` agrega índices sobre las foreign keys y `orders.created_at` (PostgreSQL no indexa las FKs automáticamente). Es idempotente: solo crea los índices que falten.

## Tests
```bash
pip install -r requirements.txt pytest httpx
python -m pytest -q
```
Corren sobre SQLite (no necesitan PostgreSQL): recorren las páginas públicas, el carrito, el checkout, el panel admin y la cadena completa de migraciones de Alembic.

## Rendimiento
- Respuestas comprimidas con GZip y archivos de `/static` cacheados un año (se versionan con `?v=` en cada deploy).
- Las colecciones (horarios, productos, modificadores) se cargan con `selectinload` para no multiplicar filas, y los listados se limitan en la base de datos.
- Los endpoints del carrito son síncronos (corren en el threadpool), así una consulta lenta no bloquea al resto de los requests.

## Errores (Sentry)
Con `SENTRY_DSN` cargada, el backend reporta a Sentry las excepciones no manejadas y los `logger.error` (por ejemplo, fallas al mandar notificaciones push), con la versión desplegada (`app/services/monitoring.py`). No se envían datos personales: ni cuerpos de requests (nombre, teléfono, dirección), ni cookies, ni el token `?t=` de seguimiento. La app móvil tiene su propio proyecto de Sentry (ver [mobile/README.md](mobile/README.md#errores-sentry)).

## Trappi AI (asistente para clientes)
Chat en la app (botón "✨ Preguntale a Trappi AI" en Inicio) y en la web (`/asistente`, link "✨ Trappi AI" en el menú). Busca y recomienda comercios y productos, arma el carrito y consulta los pedidos del cliente, **solo con datos reales de Trappi**.

```
Cliente (app / web) → /api/v1/ai/chat · /api/ai/chat → app/ai/assistant.py (modelo) → app/ai/tools.py (herramientas) → servicios de Trappi → base de datos
```

- **La IA no toca la base de datos.** Solo puede pedir herramientas (`app/ai/client_tools.py`), y el backend valida todo: comercio visible y de la ciudad, producto activo y con stock, local abierto, opciones obligatorias, precio actual, cantidades (1 a 20), carrito de un solo comercio (para reemplazarlo tiene que confirmarlo el cliente) y que el pedido sea del usuario autenticado. No puede hacer ni pagar pedidos: el cliente los confirma en "Mi pedido".
- **Herramientas del cliente**: `buscar_comercios`, `buscar_productos`, `buscar_promociones`, `ver_comercio`, `ver_producto` (disponibilidad y opciones), `ver_carrito`, `agregar_al_carrito`, `actualizar_cantidad`, `eliminar_del_carrito`, `mis_pedidos` y `consultar_pedido` (estas dos, solo con sesión y solo pedidos propios).
- **Recomendaciones**: abiertos y con envío primero, valoración ponderada por cantidad de reseñas, cercanía, demora, precio, promociones, horario y lo que el cliente ya pidió.
- **Sin inventar**: las reglas del modelo lo prohíben, y además la respuesta trae **tarjetas** con los comercios y productos reales que devolvieron las herramientas (la app las muestra con los mismos componentes del catálogo).
- **Privacidad**: el modelo no recibe nombre, teléfono, email, dirección ni coordenadas (las distancias las calcula el servidor). Las conversaciones no se guardan: el estado viaja firmado entre el cliente y el servidor (12 horas).
- **Límites**: **Configuración → Trappi AI**: prender o apagar, mensajes por hora por cliente (30) y mensaje de bienvenida. Si el modelo no responde, contesta en "modo básico" con una búsqueda común.
- **Próximas etapas**: cada herramienta declara su `audience` (`cliente`, `comercio`, `repartidor`, `admin`); las de comercios (más vendidos, ventas del día, promociones sugeridas) y administración se agregan con su contexto y permisos sin tocar el asistente. Cuando crezca el tráfico, `app/ai` se puede separar como microservicio.

### Recomendado para vos
`app/services/recommendations.py` arma en el momento el gusto de cada cliente con **sus propios** pedidos: productos que repite, comercios, categorías y rubros, rango de precios, franja horaria (a qué hora pide y qué pide a esa hora), cada cuánto compra, favoritos, calificaciones (si calificó mal un local, no se lo ofrece) y ubicación (si llega y a qué distancia). Los pedidos recientes pesan más (vida media de 60 días). No guarda un perfil aparte ni usa datos de otros clientes. Cada producto sale con el motivo real ("Lo pediste 3 veces", "Te gusta pizzas", "Lo que solés pedir a la noche").
- Se muestra en el inicio de la web y de la app (`GET /api/v1/recommendations`, con la cuenta) y Trappi AI lo usa con la herramienta `recomendados_para_mi`.
- Sin cuenta o sin pedidos no aparece. El cliente lo apaga desde "Mi cuenta" (`client_accounts.personalize`, migración 0025).

### El modelo (no queda atado a un proveedor)
`app/ai/providers.py` tiene `OllamaProvider` (modelos abiertos en un servidor propio) y `OpenAICompatibleProvider` (cualquier API estilo OpenAI). Se cambia con variables de entorno:

| Opción | Variables | Costo |
| --- | --- | --- |
| Ollama propio (Qwen, Llama, Mistral) | `AI_PROVIDER=ollama` `AI_BASE_URL=http://<servidor>:11434` `AI_MODEL=qwen2.5:7b` | El servidor (sin costo por consulta) |
| **Servidor propio + Cloudflare Tunnel y Access** (carpeta [`ai-server/`](ai-server/README.md)) | `AI_PROVIDER=ollama` `AI_BASE_URL=https://ia.<tu-dominio>` `AI_CF_ACCESS_CLIENT_ID=...` `AI_CF_ACCESS_CLIENT_SECRET=...` | El servidor (o nada con Oracle Free o tu PC); sin puertos abiertos |
| Cloudflare Workers AI (modelos abiertos en Cloudflare, sin servidor) | `AI_PROVIDER=openai` `AI_BASE_URL=https://api.cloudflare.com/client/v4/accounts/<id>/ai/v1` `AI_MODEL=@cf/qwen/qwen3-30b-a3b-fp8` `AI_API_KEY=<token con permiso Workers AI>` | 10.000 neurons gratis por día; después USD 0,051 por millón de tokens de entrada y USD 0,335 de salida (este modelo) |
| API compatible (OpenAI, Groq, OpenRouter, Together…) | `AI_PROVIDER=openai` `AI_BASE_URL=https://.../v1` `AI_MODEL=...` `AI_API_KEY=...` | Por consulta (varias tienen plan gratis con modelos abiertos) |

- El modelo tiene que soportar **herramientas (tool calling)**: en Ollama, `qwen2.5:7b` (recomendado: buen español), `qwen3:8b`, `llama3.1:8b` o `mistral-nemo`. `qwen2.5:3b` es más rápido pero se equivoca más.
- **Render no puede correr el modelo**: no tiene GPU y la memoria no alcanza. Ollama va en otro servidor (un VPS con 8 GB o más de RAM, o una PC propia expuesta con un túnel). En CPU un modelo de 7B tarda varios segundos por respuesta; con GPU es mucho más rápido.
- Lo más simple para un servidor propio es [`ai-server/`](ai-server/README.md): Docker con Ollama y Cloudflare Tunnel, protegido con Cloudflare Access (solo entra Trappi). **No dejes el puerto 11434 de Ollama abierto a internet**: no tiene contraseña.

## Herramientas para que el local crezca

- **Compartí tu local** (inicio del panel): link con vista previa para WhatsApp, Instagram y Facebook (`/tienda/<local>/compartir.png`, 1200x630, se arma sola con el nombre, rubro y valoración), botón para compartir por WhatsApp, descargar la imagen y el QR para imprimir.
- **Tarjeta de sellos** (Cupones): cada pedido entregado de un cliente con cuenta suma un sello; al completarla gana un descuento personal que se aplica solo en su próximo pedido (vence a los 60 días). **La paga el local.** El pedido que canjea el premio no suma sello y, si se cancela, el premio vuelve.
- **Resumen semanal por mail** (lunes desde las 9): ventas contra la semana anterior, ticket promedio, el día con más pedidos, lo más vendido, reseñas (y las malas sin responder) y lo que entró por WhatsApp. Usa el mismo envío de emails que el código para entrar; se apaga en Comandas → Avisos o con el link del mail.

## Para los clientes: reclamos, Trappi instalado y amigos

- **Reclamos** ("¿Tuviste un problema con tu pedido?" en el seguimiento): quien hizo el pedido cuenta qué pasó, con foto opcional, hasta 48 h después de recibirlo. El local lo ve en **Panel → Reclamos** y contesta o da un descuento suyo; Trappi además puede dar Puntos Trappi o anotar un reintegro por Mercado Pago (que se hace desde el pedido: el reclamo no mueve plata). Al cliente le llega la respuesta por mail.
- **Trappi instalable desde la web** (sin la app): íconos para Android e iPhone, un cartel de "Instalá Trappi" (en iPhone explica "Compartir → Agregar a inicio"), pantalla sin conexión y **avisos del pedido** en el celular ("Avisarme" en el seguimiento: confirmado, listo, en camino). Son notificaciones web, gratis; en iPhone funcionan con Trappi agregado a inicio.
- **Invitá a un amigo** (Configuración → Puntos, apagado de arranque): cada cliente tiene su link en Mi cuenta; cuando un amigo crea su cuenta con ese link y recibe su primer pedido, los dos ganan puntos. Solo cuentas nuevas y con tope de premios por mes para quien invita.

## Agente de WhatsApp de cada local

Cada local puede tener un agente que atiende **su propio WhatsApp**: le muestra al cliente solo el menú de ese local, arma el pedido (también **programado** si el local está cerrado) y le manda un link para confirmar y pagar en Trappi. El pedido entra a Comandas como cualquier otro (`origin='whatsapp'`) y los avisos de estado ("confirmó", "en camino") le llegan al cliente por el mismo chat.

- **Lo habilita el superadmin por comercio** en **Panel → WhatsApp con agente**. Sin eso el local no ve nada (ni el menú ni la página). Ahí también ve qué locales están conectados y puede probarlo con el número de prueba de Trappi (`WHATSAPP_CLOUD_TOKEN` y `WHATSAPP_CLOUD_PHONE_ID`).
- **Cobro en pesos, sin dólares para el local (recomendado):** el número del local se da de alta en la **cuenta de WhatsApp de Trappi** y el superadmin lo conecta con su *Phone number ID* (Panel → WhatsApp con agente → el comercio). Trappi le paga a Meta con su tarjeta y al local se le cobra **por cada mensaje que sale** por su WhatsApp, en pesos: un movimiento por día en su liquidación ("WhatsApp 28/10: 40 mensajes × $25"). El cargo general está en Configuración → WhatsApp con agente y cada local puede tener el suyo. El local ve en su panel cuánto lleva en el mes. Las respuestas dentro de las 24 h desde que escribió el cliente Meta no las cobra, así que el cargo es casi todo ganancia de Trappi.
- **O el local conecta su propio número** con el botón **Conectar WhatsApp** (registro insertado de Meta) (en ese caso paga él a Meta): entra con su cuenta de Meta y elige el número. Trappi nunca le pide claves; el código que devuelve Meta se cambia por el token del lado del servidor y se guarda **cifrado**. **Lo que cobra Meta lo paga el local** con la tarjeta de su cuenta de Meta.
- **El agente no puede** confirmar ni cancelar pedidos, cobrar, dar descuentos ni cambiar precios: solo usa las herramientas de `app/ai/wa_tools.py` (menú, producto, carrito, horarios, preparar el link, pasar a una persona, estado del pedido), todas limitadas a ese local.
- **El dueño atiende cuando quiere**: ve todas las charlas, toca **Tomar el chat** (el agente se calla en esa charla) y **Devolver al agente**. Si el cliente pide una persona o el agente no sabe responder (por ejemplo "¿tienen sin TACC?"), la charla pasa sola al dueño.
- **Avisos al dueño** (notificación web, gratis; los elige en la misma página): pedido nuevo por WhatsApp (o programado), el cliente pide una persona, el agente no supo responder, y el resumen del día suma las charlas y ventas por WhatsApp.
- Reglas de Meta: las respuestas libres solo salen dentro de las **24 h** desde el último mensaje del cliente. Después hay que esperar que vuelva a escribir.
- Usa el mismo modelo que Trappi AI (`AI_PROVIDER`…). Sin modelo, el agente no inventa: saluda, avisa que responde alguien del local y le pasa la charla al dueño.

**Variables en Render** (nunca en el repo):

| Variable | Para qué |
|---|---|
| `META_APP_ID`, `META_APP_SECRET` | La app de Trappi en Meta for Developers (Trappi como proveedor tecnológico). El secreto firma los avisos de Meta: sin él no se acepta ningún mensaje. |
| `WHATSAPP_VERIFY_TOKEN` | Texto que vos inventás y ponés en Meta al configurar el webhook `https://trappi.com.ar/api/whatsapp/webhook` (campo `messages`). |
| `WHATSAPP_SIGNUP_CONFIG_ID` | La configuración del registro insertado (Embedded Signup) de WhatsApp en la app de Meta. |

Para que los locales puedan conectar su número, Meta tiene que verificar a Trappi como empresa y aprobar la app (permisos `whatsapp_business_management` y `whatsapp_business_messaging`). Mientras tanto se prueba con el número de prueba de Trappi.

### Por Bird (sin app propia en Meta)

Bird es proveedor oficial de WhatsApp: la app aprobada en Meta la pone Bird. Es el mismo agente; solo cambia por dónde entran y salen los mensajes. Trappi le paga a Bird y al local se le cobra por mensaje, en pesos, en su liquidación (igual que con el número en la cuenta de Trappi).

| Variable (solo en Render) | Para qué |
|---|---|
| `BIRD_API_KEY` | Clave del workspace de Bird de Trappi (`bk_us1_…` o `bk_eu1_…`), con permiso para mandar WhatsApp y leer los números. |
| `BIRD_WEBHOOK_SECRET` | El secreto (`whsec_…`) del webhook que creás en Bird con el evento `whatsapp.received` hacia `https://trappi.com.ar/api/whatsapp/bird`. Sin él no se acepta ningún mensaje. |

Para conectar un local: en el panel de Bird, *WhatsApp → Números → Nuevo número → Seguir usando la app Business*. El dueño entra con su cuenta de Meta y escanea el QR desde su WhatsApp Business, así sigue usándolo en el celular. Cuando Bird lo muestra *Conectado*, en Trappi: *WhatsApp → el comercio → Conectar por Bird*, con el número. Trappi verifica en Bird que esté conectado.

## Trappi Mandados

El cliente manda algo de una dirección a otra (llaves, documentos, un paquete) con los repartidores de la flota de Trappi.

- **Se prende en** Configuración → Apps → *Mandados activo*. Solo aparece donde hay zonas de la flota: las dos direcciones tienen que estar dentro.
- **Precio:** lo calcula el servidor con las mismas zonas y tarifas que el envío de un pedido, desde donde se retira hasta donde se entrega.
- **Cómo funciona por dentro:** es un pedido de un local interno "Trappi Mandados" por ciudad (inactivo, no aparece en la app, sin comisión) con su propia dirección de retiro. Queda listo al pedirlo, se le ofrece al repartidor más cercano al retiro y se sigue en vivo como cualquier pedido.
- **Seguridad:** quien recibe le da al repartidor el código de 4 números (el cliente se lo manda desde la app con el link de seguimiento).
- **Pago:** en efectivo al repartidor al entregar (entra en su caja como cualquier pedido en efectivo), o con **Mercado Pago** si en *Panel → Mandados* se conectó la cuenta de Mercado Pago de Trappi al local interno de la ciudad. Hasta que el pago se aprueba, el mandado no sale a buscar repartidor; si no se paga a tiempo, se cancela solo.

## Pedí desde tu mesa (QR por mesa)

El cliente sentado en el local escanea el QR de su mesa, pide desde el celular y el pedido entra al local con la mesa ("🍽 Mesa 3") en Comandas, Pedidos y el seguimiento. No pregunta envío, dirección ni horario.

- **Lo habilita Trappi por comercio:** Caja → Funciones de la caja → *Mesas* + *Pedí desde tu mesa*.
- **El local imprime los QR** en Caja → Salón → **Imprimir QR de las mesas** (una tarjeta por mesa). Si alguien se lleva uno, "Cambiar QR" deja de hacer andar el viejo.
- **Comisión propia, más chica que la de la app:** al cliente lo trajo el local. General en Configuración → Caja (*Comisión por pedido desde la mesa*, arranca en 3 %) y por local en Caja → Condiciones. Se cobra sobre los productos, queda fija en el pedido al crearlo y entra a la liquidación como la comisión de cualquier pedido.
- La mesa queda anotada en el navegador por 4 horas (después hay que volver a escanear). "No estoy en el local" vuelve al pedido normal, con su comisión de siempre.

## Menú en 3D: "Ver en tu mesa"

El cliente toca **🧊 3D · Ver en tu mesa** en un plato, lo gira con el dedo y, desde el celular, lo pone sobre su mesa con la cámara (realidad aumentada) del tamaño real. Funciona desde el navegador, sin instalar nada: Android (Scene Viewer / WebXR), iPhone (Quick Look) y PC (solo girarlo).

- **Lo habilita Trappi por comercio** en **Menú en 3D** (superadmin). Sin eso el local no ve la opción y el cliente no ve nada.
- **El local sube el modelo de cada plato** en **Menú en 3D**: el `.glb` (obligatorio, anda en todos lados; en iPhone el visor lo convierte solo) y, si quiere, el `.usdz` que da la app para iPhone. Antes de mostrarlo lo ve girando con su medida (avisa si no parece del tamaño real) y lo prende o apaga plato por plato.
- **Cómo escanear gratis:** RealityScan o KIRI Engine en el celular, el plato recién servido, luz pareja, 2 o 3 vueltas alrededor. Exportar en GLB (y USDZ), texturas de 2K. Quedan bien hamburguesas, pizzas, tortas y postres; lo brilloso o transparente (bebidas, sopas, salsas) se escanea mal.
- **Revisión de los archivos:** se comprueba que sean GLB (glTF 2.0) o USDZ de verdad, de hasta 10 MB (el límite gratis de Cloudinary), con todo adentro (sin texturas en otros sitios) y sin compresión Draco/Meshopt/KTX2 (pedirían bajar decodificadores de afuera).
- **Costo $0:** el visor ([model-viewer](https://modelviewer.dev) de Google, Apache 2.0) está copiado en `app/static/vendor/model-viewer` y solo se descarga cuando el cliente toca "3D"; los archivos se guardan en Cloudinary como "raw" (carpeta `pidomix/models`).

## Cuentas de clientes (código por email)
Para pedir (web y app) el cliente entra con **un código de 6 números que le llega por email** (sin contraseñas): el email queda verificado y cada pedido queda atado a una cuenta (`orders.account_id`). Se puede apagar en **Configuración → Clientes y datos legales → Pedir cuenta para hacer pedidos**. Mientras el envío de emails no esté configurado se sigue pidiendo sin cuenta, para no frenar las ventas (el panel lo avisa en **Clientes**).

- **Mi cuenta** (`/cuenta` en la web, pestaña **Cuenta** en la app): datos de contacto, pedidos de todos los dispositivos, cerrar sesión (también en todos lados) y **eliminar la cuenta** (lo pide la ley y Google Play). Al eliminarla, los pedidos quedan para la contabilidad sin el enlace a la cuenta.
- **Bloquear** una cuenta (pedidos falsos, fraude): superadmin, en **Clientes → Cuentas de clientes**. No puede pedir ni volver a entrar, y se cierran sus sesiones. Queda en la auditoría.
- **Código por email**: vence a los 10 minutos y sirve una sola vez; pedir uno nuevo anula el anterior. En la sesión solo queda su HMAC (con la clave del servidor), nunca el código. Límites: 3 códigos cada 10 minutos por email y 10 por hora por IP; 5 intentos fallidos cada 10 minutos por email (después hay que esperar y pedir otro).
- **La app** abre el navegador del sistema en `/ingresar?app=1` (las mismas pantallas de la web; la 1.4 y la 1.5 abren `/ingresar/google?app=1`, que ahora solo redirige ahí), vuelve por `trappi://auth` con un código de un solo uso (3 minutos) y lo cambia por su token (90 días, en el almacenamiento seguro del teléfono) mostrando el verifier de PKCE. Una app vieja que pide sin token recibe "actualizá la app".

### Control de clientes (superadmin)
En **Clientes → Cuentas de clientes → Ver ficha** el superadmin ve todo lo que Trappi tiene de un cliente, para seguridad y fraude:
- **Datos**: email (verificado con código), nombre, teléfono (con link a WhatsApp), dirección, alta, último ingreso con su IP, cantidad de ingresos (web y app) y versión de los términos que aceptó.
- **Resumen**: pedidos, entregados, cancelados, gastado, ticket promedio y entregas fallidas.
- **Pedidos**: todos, con comercio, estado, total, pago, nombre y teléfono que usó, dirección, y si se hizo desde la web o la app con su IP (`orders.origin` y `orders.ip`, migración 0024).
- **Teléfonos, direcciones e IPs** que usó, con cuántas veces y la última.
- **Cuentas relacionadas**: otras cuentas con el mismo teléfono o que entraron o pidieron desde la misma IP (ojo: una IP puede ser la misma red, no siempre la misma persona).
- **Actividad**: altas, ingresos, bloqueos, sesiones cerradas y **quién miró la ficha o descargó sus datos** (todo queda en la auditoría).
- **Acciones**: bloquear o desbloquear con motivo, **cerrar todas sus sesiones** (web y app) y **descargar sus datos en JSON** (pedido de acceso de la Ley 25.326, o para una denuncia).

Los comercios no ven la ficha ni las cuentas: solo los pedidos que les hicieron.

### Configurar el envío de emails (código para entrar)
Recomendado para empezar: **Brevo** (gratis hasta 300 emails por día, no hace falta dominio propio).
1. Creá la cuenta en [brevo.com](https://www.brevo.com/) (plan Free).
2. **Senders, domains & dedicated IPs → Senders → Add a sender**: nombre "Trappi" y el email desde el que salen los códigos (puede ser tu Gmail). Confirmalo con el email que te llega.
3. **SMTP & API → API Keys → Generate a new API key**. Copiala (se ve una sola vez).
4. En Render (Environment):
   ```
   EMAIL_PROVIDER=brevo
   EMAIL_API_KEY=<la clave de Brevo>
   EMAIL_FROM=<el email del paso 2>
   ```
   Guardá y esperá el redespliegue. La clave va solo en Render, nunca en el repositorio.
5. En el panel, **Configuración → Probar envío de email**: te dice qué variable falta o qué respondió el proveedor (por ejemplo, si Brevo bloqueó la IP de Render) y te manda un email de prueba. Después probá en `/ingresar`: poné tu email, te llega el código y entrás.
6. Si Brevo responde "unrecognised IP address": en Brevo → **Security → Authorized IPs**, desactivá el bloqueo (Render cambia de IP).

Con un remitente Gmail algunos códigos pueden caer en spam. Cuando tengas dominio propio (por ejemplo `trappi.com.ar`), verificalo en Brevo (**Domains → Add a domain**, con los registros DNS que te da) y usá `EMAIL_FROM=hola@trappi.com.ar`: llegan mucho mejor. Otras opciones: `EMAIL_PROVIDER=resend` (pide dominio propio; 3.000 por mes gratis) o `EMAIL_PROVIDER=smtp` con `SMTP_HOST`, `SMTP_PORT` (587), `SMTP_USER` y `SMTP_PASSWORD`.

## Términos, privacidad y arrepentimiento
- `/terminos`, `/privacidad` y `/arrepentimiento`, con links en el pie de la web, en la pantalla de ingreso y en la app. El pie también tiene el link de Defensa de las y los consumidores.
- Los datos del titular (razón social, CUIT, domicilio, email legal, tribunales) se cargan en **Configuración → Clientes y datos legales**; mientras falten, el panel lo avisa en **Clientes**.
- **Botón de arrepentimiento** (Res. 424/2020): el cliente completa el formulario y recibe al instante un código de trámite (`ARR-XXXXXX`). Los pedidos aparecen en **Clientes → Pedidos de arrepentimiento** para responderlos y marcarlos resueltos.
- La versión de los textos es `TERMS_VERSION` en `app/services/accounts.py`: cada cuenta guarda cuál aceptó. Si cambiás los textos, actualizá esa fecha.
- **Los textos son un modelo: hacelos revisar por un abogado** antes de publicarlos. También corresponde inscribir la base de datos de clientes en el Registro Nacional de Bases de Datos de la Agencia de Acceso a la Información Pública.

## Seguridad del panel
- **Verificación en dos pasos** (códigos de 6 números de Google Authenticator, Microsoft Authenticator, Authy, etc.). Obligatoria para el superadmin en producción: al entrar, si no la tiene, tiene que configurarla antes de usar el panel. Los locales la pueden activar en **Mi cuenta**. Al activarla se muestran 10 códigos de recuperación una sola vez; cada uno sirve una vez. El secreto se guarda cifrado y cada código se puede usar una sola vez.
  - Si alguien perdió el celular y los códigos: el superadmin se la quita desde **Usuarios** ("Quitar dos pasos").
  - Si el que la perdió es el superadmin: desde la consola de Render (el servicio → Shell) `python -m app.reset_2fa <email>`. Al volver a entrar la configura de nuevo. Queda en la auditoría.
  - Cambiar `FIELD_ENCRYPTION_KEY` (o `SECRET_KEY` sin ella) deja ilegibles los secretos: hay que entrar con un código de recuperación o usar el comando.
- **Token CSRF**: cada formulario del panel lleva un token de la sesión y se rechaza cualquier envío sin él, o que venga de otro sitio (`app/services/csrf.py`). En las plantillas nuevas: `{{ csrf_input() }}` dentro de cada `<form method="post">`.
- **Encabezados de seguridad** en todas las respuestas: Content-Security-Policy (solo scripts propios, no se puede meter el sitio dentro de otra página), X-Frame-Options, nosniff, Referrer-Policy y Permissions-Policy. En producción además HSTS (solo HTTPS). El panel no queda guardado en el navegador (`Cache-Control: no-store`).
- **Sesiones**: cambiar la contraseña, activar o quitar los dos pasos, o desactivar un usuario cierra sus sesiones en los otros dispositivos. En **Mi cuenta** hay un botón para cerrarlas a mano. Al desplegar este cambio se cierran una vez todas las sesiones abiertas del panel.

## Límites de intentos (rate limiting)
Usa la IP real del cliente que manda Cloudflare (`CF-Connecting-IP`). Render publica el servicio detrás de Cloudflare, así que la IP de la conexión es la del proxy y la comparten todos los clientes.

Los intentos de ingreso se guardan en la base (tabla `auth_attempts`): no se reinician al desplegar y valen para todas las instancias.
- Login del panel: 5 intentos fallidos cada 5 minutos por IP y cuenta, y 20 cada 15 minutos por cuenta.
- Código de dos pasos: 5 incorrectos cada 5 minutos por usuario.
- App de repartidores: 8 logins fallidos cada 10 minutos; PIN de entrega y código de retiro con su límite por pedido.
- Pedidos nuevos (web y app): 20 cada 10 minutos por IP.

En memoria, por proceso (se consultan en cada pedido y no vale la pena escribir en la base):
- General: 300 consultas por minuto por IP en `/api` y otras 300 en la web. El panel `/admin` y `/static` no cuentan. El exceso recibe un 429 con `Retry-After`.
- `/health/ip` muestra qué IP está usando el servidor para quien consulta. Sirve para verificar que llegue la de Cloudflare.

Con un dominio propio en Cloudflare se puede sumar una regla de rate limiting en el borde (Security → WAF → Rate limiting rules), para frenar ataques antes de que lleguen a Render.

## Seed demo
Ejecutar después de aplicar migraciones:
```bash
python -m app.seed
```

## Próxima evolución
Quedan para más adelante: pagos automáticos a comercios y repartidores (necesitan una integración de transferencias aprobada; hoy se liquida y se carga el comprobante).
