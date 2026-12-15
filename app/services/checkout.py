"""Confirmacion de pedidos: reglas compartidas por el checkout web y la app movil."""
from datetime import datetime
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..models import Coupon, Customer, Order, OrderItem, OrderStatus
from . import online_promos
from . import logistics, payments, plans, platform
from .geo import format_km
from .orders import record
from .store_hours import is_open
from .whatsapp import build_message, whatsapp_url


class CheckoutError(Exception):
    """Motivo, en castellano y listo para mostrar al cliente, por el que no se puede confirmar."""


def ordered_before(db: Session, store_id: int, account=None, phone: str = "") -> bool:
    """Si ya hizo algun pedido (no cancelado) en este local, por su cuenta o por su telefono."""
    conds = []
    if account is not None:
        conds.append(Order.account_id == account.id)
    digits = "".join(ch for ch in phone or "" if ch.isdigit())
    if len(digits) >= 8:
        conds.append(Order.customer_id.in_(select(Customer.id).where(func.replace(func.replace(func.replace(Customer.phone, " ", ""), "-", ""), "+", "").like(f"%{digits[-8:]}"))))
    if not conds:
        return False
    return db.scalar(select(Order.id).where(Order.store_id == store_id, Order.status != OrderStatus.CANCELADO, or_(*conds)).limit(1)) is not None


def find_coupon(db: Session, store_id: int, code: str, subtotal: Decimal, account=None, phone: str = ""):
    """(cupon, descuento) si aplica; (None, motivo) si no; (None, None) si no se ingreso codigo."""
    code = (code or '').strip().upper()
    if not code:
        return None, None
    c = db.scalar(select(Coupon).where(Coupon.store_id == store_id, func.upper(Coupon.code) == code, Coupon.active.is_(True)))
    if not c:
        return None, 'Ese cupón no existe o ya no está activo.'
    if c.account_id and (account is None or account.id != c.account_id):
        return None, 'Ese cupón es un premio personal de otra cuenta.'
    if c.expires_at and c.expires_at < datetime.utcnow():
        return None, 'Ese cupón venció.'
    if c.max_uses and c.uses_count >= c.max_uses:
        return None, 'Ese cupón alcanzó el máximo de usos.'
    if subtotal < Decimal(c.min_order or 0):
        return None, f'Ese cupón requiere un pedido mínimo de ${Decimal(c.min_order):,.2f}.'
    if c.first_order_only and ordered_before(db, store_id, account, phone):
        return None, 'Ese cupón es solo para la primera compra en este local.'
    discount = (subtotal * Decimal(c.discount_value) / 100) if c.discount_type == 'percent' else Decimal(c.discount_value)
    return c, min(discount, subtotal)


def resolve_coupon(db: Session, store_id: int, code: str, subtotal: Decimal, account=None, phone: str = ""):
    """(cupon, descuento, motivo_si_el_codigo_no_sirve, automatico). El codigo que escribio el cliente manda;
    si no escribio (o no sirve), se aplica solo el cupon automatico del local que mas descuenta."""
    from . import coupons
    from . import stamps
    c, result = find_coupon(db, store_id, code, subtotal, account, phone)
    if c:
        return c, result, None, False
    auto, d = coupons.best_auto(db, store_id, subtotal)
    prize, pd = stamps.best_reward(db, store_id, account, subtotal)  # premio de la tarjeta de sellos: se aplica solo
    if prize and pd > d:
        auto, d = prize, pd
    if auto:
        return auto, d, result, True
    return None, Decimal("0"), result, False


def resolve_discount(db: Session, cart: dict, code: str, account=None, phone: str = ""):
    """Descuento total del pedido: las promos online de la caja (ya calculadas en el carrito) + el cupón sobre lo que queda.
    Devuelve lo mismo que resolve_coupon: (cupón, descuento, error, automático)."""
    promo = Decimal(cart.get("promo_discount") or 0)
    c, discount, error, auto = resolve_coupon(db, cart["store"].id, code, cart["subtotal"] - promo, account, phone)
    return c, discount + promo, error, auto


def money_or_zero(v) -> Decimal:
    return Decimal(v or 0).quantize(Decimal("0.01"))


def points_preview(db: Session, cart: dict, delivery_method: str, discount: Decimal, account, use_voucher: bool = True) -> dict:
    """Cuántos puntos Trappi puede usar en este carrito (sin guardar nada), para mostrarlo antes de confirmar."""
    from . import loyalty
    store = cart.get("store")
    from . import retention
    if account is None or not store or not cart.get("items") or not (loyalty.config(db)["enabled"] or retention.config(db)["vouchers"]):
        return {**loyalty.redeemable(db, None, Decimal("0"), Decimal("0")), "voucher_discount": Decimal("0")}
    shipping = cart["shipping"] if delivery_method == "delivery" else Decimal("0")
    tmp = Order(store_id=store.id, delivery_method=delivery_method, subtotal=cart["subtotal"], shipping=shipping, discount=discount,
                total=cart["subtotal"] + shipping - discount)
    plans.snapshot(tmp, store, db=db, quote=cart.get("coverage") if delivery_method == "delivery" else None)
    from . import retention
    if use_voucher:
        retention.apply_to_order(db, tmp, account)
        plans.settle(tmp)
    b = plans.breakdown(tmp)
    out = loyalty.redeemable(db, account, b["products"], b["trappi_amount"])
    out["voucher_discount"] = money_or_zero(tmp.voucher_discount)
    return out


