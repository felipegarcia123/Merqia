"""Deterministic commercial decisions over the isolated Horizonte ledger.

This module uses fixed read-only queries and statistics. It never invokes an LLM,
predicts demand, modifies a row, or treats simulated patterns as real evidence.
"""

from __future__ import annotations

import math
import hashlib
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, ROUND_CEILING
from itertools import combinations
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.schemas.insight_center import (
    BasketAssociation, CenterCategory, CenterProduct, CenterSummary,
    DailyAnomaly, DecisionInsight, EvidenceMetric, InsightCenter, TimeBucket,
)

BOGOTA = ZoneInfo("America/Bogota")
ZERO = Decimal(0)
CENT = Decimal("0.01")
SIMULATION = "Ventas, compras y devoluciones de demostración; catálogo y costos derivados de una copia protegida."
STOCK_ASSUMPTION = "El saldo inicial fue supuesto por el simulador y no es un conteo físico."


def dec(value) -> Decimal:
    return Decimal(value or 0)


def median(values: list[Decimal]) -> Decimal | None:
    if not values:
        return None
    ordered = sorted(values)
    middle = len(ordered) // 2
    return ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2


def ratio(numerator: Decimal, denominator: Decimal, places: str = "0.0001") -> Decimal | None:
    return (numerator / denominator).quantize(Decimal(places)) if denominator else None


def metric(label: str, value: Decimal | int, unit: str) -> EvidenceMetric:
    return EvidenceMetric(label=label, value=Decimal(value), unit=unit)


def _load(db: Session, start: datetime, end: datetime):
    params = {"start": start, "end": end, "prefix": "SIM-HOR-%"}
    catalog = db.execute(text("""
        SELECT p.id,p.name,p.sale_price,p.unit_cost,p.active,p.minimum_stock,
               coalesce(c.code,'SIN_CLASIFICAR') category_code,
               coalesce(c.name,'Sin clasificar') category_name,
               p.supplier_id,sp.name supplier_name
        FROM products p LEFT JOIN operational_categories c ON c.id=p.operational_category_id
        LEFT JOIN suppliers sp ON sp.id=p.supplier_id WHERE p.active=true ORDER BY p.id
    """)).mappings().all()
    lines = db.execute(text("""
        SELECT s.id sale_id,s.completed_at,i.product_id,i.quantity,i.line_total,i.unit_cost,
               i.category_code FROM sales s JOIN sale_items i ON i.sale_id=s.id
        WHERE s.status='COMPLETED' AND s.number LIKE :prefix
          AND s.completed_at>=:start AND s.completed_at<:end
        ORDER BY s.completed_at,s.id,i.id
    """), params).mappings().all()
    returns = db.execute(text("""
        SELECT r.created_at,i.product_id,i.category_code,rl.quantity,rl.amount,i.unit_cost
        FROM sale_return_lines rl JOIN sale_returns r ON r.id=rl.return_id
        JOIN sale_items i ON i.id=rl.sale_item_id JOIN sales s ON s.id=r.sale_id
        WHERE s.number LIKE :prefix AND r.created_at>=:start AND r.created_at<:end
          AND rl.source_replacement_line_id IS NULL
    """), params).mappings().all()
    stocks = db.execute(text("""
        SELECT product_id,
               coalesce(sum(quantity) FILTER (WHERE created_at<:start),0) opening,
               coalesce(sum(quantity) FILTER (WHERE created_at<:end),0) closing
        FROM inventory_movements WHERE created_at<:end GROUP BY product_id
    """), params).mappings().all()
    purchases = db.execute(text("""
        SELECT p.id purchase_id,p.supplier_id,pi.product_id,pi.quantity,pi.unit_cost,pi.line_total
        FROM purchase_items pi JOIN purchases p ON p.id=pi.purchase_id
        WHERE p.status='RECEIVED' AND p.received_at>=:start AND p.received_at<:end
        ORDER BY p.id,pi.product_id
    """), params).mappings().all()
    return catalog, lines, returns, stocks, purchases


