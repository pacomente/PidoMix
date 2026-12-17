"""Rentabilidad: cuánto gana (o pierde) Trappi en cada pedido y el tablero financiero por período.

Todo sale de los números que ya guarda cada pedido (plans.breakdown) y del libro de movimientos:
nada se edita desde acá, solo se calcula y se muestra.

Ganancia de Trappi en un pedido entregado =
    comisión  (+ lo que cobró de envío − pago al cadete − costo operativo, si repartió la flota)
La comisión de Mercado Pago la paga el comercio y los cupones los pone cada comercio: no restan a Trappi.
Los pedidos cancelados también pueden costar: el viaje que se le paga igual al cadete y los reintegros.
"""
from collections import defaultdict
import math
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload, selectinload

from ..models import City, LedgerEntry, Order, OrderItem, OrderStatus, Store, SubscriptionPayment
from . import plans
from .formatting import money as fmt
from .store_hours import LOCAL_TZ, local_now, to_local

ZERO = Decimal('0.00')
BREAK_EVEN = Decimal('1.00')  # menos de $1 de diferencia: "sin ganancia"


def order_profit(order: Order, goods: Decimal | None = None) -> dict:
    """Ganancia de Trappi en un pedido, con el detalle y las causas si dio pérdida o casi nada.
    `goods`: en los pedidos del Market (la mercadería es de Trappi), lo que deja la mercadería: lo que se le anota al local menos el costo."""
    b = plans.breakdown(order)
    profit = b['trappi_income'] + (goods or ZERO)
    total = b['total']
    collected = b['fee_customer'] + b['fee_merchant'] if b['fleet'] else ZERO
    courier = (b['expected_courier_pay'] or ZERO) if b['fleet'] else ZERO
    causes = []
    if b['fleet']:
        if b['fee_trappi'] > 0:
            causes.append(f'Trappi puso {fmt(b["fee_trappi"])} del envío')
        if courier > collected:
            causes.append(f'Al cadete se le paga {fmt(courier - collected)} más de lo que se cobró de envío')
        if b['operating_cost'] > 0 and profit < BREAK_EVEN:
            causes.append(f'Costo operativo: {fmt(b["operating_cost"])}')
    if goods is not None:
        if goods <= 0:
            causes.append(f'La mercadería dejó {fmt(goods)}: revisá el precio de costo')
    elif b['commission'] <= 0:
        causes.append('Sin comisión en este pedido')
    status = 'loss' if profit <= -BREAK_EVEN else ('even' if profit < BREAK_EVEN else 'gain')
    return {
        'breakdown': b, 'profit': profit, 'status': status, 'causes': causes if status != 'gain' else [],
        'margin_pct': (profit / total * 100).quantize(Decimal('0.1')) if total > 0 else None,
        'commission': b['commission'], 'shipping_collected': collected, 'courier_pay': courier, 'operating_cost': b['operating_cost'] if b['fleet'] else ZERO,
        'logistics_margin': b['logistics_margin'], 'fleet': b['fleet'], 'order': order, 'goods': goods,
    }


# ---------- períodos ----------

PERIODS = {'hoy': 'Hoy', '7d': 'Últimos 7 días', '30d': 'Últimos 30 días', '90d': 'Últimos 90 días', 'mes': 'Este mes', 'mes-anterior': 'Mes anterior'}


@dataclass
class Period:
    key: str
    label: str
    start: datetime  # UTC naive, como created_at
    end: datetime
    days: int

    def previous(self) -> 'Period':
        length = self.end - self.start
        return Period(self.key, 'período anterior', self.start - length, self.start, self.days)


def _utc(d: datetime) -> datetime:
    """Hora local (Argentina) -> UTC sin zona, como se guarda created_at."""
    return d.astimezone(timezone.utc).replace(tzinfo=None)