def place_order(db: Session, cart: dict, loc: dict | None, *, first_name: str, last_name: str, phone: str,
                delivery_method: str, address: str = "", reference: str = "", notes: str = "", coupon_code: str = "",
                payment_method: str = "efectivo", cash_with=None, account=None, origin: str | None = None, ip: str | None = None,
                use_points: bool = False, use_voucher: bool = True, scheduled_for: str = "", table=None, call_if_missing: bool = False) -> Order:
    """Valida el carrito ya calculado (price_lines) y crea el pedido. No hace commit.
    table: la mesa (pedido desde la mesa con el QR): va a la mesa, sin envio ni horario, con la comision de la mesa."""
    cfg = platform.get_all(db)
    if not cfg["orders_enabled"]:  # pedidos pausados desde el panel
        raise CheckoutError(cfg["orders_message"])
    store = cart["store"]
    if not cart["items"] or not store:
        raise CheckoutError("Tu pedido está vacío.")
    customer_data = {k: (v or "").strip() for k, v in dict(first_name=first_name, last_name=last_name, phone=phone, address=address, reference=reference, notes=notes).items()}
    if account is not None and not account.active:
        raise CheckoutError("Tu cuenta está bloqueada. Si creés que es un error, escribinos por WhatsApp.")
    if not customer_data["first_name"] or not customer_data["phone"]:
        raise CheckoutError("Completá tu nombre y teléfono.")
    if not plans.is_visible(store):  # comercio pendiente, suspendido o desactivado
        raise CheckoutError("Este local no está recibiendo pedidos por ahora.")
    when = None
    if table is not None:
        from . import table_orders
        if table.store_id != store.id or not table_orders.enabled(store):
            raise CheckoutError("Tu mesa ya no está activa. Escaneá de nuevo el QR de la mesa.")
        delivery_method, scheduled_for, customer_data["address"], customer_data["reference"] = "retiro", "", "", ""
    if (scheduled_for or "").strip():  # pedido programado: el horario tiene que ser uno de los que ofrece el local
        from . import schedule
        when = schedule.parse(store, scheduled_for)
        if when is None:
            raise CheckoutError("Ese horario ya no está disponible. Elegí otro para programar tu pedido.")
    elif not is_open(store):
        raise CheckoutError("Este local está cerrado por ahora. Podés programar tu pedido para cuando abra.")
    from .store_hours import local_now, product_closed_text, to_local
    at = to_local(when) if when else local_now()
    for item in cart["items"]:  # secciones con franja horaria (desayunos, almuerzo ejecutivo...)
        why = product_closed_text(item["product"], at)
        if why:
            raise CheckoutError(f"{item['product'].name}: {why[0].lower() + why[1:]}. Sacalo del pedido o programalo para ese horario.")
    if delivery_method not in {"delivery", "retiro"}:
        raise CheckoutError("Seleccioná una modalidad de entrega válida.")
    try:
        payment_method = payments.check_method(payment_method)
    except payments.PaymentError as exc:
        raise CheckoutError(str(exc))
    if payment_method == "transferencia" and not plans.accepts_transfer(store):
        raise CheckoutError("Este comercio no acepta transferencia. Pagá en efectivo o con Mercado Pago.")
    if delivery_method == "delivery" and not store.delivery_enabled:
        raise CheckoutError("Esta tienda no realiza envíos.")
    if delivery_method == "delivery" and not customer_data["address"]:
        raise CheckoutError("Ingresá una dirección para delivery.")
    cov = cart["coverage"]
    if payment_method == "mercadopago":
        from . import mercadopago
        if not mercadopago.available_for(db, store):
            raise CheckoutError("El pago con Mercado Pago no está disponible para este comercio. Elegí otra forma de pago.")
    fleet = cov is not None and getattr(cov, "mode", "store") == "trappi" and cov.zoned
    if delivery_method == "delivery" and cov and cov.zoned:
        if not loc:
            raise CheckoutError("Marcá tu ubicación en el mapa para calcular el envío.")
        if not cov.covered:
            if fleet:
                raise CheckoutError((cov.reason or logistics.OUT_OF_COVERAGE) + (" Podés retirar en el local." if cov.pickup_allowed else ""))
            raise CheckoutError(f"Tu ubicación está fuera de la zona de entrega de {store.name} (llega hasta {format_km(cov.max_km)}). Podés retirar en el local.")
    if delivery_method == "retiro" and fleet and loc and cov.covered is False and not cov.pickup_allowed:
        raise CheckoutError(cov.reason or logistics.OUT_OF_COVERAGE)
    if cart["subtotal"] < Decimal(store.minimum_order or 0):
        raise CheckoutError(f"El pedido mínimo es ${Decimal(store.minimum_order):,.2f}.")
    coupon, discount = resolve_discount(db, cart, coupon_code, account, customer_data["phone"])[:2]
    shipping = cart["shipping"] if delivery_method == "delivery" else Decimal("0")
    total = cart["subtotal"] + shipping - discount
    cash_with = Decimal(str(cash_with)) if cash_with and payment_method == "efectivo" else None
    customer = Customer(**{k: customer_data[k] for k in ("first_name", "last_name", "phone", "address", "reference")},
                        email=account.email if account is not None else None)
    if account is not None and delivery_method == "delivery":
        from . import addresses
        addresses.touch(db, account.id, customer_data["address"])
    if account is not None:  # lo que cargo queda para la proxima vez (sin pisar lo que ya tenia)
        for k in ("first_name", "last_name", "phone", "address", "reference"):
            if customer_data[k] and not getattr(account, k):
                setattr(account, k, customer_data[k][:100 if k.endswith("name") else 40 if k == "phone" else 255])
    order = Order(store_id=store.id, customer=customer, account_id=account.id if account is not None else None, origin=origin, ip=(ip or "")[:64] or None,
                  delivery_method=delivery_method, payment_method=payment_method, cash_with=cash_with,
                  address=customer_data["address"], reference=customer_data["reference"], notes=customer_data["notes"],
                  subtotal=cart["subtotal"], shipping=shipping, discount=discount, coupon_id=coupon.id if coupon else None,
                  promo_discount=Decimal(cart.get("promo_discount") or 0), promo_text=online_promos.summary(cart.get("promos") or []),
                  total=total, delivery_pin=payments.new_pin() if delivery_method == "delivery" else None,
                  pickup_code=payments.new_pin() if delivery_method == "delivery" else None, scheduled_for=when)
    if payment_method in payments.ONLINE:
        order.payment_status = "pending"  # lo aprueba solo la consulta a Mercado Pago (webhook verificado)
    if delivery_method == "delivery" and loc:
        order.lat, order.lng = loc["lat"], loc["lng"]
        order.distance_km = round(cov.distance, 2) if cov and cov.distance is not None else None
    plans.snapshot(order, store, db=db, quote=cov if delivery_method == "delivery" else None)  # condiciones y calculo de hoy: quedan fijos
    if table is not None:
        table_orders.apply(db, order, store, table)
    if use_voucher and account is not None:  # descuento de retencion de Trappi (primero, asi los puntos ven lo que queda)
        from . import retention
        retention.apply_to_order(db, order, account)
        plans.settle(order)
    if use_points and account is not None:  # puntos Trappi: el descuento lo calcula el backend (mitad Trappi, mitad comercio)
        from . import loyalty
        loyalty.apply_to_order(db, order, account)
        plans.settle(order)
    if cash_with is not None and cash_with < order.total:
        raise CheckoutError(f"El monto con el que pagás (${cash_with:,.0f}) es menor al total (${order.total:,.0f}).".replace(",", "."))
    order.call_if_missing = bool(call_if_missing)
    db.add(order)
    record(order, OrderStatus.PENDIENTE)
    if coupon:
        coupon.uses_count += 1
    message_items = []
    for item in cart["items"]:
        p = item["product"]
        order.items.append(OrderItem(product_id=p.id, product_name=p.name, unit_price=item["unit_price"], quantity=item["quantity"], modifiers_text=item["modifiers_text"] or None,
                                   weight_grams=item.get("grams"), price_per_kg=item.get("per_kg"), unit_cost=unit_cost(p, item.get("grams"))))
        message_items.append({"name": p.name, "unit_price": item["unit_price"], "quantity": item["quantity"], "modifiers_text": item["modifiers_text"]})
    from . import stock
    try:  # el stock cargado con numero baja con el pedido (y vuelve si se cancela)
        stock.reserve(db, order, cart["items"])
    except stock.OutOfStock as exc:
        raise CheckoutError(f"{exc} Ajustá la cantidad en tu pedido.")
    message = build_message(store, customer_data, message_items, order.subtotal, shipping, order.total,
                            "Delivery" if delivery_method == "delivery" else (f"En el local · {order.table_name}" if order.table_name else "Retiro en local"), discount=discount, coupon_code=coupon.code if coupon else None,
                            payment=payments.METHODS[payment_method], cash_with=cash_with,
                            points_discount=(order.points_discount or 0) + (order.voucher_discount or 0), scheduled=when)
    order.whatsapp_url = whatsapp_url(store.whatsapp, message)
    if order.voucher_id:
        db.flush()
        from . import retention
        retention.mark_used(db, order)
    if order.points_used:
        db.flush()  # con el id: se descuentan los puntos
        from . import loyalty
        loyalty.record_redeem(db, order)
    return order


def unit_cost(product, grams=None):
    """Precio de costo de una unidad (o del peso pedido, si se vende por kg). None si el producto no tiene costo cargado."""
    from decimal import Decimal
    cost = getattr(product, "cost_price", None)
    if cost is None:
        return None
    return (Decimal(cost) * Decimal(grams) / 1000).quantize(Decimal("0.01")) if grams else Decimal(cost)