def build_insight_center(db: Session, date_from: date, date_to: date,
                         category_code: str | None = None) -> InsightCenter:
    if date_to < date_from or (date_to - date_from).days > 366:
        raise ValueError("El período debe estar ordenado y no superar 366 días")
    start = datetime.combine(date_from, time.min, BOGOTA).astimezone(timezone.utc)
    end = datetime.combine(date_to + timedelta(days=1), time.min, BOGOTA).astimezone(timezone.utc)
    catalog, lines, return_lines, stock_rows, purchase_rows = _load(db, start, end)
    catalog_by_id = {str(row["id"]): row for row in catalog}
    codes = {row["category_code"] for row in catalog}
    if category_code is not None and category_code not in codes:
        raise ValueError("Categoría no disponible")
    selected = {pid for pid, row in catalog_by_id.items()
                if category_code is None or row["category_code"] == category_code}
    stock = {str(row["product_id"]): (dec(row["opening"]), dec(row["closing"]))
             for row in stock_rows}
    duration = Decimal((date_to - date_from).days + 1)

    # Aggregate every eligible catalog row, including those without sales.
    activity = {pid: {"units": ZERO, "revenue": ZERO, "cost": ZERO, "baskets": set()}
                for pid in catalog_by_id}
    gross_by_category = defaultdict(lambda: {"revenue": ZERO, "cost": ZERO, "sold": set()})
    selected_tickets = defaultdict(lambda: {"amount": ZERO, "products": set(), "at": None})
    daily_revenue = defaultdict(lambda: ZERO)
    hourly_tickets = Counter()
    hourly_revenue = defaultdict(lambda: ZERO)
    line_count = 0
    for line in lines:
        pid = str(line["product_id"]) if line["product_id"] else None
        if pid not in catalog_by_id:
            continue
        amount, cost, units = dec(line["line_total"]), dec(line["unit_cost"]) * dec(line["quantity"]), dec(line["quantity"])
        code = catalog_by_id[pid]["category_code"]
        group = gross_by_category[code]
        group["revenue"] += amount
        group["cost"] += cost
        group["sold"].add(pid)
        if pid not in selected:
            continue
        line_count += 1
        part = activity[pid]
        part["units"] += units
        part["revenue"] += amount
        part["cost"] += cost
        sale_id = str(line["sale_id"])
        part["baskets"].add(sale_id)
        ticket = selected_tickets[sale_id]
        ticket["amount"] += amount
        ticket["products"].add(pid)
        ticket["at"] = line["completed_at"].astimezone(BOGOTA)
        day = ticket["at"].date()
        daily_revenue[day] += amount
        hourly_revenue[ticket["at"].hour] += amount

    refunds = ZERO
    returned_cost = ZERO
    for line in return_lines:
        pid = str(line["product_id"]) if line["product_id"] else None
        if pid not in catalog_by_id:
            continue
        amount, cost, units = dec(line["amount"]), dec(line["quantity"]) * dec(line["unit_cost"]), dec(line["quantity"])
        code = catalog_by_id[pid]["category_code"]
        gross_by_category[code]["revenue"] -= amount
        gross_by_category[code]["cost"] -= cost
        if pid not in selected:
            continue
        activity[pid]["units"] -= units
        activity[pid]["revenue"] -= amount
        activity[pid]["cost"] -= cost
        refunds += amount
        returned_cost += cost
        daily_revenue[line["created_at"].astimezone(BOGOTA).date()] -= amount

    # Ticket, hour and basket denominators use tickets containing the selected category.
    for ticket in selected_tickets.values():
        hourly_tickets[ticket["at"].hour] += 1
    ticket_count = len(selected_tickets)
    gross_revenue = sum((ticket["amount"] for ticket in selected_tickets.values()), ZERO)
    net_revenue = gross_revenue - refunds
    cost_of_goods = sum((activity[pid]["cost"] for pid in selected), ZERO)
    gross_profit = net_revenue - cost_of_goods
    ticket_median = median([ticket["amount"] for ticket in selected_tickets.values()])

    products = []
    for pid in selected:
        source = catalog_by_id[pid]
        part = activity[pid]
        opening, closing = stock.get(pid, (ZERO, ZERO))
        avg_stock = (opening + closing) / 2
        velocity = part["units"] / duration
        amount = part["revenue"]
        products.append(CenterProduct(
            product_id=pid, alias=f"Producto demo {hashlib.sha256(pid.encode()).hexdigest()[:8].upper()}",
            name=source["name"], category_code=source["category_code"],
            supplier_name=source["supplier_name"], revenue=amount,
            gross_profit=amount - part["cost"], margin_percent=ratio(100 * (amount - part["cost"]), amount, "0.1"),
            net_units=part["units"], baskets=len(part["baskets"]), closing_stock=closing,
            days_of_cover=ratio(closing, velocity, "0.1") if velocity > 0 else None,
            turnover=ratio(part["units"], avg_stock, "0.01") if avg_stock > 0 else None,
            stock_capital=closing * dec(source["unit_cost"]),
        ))
    products.sort(key=lambda row: (-row.revenue, row.name, row.product_id))
    sold = [row for row in products if row.revenue > 0]
    counted_revenue = sum((row.revenue for row in sold), ZERO)
    abc_counts = {"A": 0, "B": 0, "C": 0, "no_sales": 0}
    running = ZERO
    for row in products:
        if row.revenue <= 0:
            abc_counts["no_sales"] += 1
            continue
        share = running / counted_revenue if counted_revenue else ZERO
        row.abc = "A" if share < Decimal("0.80") else "B" if share < Decimal("0.95") else "C"
        abc_counts[row.abc] += 1
        running += row.revenue
    low_rotation = [row for row in products if row.closing_stock > 0 and
                    (row.net_units <= 0 or row.days_of_cover is None or row.days_of_cover >= 90)]
    low_rotation.sort(key=lambda row: (-row.stock_capital, row.name, row.product_id))
    high_rotation = [row for row in products if row.baskets >= 5 and row.net_units >= 5 and
                     row.days_of_cover is not None and row.days_of_cover < 7]
    high_rotation.sort(key=lambda row: (row.days_of_cover, -row.baskets, row.name))
    stock_capital = sum((row.stock_capital for row in products), ZERO)
    low_capital = sum((row.stock_capital for row in low_rotation), ZERO)

    all_category_counts = Counter(row["category_code"] for row in catalog)
    available_categories = []
    for code in sorted(codes):
        rows = [row for row in catalog if row["category_code"] == code]
        group = gross_by_category[code]
        amount = group["revenue"]
        profit = amount - group["cost"]
        available_categories.append(CenterCategory(
            code=code, name=rows[0]["category_name"], eligible_products=all_category_counts[code],
            sold_products=len(group["sold"]), revenue=amount, gross_profit=profit,
            margin_percent=ratio(100 * profit, amount, "0.1"),
            stock_capital=sum((stock.get(str(row["id"]), (ZERO, ZERO))[1] * dec(row["unit_cost"]) for row in rows), ZERO),
        ))
    category_performance = [row for row in available_categories if category_code is None or row.code == category_code]
    category_performance.sort(key=lambda row: (-row.revenue, row.code))

    basket_counts = Counter(pid for ticket in selected_tickets.values() for pid in ticket["products"])
    pair_counts = Counter(pair for ticket in selected_tickets.values()
                          for pair in combinations(sorted(ticket["products"]), 2))
    min_joint = max(10, math.ceil(ticket_count * .0015))
    basket_pairs = []
    for (a, b), joint in pair_counts.items():
        if joint < min_joint or min(basket_counts[a], basket_counts[b]) < 20 or ticket_count == 0:
            continue
        first, second = (a, b) if basket_counts[a] <= basket_counts[b] else (b, a)
        support = Decimal(joint) / Decimal(ticket_count)
        confidence = Decimal(joint) / Decimal(basket_counts[first])
        lift = confidence / (Decimal(basket_counts[second]) / Decimal(ticket_count))
        if confidence < Decimal("0.05") or lift < Decimal("1.4"):
            continue
        basket_pairs.append(BasketAssociation(
            first_product=catalog_by_id[first]["name"], second_product=catalog_by_id[second]["name"],
            joint_tickets=joint, first_tickets=basket_counts[first], second_tickets=basket_counts[second],
            support=support.quantize(Decimal("0.0001")),
            confidence=confidence.quantize(Decimal("0.0001")), lift=lift.quantize(Decimal("0.01")),
        ))
    basket_pairs.sort(key=lambda row: (-row.joint_tickets, -row.lift, row.first_product, row.second_product))

    days = [date_from + timedelta(days=offset) for offset in range(int(duration))]
    daily = [TimeBucket(label=day.isoformat(), tickets=sum(ticket["at"].date() == day for ticket in selected_tickets.values()),
                        revenue=daily_revenue[day]) for day in days]
    hourly = [TimeBucket(label=f"{hour:02d}:00", tickets=hourly_tickets[hour], revenue=hourly_revenue[hour])
              for hour in range(24) if hourly_tickets[hour]]
    weekday = [TimeBucket(label=name,
                          tickets=sum(row.tickets for index, row in enumerate(daily) if days[index].weekday() == day),
                          revenue=sum((row.revenue for index, row in enumerate(daily) if days[index].weekday() == day), ZERO))
               for day, name in enumerate(("Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"))]
    week_agg = defaultdict(lambda: {"tickets": 0, "revenue": ZERO})
    for index, row in enumerate(daily):
        monday = days[index] - timedelta(days=days[index].weekday())
        week_agg[monday]["tickets"] += row.tickets
        week_agg[monday]["revenue"] += row.revenue
    weekly = [TimeBucket(label=day.isoformat(), tickets=value["tickets"], revenue=value["revenue"])
              for day, value in sorted(week_agg.items())]

    weekday_values = [row.revenue for index, row in enumerate(daily) if days[index].weekday() < 5]
    weekend_values = [row.revenue for index, row in enumerate(daily) if days[index].weekday() >= 5]
    weekday_average = sum(weekday_values, ZERO) / len(weekday_values) if weekday_values else None
    weekend_average = sum(weekend_values, ZERO) / len(weekend_values) if weekend_values else None
    anomalies = _anomalies(days, daily)
    supplier_data, comparable_quotes = _supplier_aggregates(purchase_rows, selected, catalog_by_id)
    summary = CenterSummary(
        tickets=ticket_count, sale_lines=line_count, active_days=sum(row.tickets > 0 for row in daily),
        eligible_products=len(products), analyzed_products=len(products), sold_products=len(sold),
        gross_revenue=gross_revenue, refunds=refunds, net_revenue=net_revenue,
        cost_of_goods=cost_of_goods, gross_profit=gross_profit,
        gross_margin_percent=ratio(100 * gross_profit, net_revenue, "0.1"),
        average_ticket=ratio(net_revenue, Decimal(ticket_count), "0.01") if ticket_count else None,
        median_ticket=ticket_median,
        top_10_share=ratio(sum((row.revenue for row in sold[:10]), ZERO), counted_revenue) if counted_revenue else None,
        stock_capital=stock_capital, low_rotation_capital=low_capital, abc_counts=abc_counts,
        weekend_daily_average=weekend_average, weekday_daily_average=weekday_average,
    )
    all_category_revenue = sum((row.revenue for row in available_categories), ZERO)
    all_category_profit = sum((row.gross_profit for row in available_categories), ZERO)
    comparison_margin = ratio(100 * all_category_profit, all_category_revenue, "0.1")
    insights = _insights(date_from, date_to, summary, products, high_rotation, low_rotation,
                         category_performance, basket_pairs, supplier_data, comparable_quotes,
                         anomalies, comparison_margin)
    top_profit_products = sorted((row for row in products if row.gross_profit > 0),
                                 key=lambda row: (-row.gross_profit, row.name, row.product_id))[:10]
    return InsightCenter(
        date_from=date_from, date_to=date_to, category_code=category_code,
        available_categories=available_categories, summary=summary, insights=insights,
        top_products=sold[:10], top_profit_products=top_profit_products,
        high_rotation=high_rotation[:10], low_rotation=low_rotation[:10],
        category_performance=category_performance, basket_pairs=basket_pairs[:10],
        daily=daily, hourly=hourly, weekday=weekday, weekly=weekly,
        anomalies=anomalies,
        anomaly_methodology="Mediana y MAD por grupo entre semana/fin de semana; |z robusto| ≥ 3,5 y desvío ≥ 20 %. Si MAD=0 no se declara anomalía.",
        supplier_comparable_quotes=comparable_quotes,
        supplier_count=len(supplier_data),
        purchase_count=len(set().union(*(group["purchases"] for group in supplier_data.values()))) if supplier_data else 0,
        purchase_spend=sum((group["amount"] for group in supplier_data.values()), ZERO),
        purchased_products=len(set().union(*(group["products"] for group in supplier_data.values()))) if supplier_data else 0,
        limitations=[SIMULATION, STOCK_ASSUMPTION,
                     "La mayor actividad de fin de semana y el perfil horario fueron introducidos por el simulador.",
                     "Las asociaciones de canasta están influenciadas por el simulador y no prueban causalidad.",
                     "Los costos son los del catálogo copiado; no se verificaron cotizaciones alternativas ni gastos operativos."],
    )


