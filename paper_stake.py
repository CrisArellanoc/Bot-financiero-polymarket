"""Importe Paper del 3% del capital contable y tamaño ejecutable con comisiones."""
from decimal import Decimal, ROUND_DOWN, ROUND_UP

from autonomy import number

FRACTION = Decimal("0.03")
DUAL_FRACTION = Decimal("0.015")
CENT = Decimal("0.01")
SHARE_STEP = Decimal("0.000001")
FEE_STEP = Decimal("0.00001")


def capital_and_stake(db, fraction=FRACTION):
    """Capital = efectivo + costo de posiciones pendientes, sin revaloración."""
    account = db.execute("SELECT cash FROM account WHERE id=1").fetchone()
    if account is None:
        raise ValueError("No existe la cuenta simulada")
    cash = number(account[0])
    costs = [number(row[0]) for row in db.execute(
        "SELECT cost FROM orders WHERE settled_at IS NULL")]
    if cash < 0 or any(cost <= 0 for cost in costs):
        raise ValueError("Capital contable inválido")
    capital = cash + sum(costs, Decimal(0))
    return capital, (capital * fraction).quantize(CENT, rounding=ROUND_DOWN)


def v3_budget(db):
    import hashlib
    cash = number(db.execute("SELECT cash FROM account").fetchone()[0])
    sequence = db.execute("SELECT count(*)+1 FROM orders").fetchone()[0]
    target = Decimal("1.50")
    if sequence % 15 == 0:
        cut = db.execute("SELECT at FROM portfolio_cut WHERE id=1").fetchone()[0]
        digest = hashlib.sha256(f"{cut}/{sequence}".encode()).digest()
        target = Decimal(501 + int.from_bytes(digest[:8],"big") % 100) * CENT
        if cash < target:
            raise ValueError("Saldo disponible insuficiente para la compra especial")
    return Decimal(100), min(target,cash.quantize(CENT,rounding=ROUND_DOWN))


def shared_interval_budget(db, start):
    """Ambas compras usan el mismo capital antes de ejecutar el primer lado."""
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT capital,stake FROM interval_budget WHERE start=?",(start,)).fetchone()
        if row is None:
            capital, stake = capital_and_stake(db,DUAL_FRACTION)
            db.execute("INSERT INTO interval_budget VALUES(?,?,?)",(start,str(capital),str(stake)))
            return capital, stake
        return number(row[0]),number(row[1])


def fee_rate(raw):
    rate = Decimal(0)
    if raw.get("feesEnabled") is not False:
        schedule = raw.get("feeSchedule")
        if (raw.get("feesEnabled") is not True or not isinstance(schedule, dict)
                or type(schedule.get("exponent")) not in (int, float)
                or schedule["exponent"] != 1 or schedule.get("takerOnly") is not True):
            raise ValueError("Comisión no verificada para este mercado")
        rate = number(schedule["rate"])
        if not 0 < rate < 1:
            raise ValueError("Tasa taker inválida")
    return rate


def size_for_budget(raw, book, limit, budget, allow_minimum=False, *, fraction=FRACTION):
    """Invierte el presupuesto o el mínimo de participaciones si se autoriza.

    Redondea participaciones hacia abajo a seis decimales y comisión total hacia
    arriba a cinco. Un residuo inferior a un centavo es solo redondeo de tamaño;
    la falta de profundidad, los mínimos o una tarifa desconocida rechazan el
    intento. allow_minimum permite superar el objetivo exclusivamente por el mínimo.
    """
    limit, budget = number(limit), number(budget)
    percent = format((fraction*100).normalize(),"f")+"%"
    if not 0 < limit < 1 or budget <= 0 or budget != budget.quantize(CENT):
        raise ValueError("Presupuesto o precio límite inválido")
    minimum = max(number(book["min_order_size"]), number(raw["orderMinSize"]))
    if number(book["min_order_size"]) <= 0 or number(raw["orderMinSize"]) <= 0:
        raise ValueError("Mínimo de participaciones no verificado")
    rate = fee_rate(raw)
    levels = sorted((number(row["price"]), number(row["size"])) for row in book["asks"])
    if not levels or any(not 0 < price < 1 or size <= 0 for price, size in levels):
        raise ValueError("Profundidad de compra inválida")
    levels = [(price, size) for price, size in levels if price <= limit]
    if not levels:
        raise ValueError("No hay liquidez dentro del precio límite")

    def quote(micros):
        quantity = Decimal(micros) * SHARE_STEP
        remaining, gross, fees = quantity, Decimal(0), Decimal(0)
        for price, size in levels:
            amount = min(remaining, size)
            gross += amount * price
            fees += amount * rate * price * (1-price)
            remaining -= amount
            if remaining == 0:
                break
        if remaining:
            raise ValueError("Profundidad insuficiente")
        fees = fees.quantize(FEE_STEP, rounding=ROUND_UP)
        return gross, fees

    depth = sum((size for _, size in levels), Decimal(0))
    high = int((min(depth, budget/levels[0][0])/SHARE_STEP).to_integral_value(rounding=ROUND_DOWN))
    low = 0
    while low < high:
        middle = (low+high+1)//2
        gross, fees = quote(middle)
        if gross+fees <= budget:
            low = middle
        else:
            high = middle-1
    quantity = Decimal(low) * SHARE_STEP
    adjusted = False
    if quantity < minimum:
        if not allow_minimum:
            raise ValueError(f"El {percent} no alcanza el mínimo de participaciones del mercado")
        low = int((minimum/SHARE_STEP).to_integral_value(rounding=ROUND_UP))
        quantity = Decimal(low)*SHARE_STEP
        gross, fees = quote(low)
        budget = gross+fees
        adjusted = True
    gross, fees = quote(low)
    total = gross+fees
    # Solo tolerar el residuo inevitable de una microunidad de participaciones
    # y del redondeo de comisión; no un llenado parcial por falta de profundidad.
    if total <= 0 or budget-total > FEE_STEP+2*SHARE_STEP:
        raise ValueError(f"No hay liquidez para invertir el {percent} completo")
    return {"shares": str(quantity), "fees": str(fees), "total_cost": str(total),
            "stake_budget": str(budget), "gross": str(gross), "minimum_adjusted": adjusted}

def sale_fill(raw, book, shares):
    """Precio bruto, comisión y niveles ejecutables para vender toda la posición."""
    remaining = number(shares)
    if remaining <= 0 or remaining < max(number(raw["orderMinSize"]), number(book["min_order_size"])):
        raise ValueError("La posición no alcanza el mínimo de venta")
    rate = fee_rate(raw)
    gross = fees = Decimal(0)
    fills = []
    levels = sorted(((number(row["price"]), number(row["size"])) for row in book["bids"]), reverse=True)
    for price, size in levels:
        if not 0 < price < 1 or size <= 0:
            raise ValueError("Oferta de compra inválida")
        quantity = min(remaining, size)
        gross += quantity * price
        fees += quantity * rate * price * (1-price)
        fills.append(dict(price=str(price),shares=str(quantity)))
        remaining -= quantity
        if not remaining:
            fees = fees.quantize(FEE_STEP, rounding=ROUND_UP)
            return dict(gross=gross,fees=fees,fee_rate=rate,net=gross-fees,fills=fills)
    raise ValueError("Profundidad insuficiente para vender la posición completa")


def sale_quote(raw, book, shares):
    return sale_fill(raw,book,shares)["net"]