def period(key: str = '30d', now: datetime | None = None) -> Period:
    """Período en días locales. `now` (UTC sin zona) solo para los tests."""
    now_l = now.replace(tzinfo=timezone.utc).astimezone(LOCAL_TZ) if now else local_now()
    today = now_l.replace(hour=0, minute=0, second=0, microsecond=0)
    if key not in PERIODS:
        key = '30d'
    if key == 'hoy':
        start, end = today, today + timedelta(days=1)
    elif key in ('7d', '30d', '90d'):
        n = int(key[:-1])
        start, end = today - timedelta(days=n - 1), today + timedelta(days=1)
    elif key == 'mes':
        start = today.replace(day=1)
        end = today + timedelta(days=1)
    else:  # mes anterior
        first = today.replace(day=1)
        start = (first - timedelta(days=1)).replace(day=1)
        end = first
    return Period(key, PERIODS[key], _utc(start), _utc(end), max(1, round((end - start).total_seconds() / 86400)))


# ---------- resumen ----------

@dataclass
class Bucket:
    orders: int = 0
    gmv: Decimal = ZERO          # lo que pagaron los clientes
    products: Decimal = ZERO
    commission: Decimal = ZERO
    shipping_collected: Decimal = ZERO
    courier_pay: Decimal = ZERO
    operating_cost: Decimal = ZERO
    logistics_margin: Decimal = ZERO
    profit: Decimal = ZERO       # ganancia de Trappi en pedidos entregados
    loss_orders: int = 0
    loss_amount: Decimal = ZERO
    points_trappi: Decimal = ZERO  # la parte de los Puntos Trappi que pone Trappi (ya restada de profit)
    voucher: Decimal = ZERO        # descuentos de retención (los pone Trappi, ya restados de profit)
    table_orders: int = 0          # pedidos desde la mesa (QR)
    table_commission: Decimal = ZERO
    caja: Decimal = ZERO           # Trappi Caja: comisiones + abono − puntos que pone Trappi (por día, para el gráfico)
    goods: Decimal = ZERO          # Trappi Market: lo que deja la mercadería (ya sumado en profit)

    def add(self, p: dict) -> None:
        b = p['breakdown']
        self.orders += 1
        self.gmv += b['total']
        self.products += b['products']
        self.commission += p['commission']
        self.shipping_collected += p['shipping_collected']
        self.courier_pay += p['courier_pay']
        self.operating_cost += p['operating_cost']
        self.logistics_margin += p['logistics_margin']
        self.profit += p['profit']
        self.points_trappi += b['points_trappi']
        self.voucher += b['voucher']
        self.goods += p.get('goods') or ZERO
        if getattr(p.get('order'), 'table_name', None):
            self.table_orders += 1
            self.table_commission += p['commission']
        if p['status'] == 'loss':
            self.loss_orders += 1
            self.loss_amount += p['profit']

    @property
    def avg_ticket(self) -> Decimal:
        return (self.gmv / self.orders).quantize(Decimal('0.01')) if self.orders else ZERO

    @property
    def take_rate(self) -> Decimal | None:
        return (self.profit / self.gmv * 100).quantize(Decimal('0.1')) if self.gmv else None