def _anomalies(days: list[date], daily: list[TimeBucket]) -> list[DailyAnomaly]:
    found = []
    for weekend in (False, True):
        peers = [row.revenue for day, row in zip(days, daily) if (day.weekday() >= 5) == weekend]
        if len(peers) < 14:
            continue
        middle = median(peers)
        mad = median([abs(value - middle) for value in peers])
        if not middle or not mad:
            continue
        scale = Decimal("1.4826") * mad
        for day, row in zip(days, daily):
            if (day.weekday() >= 5) != weekend:
                continue
            z = (row.revenue - middle) / scale
            if abs(z) >= Decimal("3.5") and abs(row.revenue - middle) >= middle * Decimal("0.20"):
                found.append(DailyAnomaly(day=day, revenue=row.revenue, peer_median=middle,
                                          robust_z=z.quantize(Decimal("0.01")), peer_days=len(peers)))
    return sorted(found, key=lambda row: (-abs(row.robust_z), row.day))[:10]


def _supplier_aggregates(purchases, selected: set[str], catalog: dict):
    by_supplier = defaultdict(lambda: {"amount": ZERO, "purchases": set(), "products": set()})
    supplier_per_product = defaultdict(set)
    for row in purchases:
        pid = str(row["product_id"])
        if pid not in selected:
            continue
        supplier_id = str(row["supplier_id"])
        group = by_supplier[supplier_id]
        group["amount"] += dec(row["line_total"])
        group["purchases"].add(str(row["purchase_id"]))
        group["products"].add(pid)
        supplier_per_product[pid].add((supplier_id, dec(row["unit_cost"])))
    comparable = sum(len({supplier for supplier, _ in offers}) >= 2 and
                     len({cost for _, cost in offers}) >= 2 for offers in supplier_per_product.values())
    for sid, group in by_supplier.items():
        product_id = next(iter(group["products"]))
        group["name"] = catalog[product_id]["supplier_name"] or "Proveedor de demostración"
        group["supplier_id"] = sid
    return by_supplier, comparable


def _insights(date_from, date_to, summary, products, high_rotation, low_rotation,
              categories, baskets, suppliers, comparable_quotes, anomalies, comparison_margin):
    insights: list[DecisionInsight] = []
    base = dict(date_from=date_from, date_to=date_to)
    def add(**fields):
        if fields["id"] not in {item.id for item in insights}:
            fields.setdefault("provenance_kind", "simulation_derived")
            insights.append(DecisionInsight(**base, **fields))

    if summary.tickets < 30:
        return []
    if low_rotation and summary.low_rotation_capital >= 1_000_000:
        add(id="inventory:slow-capital", category="inventory", priority="medium",
            title="Capital concentrado en baja rotación",
            summary="Revisar primero los productos con más capital y poca salida en este escenario.",
            evidence=[metric("Capital al costo", summary.low_rotation_capital, "COP"),
                      metric("Productos", len(low_rotation), "productos")],
            sample_size=summary.eligible_products, sample_unit="productos activos",
            methodology="Existencia al cierre × costo unitario; baja rotación = sin ventas netas o cobertura ≥ 90 días.",
            impact_cop=summary.low_rotation_capital, impact_label="Capital al costo para revisión",
            recommendation="Revisar reposición y exhibición de los artículos de mayor capital antes de comprar más.",
            limitations="Capital estimado, no ahorro realizable. La existencia inicial fue supuesta.",
            provenance=SIMULATION + " " + STOCK_ASSUMPTION,
            provenance_kind="assumed_inventory")

    if high_rotation:
        item = next((row for row in high_rotation if row.baskets >= 10 and row.days_of_cover < 4), None)
        if item:
            source_cost = item.stock_capital / item.closing_stock if item.closing_stock > 0 else ZERO
            velocity = item.net_units / Decimal((date_to - date_from).days + 1)
            needed = max(0, int((velocity * 21).to_integral_value(rounding=ROUND_CEILING) - item.closing_stock))
            add(id=f"inventory:cover:{item.product_id}", category="inventory", priority="high",
                title=f"Cobertura corta: {item.name}",
                summary="Su cobertura calculada es menor de cuatro días en la simulación.",
                evidence=[metric("Cobertura", item.days_of_cover, "días"),
                          metric("Tickets", item.baskets, "tickets"), metric("Unidades a 21 días", needed, "unidades")],
                sample_size=item.baskets, sample_unit="tickets con el producto",
                methodology="Cobertura = saldo al cierre / (unidades netas vendidas / días del período); meta de compra = 21 días de salida menos saldo.",
                impact_cop=Decimal(needed) * source_cost, impact_label="Costo estimado de reposición",
                recommendation="Comprobar existencias físicas y programar una compra prudente si la salida se confirma.",
                limitations="La demanda y el saldo inicial son sintéticos; el costo de compra no es una ganancia prevista.",
                provenance=SIMULATION + " " + STOCK_ASSUMPTION,
                provenance_kind="assumed_inventory")

    if summary.top_10_share is not None and summary.top_10_share >= Decimal("0.25"):
        leader_revenue = sum((row.revenue for row in products[:10]), ZERO)
        add(id="concentration:top10", category="concentration", priority="medium",
            title="Ingresos concentrados en diez productos",
            summary="Una parte importante de las ventas depende de un grupo pequeño del catálogo.",
            evidence=[metric("Participación top 10", summary.top_10_share * 100, "%"),
                      metric("Ingresos top 10", leader_revenue, "COP")],
            sample_size=summary.tickets, sample_unit="tickets",
            methodology="Suma de ventas netas de los diez productos líderes / ventas netas de productos del filtro.",
            impact_cop=leader_revenue, impact_label="Ingresos concentrados, no pérdida prevista",
            recommendation="Revisar disponibilidad y margen de los productos líderes antes de cambiar surtido.",
            limitations="La participación procede de compras simuladas; no mide elasticidad ni ventas perdidas.",
            provenance=SIMULATION)

    profitable = [row for row in categories if row.revenue >= 1_000_000 and row.margin_percent is not None]
    if profitable and comparison_margin is not None:
        low = min(profitable, key=lambda row: (row.margin_percent, -row.revenue))
        gap = comparison_margin - low.margin_percent
        if gap >= 3:
            add(id=f"margin:category:{low.code}", category="margin", priority="medium",
                title=f"Revisar costos de {low.name}",
                summary="La categoría tiene un margen bruto menor que el conjunto analizado.",
                evidence=[metric("Margen categoría", low.margin_percent, "%"),
                          metric("Margen total", comparison_margin, "%"),
                          metric("Ingresos categoría", low.revenue, "COP")],
                sample_size=low.sold_products, sample_unit="productos vendidos de la categoría",
                methodology="Margen bruto = (ventas netas − costo de unidades netas) / ventas netas; comparación descriptiva con el margen total.",
                impact_cop=None, impact_label=None,
                recommendation="Revisar costos y precios de los productos con mayor volumen de la categoría.",
                limitations="La brecha no prueba que un cambio de precio o proveedor aumente la utilidad. Costos copiados sin nueva verificación.",
                provenance=SIMULATION)

    if suppliers:
        total_spend = sum((group["amount"] for group in suppliers.values()), ZERO)
        purchased_products = set().union(*(group["products"] for group in suppliers.values()))
        purchase_count = len(set().union(*(group["purchases"] for group in suppliers.values())))
        if comparable_quotes == 0 and purchase_count >= 2:
            add(id="supplier:no-comparable-quotes", category="supplier", priority="low",
                title="Sin cotizaciones comparables de compra",
                summary="La simulación registra compras, pero no permite demostrar ahorros por proveedor.",
                evidence=[metric("Compras al costo", total_spend, "COP"),
                          metric("Productos comprados", len(purchased_products), "productos"),
                          metric("Productos con ofertas comparables", 0, "productos")],
                sample_size=purchase_count, sample_unit="compras recibidas",
                methodology="Un producto tiene comparación solo con al menos dos proveedores y dos precios unitarios registrados en el período.",
                impact_cop=None, impact_label=None,
                recommendation="Registrar cotizaciones de proveedores alternativos para los productos de mayor gasto antes de estimar un ahorro.",
                limitations="Los proveedores fueron asignados por el simulador y los precios de compra no varían; el gasto no es ahorro potencial.",
                provenance=SIMULATION + " Asignación de proveedores del simulador.",
                provenance_kind="simulator_supplier_mapping")

    if baskets:
        pair = baskets[0]
        add(id="basket:leading-pair", category="basket", priority="low",
            title=f"Canasta conjunta: {pair.first_product} + {pair.second_product}",
            summary="La coocurrencia supera los umbrales de soporte y afinidad en los datos de demostración.",
            evidence=[metric("Tickets conjuntos", pair.joint_tickets, "tickets"),
                      metric("Soporte", pair.support * 100, "%"),
                      metric("Confianza", pair.confidence * 100, "%"),
                      metric("Lift", pair.lift, "×")],
            sample_size=summary.tickets, sample_unit="tickets",
            methodology="Soporte = conjuntos/tickets; confianza = conjuntos/tickets del primer producto; lift = confianza/(tickets del segundo/tickets). Umbrales: ≥10 conjuntos, ≥20 tickets por producto, confianza ≥5 %, lift ≥1,4.",
            impact_cop=None, impact_label=None,
            recommendation="Probar una exhibición conjunta y medirla antes de asumir un efecto comercial.",
            limitations="El generador introdujo una asociación condicional; la coocurrencia no es causal ni evidencia del negocio real.",
            provenance=SIMULATION + " Asociación potencialmente inducida por el generador.",
            provenance_kind="simulator_seeded")

    if anomalies:
        item = anomalies[0]
        add(id=f"anomaly:day:{item.day}", category="anomaly", priority="low",
            title=f"Día atípico en la demostración: {item.day}",
            summary="El ingreso diario se aleja de días comparables del escenario simulado.",
            evidence=[metric("Ingresos del día", item.revenue, "COP"),
                      metric("Mediana de pares", item.peer_median, "COP"),
                      metric("Z robusto", item.robust_z, "σ robusta")],
            sample_size=item.peer_days, sample_unit="días comparables",
            methodology="z robusto = (ingreso − mediana del grupo) / (1,4826 × MAD); comparación entre semana o fin de semana; umbral |z| ≥ 3,5 y desvío ≥20 %.",
            impact_cop=None, impact_label=None,
            recommendation="Examinar los tickets de ese día antes de interpretarlo como cambio de tendencia.",
            limitations="El calendario y los objetivos diarios fueron impuestos por el simulador; una anomalía no identifica su causa.",
            provenance=SIMULATION + " Patrón semanal introducido por el simulador.")

    priority = {"high": 0, "medium": 1, "low": 2}
    insights.sort(key=lambda row: (priority[row.priority], row.category, row.id))
    return insights[:8]