@dataclass
class Summary:
    period: Period
    total: Bucket = field(default_factory=Bucket)
    by_day: dict = field(default_factory=dict)       # date -> Bucket
    by_store: dict = field(default_factory=dict)     # store_id -> Bucket
    by_city: dict = field(default_factory=dict)      # city_id -> Bucket
    store_names: dict = field(default_factory=dict)
    city_names: dict = field(default_factory=dict)
    cancelled: int = 0
    cancelled_cost: Decimal = ZERO   # viajes pagados y reintegros de pedidos cancelados
    subscriptions: Decimal = ZERO    # abonos mensuales cobrados en el período
    caja_sales: int = 0              # Trappi Caja: ventas del mostrador (sin anuladas)
    caja_gmv: Decimal = ZERO
    caja_commission: Decimal = ZERO  # comisión de Trappi por cada venta (neto de anuladas)
    caja_fees: Decimal = ZERO        # abono mensual de la caja
    caja_points: Decimal = ZERO      # parte de los Puntos Trappi que pone Trappi en el mostrador
    market_caja_sales: int = 0       # Trappi Market: ventas en su propia caja (mostrador)
    market_caja_gmv: Decimal = ZERO
    market_caja_goods: Decimal = ZERO  # lo que deja esa mercadería: cobrado − comisión de la caja − costo
    market_orders: int = 0           # Trappi Market (el local propio): pedidos entregados
    market_sales: Decimal = ZERO     # productos vendidos (sin envío, con descuentos)
    market_store_net: Decimal = ZERO  # lo que el sistema le anota al local (ventas − comisión − su parte de puntos y del cobro online)
    market_cogs: Decimal = ZERO      # costo de la mercadería vendida
    market_missing_cost: int = 0     # líneas vendidas sin precio de costo cargado (la ganancia sale de más)
    market_commission: Decimal = ZERO  # la comisión que el sistema le cobra al Market (Trappi a sí mismo)
    lines: list = field(default_factory=list)  # (order, profit) de cada pedido entregado

    @property
    def net(self) -> Decimal:
        """Resultado de Trappi en el período: pedidos (con la mercadería del Market) + abonos + Trappi Caja − lo que costaron los cancelados."""
        return self.total.profit + self.subscriptions + self.caja + self.market_caja_goods - self.cancelled_cost

    @property
    def market_own(self) -> Decimal:
        """Lo que deja la mercadería del Market (aparte de la comisión): es de Trappi. Ya está sumado en la ganancia de los pedidos."""
        return self.market_store_net - self.market_cogs

    @property
    def market_profit(self) -> Decimal:
        """Ganancia total del Market: lo de la mercadería más la comisión que el sistema le cobra (Trappi se la cobra a sí mismo)."""
        return self.market_own + self.market_commission


    @property
    def caja(self) -> Decimal:
        return self.caja_commission + self.caja_fees - self.caja_points

    @property
    def app_commission(self) -> Decimal:
        """Comisiones de los pedidos por la app y la web (sin la mesa)."""
        return self.total.commission - self.total.table_commission

    @property
    def cancel_rate(self) -> Decimal | None:
        n = self.total.orders + self.cancelled
        return (Decimal(self.cancelled) / n * 100).quantize(Decimal('0.1')) if n else None


def summarize(db: Session, p: Period, city_id: int | None = None, store_id: int | None = None, keep_lines: bool = False) -> Summary:
    scope = []
    if city_id:
        scope.append(Order.store_id.in_(select(Store.id).where(Store.city_id == city_id)))
    if store_id:
        scope.append(Order.store_id == store_id)
    s = Summary(period=p)
    day = p.start
    while day < p.end:  # todos los días, aunque no haya pedidos (para el gráfico)
        s.by_day[to_local(day).date()] = Bucket()
        day += timedelta(days=1)
    from . import verticals
    market_slug = verticals.market_slug()
    rows = db.scalars(select(Order).options(joinedload(Order.store), selectinload(Order.items).joinedload(OrderItem.product)).where(
        Order.status == OrderStatus.ENTREGADO, Order.created_at >= p.start, Order.created_at < p.end, *scope).order_by(Order.created_at)).all()
    for o in rows:
        market = bool(market_slug and o.store.slug == market_slug)
        goods = _market_order(s, o) if market else None
        pr = order_profit(o, goods)
        if market:
            s.market_commission += pr['commission']
        s.total.add(pr)
        s.by_day.setdefault(to_local(o.created_at).date(), Bucket()).add(pr)
        s.by_store.setdefault(o.store_id, Bucket()).add(pr)
        s.store_names[o.store_id] = o.store.name
        cid = o.store.city_id
        s.by_city.setdefault(cid, Bucket()).add(pr)
        if keep_lines:
            s.lines.append((o, pr))
    if s.by_city:
        s.city_names = {c.id: c.name for c in db.scalars(select(City).where(City.id.in_([c for c in s.by_city if c]))).all()}
    s.cancelled = db.scalar(select(func.count(Order.id)).where(Order.status == OrderStatus.CANCELADO, Order.created_at >= p.start,
                                                               Order.created_at < p.end, *scope)) or 0
    s.cancelled_cost = Decimal(db.scalar(select(func.coalesce(func.sum(LedgerEntry.amount), 0)).join(Order, Order.id == LedgerEntry.order_id).where(
        LedgerEntry.account == 'courier_earnings', LedgerEntry.kind.in_(('trip', 'reimbursement')), Order.status == OrderStatus.CANCELADO,
        Order.created_at >= p.start, Order.created_at < p.end, *scope)) or 0).quantize(Decimal('0.01'))
    subs = select(func.coalesce(func.sum(SubscriptionPayment.amount), 0)).where(
        SubscriptionPayment.status == 'pagado', SubscriptionPayment.paid_at >= p.start, SubscriptionPayment.paid_at < p.end)
    if city_id:
        subs = subs.where(SubscriptionPayment.store_id.in_(select(Store.id).where(Store.city_id == city_id)))
    if store_id:
        subs = subs.where(SubscriptionPayment.store_id == store_id)
    s.subscriptions = Decimal(db.scalar(subs) or 0).quantize(Decimal('0.01'))
    _caja(db, s, p, city_id, store_id)
    return s


def _market_order(s: 'Summary', o: Order) -> Decimal:
    """Pedido del Market: la mercadería es de Trappi. Devuelve lo que deja: lo que el sistema le anota al local, menos lo que costó."""
    b = plans.breakdown(o)
    s.market_orders += 1
    s.market_sales += b['products']
    s.market_store_net += b['store_net']
    cogs = ZERO
    for it in o.items:
        if it.sub_status == 'removed':
            continue  # no había: no se vendió
        unit = it.unit_cost if it.unit_cost is not None else (it.product.cost_price if it.product is not None else None)
        if unit is None:
            s.market_missing_cost += 1
            continue
        cogs += Decimal(unit) * it.quantity
    cogs = cogs.quantize(Decimal('0.01'))
    s.market_cogs += cogs
    return b['store_net'] - cogs


CAJA_KINDS = ('pos_commission', 'pos_fee', 'pos_points')


def _caja(db: Session, s: 'Summary', p: Period, city_id: int | None, store_id: int | None) -> None:
    """Trappi Caja desde el libro de movimientos (lo que de verdad se le cobra al local, con las anuladas descontadas):
    pos_commission y pos_fee los debe el local (monto negativo = ingreso de Trappi); pos_points lo pone Trappi."""
    from ..models import PosSale
    scope = []
    if city_id:
        scope.append(LedgerEntry.store_id.in_(select(Store.id).where(Store.city_id == city_id)))
    if store_id:
        scope.append(LedgerEntry.store_id == store_id)
    rows = db.execute(select(LedgerEntry.kind, LedgerEntry.amount, LedgerEntry.created_at).where(
        LedgerEntry.account == 'merchant', LedgerEntry.kind.in_(CAJA_KINDS), LedgerEntry.created_at >= p.start, LedgerEntry.created_at < p.end, *scope)).all()
    for kind, amount, at in rows:
        amount = Decimal(amount or 0)
        income = -amount  # para Trappi: lo que debe el local (negativo) suma; lo que pone Trappi (positivo) resta
        if kind == 'pos_commission':
            s.caja_commission += -amount
        elif kind == 'pos_fee':
            s.caja_fees += -amount
        else:
            s.caja_points += amount
        s.by_day.setdefault(to_local(at).date(), Bucket()).caja += income
    # por cuando se subió (como el libro): la caja puede vender sin internet y subir después
    sales = [PosSale.voided.is_(False), PosSale.created_at >= p.start, PosSale.created_at < p.end]
    if city_id:
        sales.append(PosSale.store_id.in_(select(Store.id).where(Store.city_id == city_id)))
    if store_id:
        sales.append(PosSale.store_id == store_id)
    n, gmv = db.execute(select(func.count(PosSale.id), func.coalesce(func.sum(PosSale.total), 0)).where(*sales)).one()
    s.caja_sales, s.caja_gmv = n or 0, Decimal(gmv or 0).quantize(Decimal('0.01'))
    _market_caja(db, s, sales)


def _market_caja(db: Session, s: 'Summary', sales: list) -> None:
    """Ventas del mostrador del Market: la mercadería es de Trappi. Lo que se cobró menos la comisión de la caja
    (esa ya está en Trappi Caja) y menos lo que costó la mercadería."""
    import json
    from ..models import PosSale
    from . import verticals
    slug = verticals.market_slug()
    if not slug:
        return
    rows = db.scalars(select(PosSale).join(Store, Store.id == PosSale.store_id).where(Store.slug == slug, *sales)).all()
    if not rows:
        return
    from ..models import Product
    ids = set()
    lines = []
    for sale in rows:
        items = json.loads(sale.items or '[]')
        lines.append((sale, items))
        ids |= {int(it['product_id']) for it in items if it.get('product_id') and it.get('unit_cost') is None}
    costs = {p.id: p.cost_price for p in db.scalars(select(Product).where(Product.id.in_(ids or [0]))).all()}
    for sale, items in lines:
        cogs = ZERO
        for it in items:
            unit = it.get('unit_cost')
            if unit is None and it.get('product_id'):
                c = costs.get(int(it['product_id']))  # ventas de antes de guardar el costo: el de hoy
                if c is not None:
                    unit = Decimal(c) * Decimal(it['grams']) / 1000 if it.get('grams') else c
            if unit is None:
                if it.get('product_id'):
                    s.market_missing_cost += 1
                continue
            cogs += Decimal(str(unit)) * int(it.get('quantity') or 1) * (-1 if it.get('return') else 1)  # cambio: la mercadería vuelve
        goods = Decimal(sale.total) - Decimal(sale.commission or 0) - cogs.quantize(Decimal('0.01'))
        s.market_caja_sales += 1
        s.market_caja_gmv += Decimal(sale.total)
        s.market_caja_goods += goods
        s.by_day.setdefault(to_local(sale.created_at).date(), Bucket()).caja += goods


def change(now: Decimal | int | None, before: Decimal | int | None) -> Decimal | None:
    """Variación % contra el período anterior (None si antes era 0)."""
    if now is None or before in (None, 0):
        return None
    return ((Decimal(now) - Decimal(before)) / abs(Decimal(before)) * 100).quantize(Decimal('0.1'))


def day_label(d: date) -> str:
    return f'{d.day:02d}/{d.month:02d}'


def break_even(db: Session, fixed_monthly: Decimal, now: datetime | None = None, city_id: int | None = None) -> dict | None:
    """Costo fijo contra lo que dejan los pedidos: cuánto deja un pedido (últimos 30 días), cuántos hacen falta por mes
    para cubrir el costo fijo y cómo viene este mes. None si no se cargó el costo fijo."""
    if not fixed_monthly or fixed_monthly <= 0:
        return None
    last = summarize(db, period('30d', now), city_id)
    month = summarize(db, period('mes', now), city_id)
    per_order = (last.total.profit / last.total.orders).quantize(Decimal('0.01')) if last.total.orders else None
    other = last.net - last.total.profit  # caja + abonos − cancelados de los últimos 30 días (la mercadería del Market va en cada pedido)
    rest = max(ZERO, fixed_monthly - other)
    if rest == 0:
        needed = 0  # la caja y los abonos ya cubren el costo fijo
    else:
        needed = math.ceil(rest / per_order) if per_order and per_order > 0 else None  # para arriba: 47,1 pedidos son 48
    covered = month.net
    return {'fixed': fixed_monthly, 'per_order': per_order, 'needed': needed, 'other': other, 'month_orders': month.total.orders, 'month_net': covered,
            'month_left': max(0, needed - month.total.orders) if needed is not None else None,
            'month_gap': max(ZERO, fixed_monthly - covered), 'month_result': covered - fixed_monthly,
            'pct': min(100, int(covered / fixed_monthly * 100)) if covered > 0 else 0}


def points_outstanding(db: Session) -> dict:
    """Puntos que los clientes tienen sin usar (sin vencer) y lo que costarían si los canjean todos: una deuda a futuro."""
    from ..models import LoyaltyEntry
    from . import loyalty
    cfg = loyalty.config(db)
    total = 0
    for (aid,) in db.execute(select(LoyaltyEntry.account_id).distinct()):
        total += loyalty.balance(db, aid).points
    value = (Decimal(total) * cfg['value']).quantize(Decimal('0.01'))
    return {'points': total, 'value': value, 'trappi': (value * cfg['trappi_pct'] / 100).quantize(Decimal('0.01')), 'trappi_pct': cfg['trappi_pct']}
