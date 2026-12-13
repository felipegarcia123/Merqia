"""Deterministic commercial indicators from aggregated POS ledger rows.

Queries are fixed and parameterized. No sale, customer, or user record leaves this service.
"""

from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, ROUND_CEILING
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.schemas.commercial_intelligence import (
    BasketPair, CommercialCategory, CommercialEvidence, CommercialInsight,
    CommercialIntelligence, CommercialProduct, CommercialWeek)


BOGOTA = ZoneInfo("America/Bogota")
ZERO = Decimal(0)


def _decimal(value) -> Decimal:
    return Decimal(value or 0)


def commercial_intelligence(db: Session, date_from: date, date_to: date,
                            *, synthetic_only: bool = False,
                            synthetic_prefix: str = "SIM-AI001-%") -> CommercialIntelligence:
    if date_to < date_from or (date_to - date_from).days > 366:
        raise ValueError("El periodo debe estar ordenado y no superar 366 dias")
    start = datetime.combine(date_from, time.min, BOGOTA).astimezone(timezone.utc)
    end = datetime.combine(date_to + timedelta(days=1), time.min, BOGOTA).astimezone(timezone.utc)
    params = {"start": start, "end": end, "synthetic": synthetic_only,
              "prefix": synthetic_prefix}
    sale_filter = "AND (:synthetic = false OR s.number LIKE :prefix)"

    sales_row = db.execute(text(f"""
        SELECT count(*) sales, coalesce(sum(s.total),0) revenue,
               count(DISTINCT (s.completed_at AT TIME ZONE 'America/Bogota')::date) active_days,
               min((s.completed_at AT TIME ZONE 'America/Bogota')::date) first_sale,
               max((s.completed_at AT TIME ZONE 'America/Bogota')::date) last_sale
        FROM sales s WHERE s.status='COMPLETED'
          AND s.completed_at>=:start AND s.completed_at<:end {sale_filter}
    """), params).one()
    tickets, revenue = int(sales_row.sales), _decimal(sales_row.revenue)

    quality = db.execute(text(f"""
        SELECT count(DISTINCT s.id) FILTER (
                 WHERE i.product_id IS NULL OR i.unit_cost<=0) unreliable_sales,
               count(i.id) FILTER (WHERE i.product_id IS NULL AND i.unit_cost<=0) manual_without_cost,
               coalesce(sum(i.line_total) FILTER (WHERE i.product_id IS NULL),0) manual_revenue
        FROM sales s JOIN sale_items i ON i.sale_id=s.id
        WHERE s.status='COMPLETED' AND s.completed_at>=:start AND s.completed_at<:end
          {sale_filter}
    """), params).one()

    sale_rows = db.execute(text(f"""
        SELECT i.product_id, max(i.product_name) name,
               sum(i.quantity) units, sum(i.line_total) revenue,
               sum(i.quantity*i.unit_cost) cost,
               count(DISTINCT i.sale_id) baskets
        FROM sale_items i JOIN sales s ON s.id=i.sale_id
        WHERE s.status='COMPLETED' AND s.completed_at>=:start AND s.completed_at<:end
          AND i.product_id IS NOT NULL {sale_filter}
        GROUP BY i.product_id
    """), params).all()
    returns = db.execute(text(f"""
        SELECT i.product_id, sum(rl.quantity) units,
               sum(rl.amount) amount, sum(rl.quantity*i.unit_cost) cost
        FROM sale_return_lines rl JOIN sale_returns r ON r.id=rl.return_id
        JOIN sale_items i ON i.id=rl.sale_item_id JOIN sales s ON s.id=r.sale_id
        WHERE r.created_at>=:start AND r.created_at<:end
          AND rl.source_replacement_line_id IS NULL AND i.product_id IS NOT NULL
          {sale_filter}
        GROUP BY i.product_id
    """), params).all()
    returned = {row.product_id: row for row in returns}
    refunds = sum((_decimal(row.amount) for row in returns), ZERO)
    catalog_rows = db.execute(text("""
        SELECT id,name,unit_cost,minimum_stock,active FROM products
    """)).all()
    catalog = {row.id: row for row in catalog_rows}
    stock_rows = db.execute(text("""
        SELECT product_id, sum(quantity) FILTER (WHERE created_at<:end) balance,
               sum(quantity) FILTER (WHERE created_at<:start) opening
        FROM inventory_movements GROUP BY product_id
    """), params).all()
    stock = {row.product_id: (_decimal(row.balance), _decimal(row.opening)) for row in stock_rows}
    active_count = sum(bool(row.active) for row in catalog_rows)
    active_with_ledger = sum(bool(row.active and row.id in stock) for row in catalog_rows)
    duration = Decimal((date_to - date_from).days + 1)

    products = []
    product_baskets = {}
    for row in sale_rows:
        if row.product_id not in catalog:
            continue
        back = returned.get(row.product_id)
        units = _decimal(row.units) - (_decimal(back.units) if back else ZERO)
        amount = _decimal(row.revenue) - (_decimal(back.amount) if back else ZERO)
        cost = _decimal(row.cost) - (_decimal(back.cost) if back else ZERO)
        balance, opening = stock.get(row.product_id, (ZERO, ZERO))
        average_stock = (opening + balance) / 2
        velocity = units / duration
        product = CommercialProduct(product_id=str(row.product_id), name=row.name,
            revenue=amount, units=units, gross_profit=amount-cost, stock=balance,
            turnover=(units / average_stock).quantize(Decimal("0.01")) if average_stock>0 else None,
            days_of_cover=(balance / velocity).quantize(Decimal("0.1")) if velocity>0 else None)
        products.append(product)
        product_baskets[row.product_id] = int(row.baskets)
    products.sort(key=lambda p: (-p.revenue, p.name, p.product_id))
    product_by_id = {p.product_id: p for p in products}
    product_revenue = sum((p.revenue for p in products), ZERO)
    running = ZERO
    abc_counts = {"A": 0, "B": 0, "C": 0}
    for product in products:
        share = running / product_revenue if product_revenue>0 else ZERO
        product.abc = "A" if share < Decimal("0.80") else "B" if share < Decimal("0.95") else "C"
        abc_counts[product.abc] += 1
        running += product.revenue

    low_rotation = []
    for row in catalog_rows:
        if not row.active:
            continue
        balance, _ = stock.get(row.id, (ZERO, ZERO))
        if balance<=0:
            continue
        item = product_by_id.get(str(row.id))
        if item is not None and item.days_of_cover is not None and item.days_of_cover<90:
            continue
        low_rotation.append(item or CommercialProduct(product_id=str(row.id), name=row.name,
            revenue=ZERO, units=ZERO, gross_profit=ZERO, stock=balance))
    low_rotation.sort(key=lambda p: (-p.stock*catalog[UUID(p.product_id)].unit_cost,
                                      p.name, p.product_id))

    replenish = []
    for product in products:
        if not catalog[UUID(product.product_id)].active:
            continue
        if product.units < 3 or product.stock < 0:
            continue
        velocity = product.units / duration
        target = max(Decimal(catalog[UUID(product.product_id)].minimum_stock),
                     (velocity*21).to_integral_value(rounding=ROUND_CEILING))
        suggested = max(0, int(target-product.stock))
        if suggested:
            product.suggested_units = suggested
            replenish.append(product)
    replenish.sort(key=lambda p: (p.days_of_cover if p.days_of_cover is not None else Decimal("999999"),
                                   -p.revenue, p.name))

    trend_rows = db.execute(text(f"""
        SELECT date_trunc('week',s.completed_at AT TIME ZONE 'America/Bogota')::date week_start,
               count(*) sales, sum(s.total) revenue
        FROM sales s WHERE s.status='COMPLETED' AND s.completed_at>=:start
          AND s.completed_at<:end {sale_filter}
        GROUP BY 1 ORDER BY 1
    """), params).all()
    trends = [CommercialWeek(week_start=row.week_start, sales=int(row.sales),
                              revenue=_decimal(row.revenue)) for row in trend_rows]

    pair_rows = db.execute(text(f"""
        SELECT a.product_id first_id,b.product_id second_id,count(*) baskets
        FROM sale_items a JOIN sale_items b ON b.sale_id=a.sale_id AND b.product_id>a.product_id
        JOIN sales s ON s.id=a.sale_id
        WHERE s.status='COMPLETED' AND s.completed_at>=:start AND s.completed_at<:end
          AND a.product_id IS NOT NULL {sale_filter}
        GROUP BY a.product_id,b.product_id HAVING count(*)>=10
        ORDER BY baskets DESC LIMIT 100
    """), params).all()
    baskets = []
    for row in pair_rows:
        first = product_by_id.get(str(row.first_id))
        second = product_by_id.get(str(row.second_id))
        denominator = product_baskets.get(row.first_id, 0)*product_baskets.get(row.second_id, 0)
        if not first or not second or not denominator or not tickets:
            continue
        lift = (Decimal(row.baskets*tickets)/Decimal(denominator)).quantize(Decimal("0.01"))
        baskets.append(BasketPair(first=first.name, second=second.name,
                                   baskets=int(row.baskets), lift=lift,
                                   support=(Decimal(row.baskets)/Decimal(tickets)).quantize(Decimal('0.0001')),
                                   confidence=(Decimal(row.baskets)/Decimal(product_baskets[row.first_id])).quantize(Decimal('0.0001'))))
    baskets.sort(key=lambda p: (-p.lift, -p.baskets, p.first, p.second))
    basket_coverage = db.execute(text(f"""
        SELECT count(*) FROM (
          SELECT i.sale_id FROM sale_items i JOIN sales s ON s.id=i.sale_id
          WHERE s.status='COMPLETED' AND s.completed_at>=:start AND s.completed_at<:end
            AND i.product_id IS NOT NULL {sale_filter}
          GROUP BY i.sale_id HAVING count(DISTINCT i.product_id)>=2
        ) baskets
    """), params).scalar_one()
    pair_max = int(pair_rows[0].baskets) if pair_rows else int(db.execute(text(f"""
        SELECT coalesce(max(support),0) FROM (
          SELECT count(*) support FROM sale_items a
          JOIN sale_items b ON b.sale_id=a.sale_id AND b.product_id>a.product_id
          JOIN sales s ON s.id=a.sale_id
          WHERE s.status='COMPLETED' AND s.completed_at>=:start AND s.completed_at<:end
            AND a.product_id IS NOT NULL {sale_filter}
          GROUP BY a.product_id,b.product_id
        ) pairs
    """), params).scalar_one())
    cost_of_goods = sum((p.revenue-p.gross_profit for p in products), ZERO)
    net = revenue-refunds
    profit = net-cost_of_goods
    missing_cost_sales = int(quality.unreliable_sales or 0)
    stale_days = (date_to-sales_row.last_sale).days if sales_row.last_sale else None
    limitations = []
    if missing_cost_sales:
        limitations.append(f"{missing_cost_sales} ventas tienen líneas sin costo verificable; la utilidad y el margen global no se muestran.")
    if quality.manual_revenue:
        limitations.append("ABC y rentabilidad por producto excluyen líneas manuales sin producto de catálogo.")
    if sales_row.active_days and sales_row.first_sale and sales_row.last_sale:
        span = (sales_row.last_sale-sales_row.first_sale).days+1
        if sales_row.active_days < span:
            limitations.append(f"Solo {sales_row.active_days} de {span} días del historial tuvieron ventas registradas; las tendencias no representan actividad continua.")
    if stale_days is not None and stale_days>30:
        limitations.append(f"La última venta registrada fue hace {stale_days} días; no hay base reciente para sugerir reposición actual.")
        replenish = []
    if pair_max<10:
        limitations.append(f"El par más repetido aparece en {pair_max} tickets; se requieren 10 para recomendar promociones conjuntas.")
    if active_with_ledger<active_count:
        limitations.append(f"{active_count-active_with_ledger} productos activos no tienen movimientos de inventario registrados.")
    limitations.append("La rotación usa el promedio de existencias al inicio y al fin del período; es aproximada si hubo reposiciones intermedias.")
    evidence = CommercialEvidence(first_sale=sales_row.first_sale, last_sale=sales_row.last_sale,
        active_sales_days=int(sales_row.active_days), sales_without_full_cost=missing_cost_sales,
        manual_lines_without_cost=int(quality.manual_without_cost or 0),
        manual_revenue=_decimal(quality.manual_revenue), active_products=active_count,
        active_products_with_stock_ledger=active_with_ledger,
        multi_product_baskets=int(basket_coverage), max_pair_support=pair_max,
        pair_min_support=10, limitations=limitations)
    distribution = db.execute(text(f"""
        SELECT percentile_cont(0.1) WITHIN GROUP (ORDER BY s.total) p10,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY s.total) p50,
               percentile_cont(0.9) WITHIN GROUP (ORDER BY s.total) p90
        FROM sales s WHERE s.status='COMPLETED' AND s.completed_at>=:start
          AND s.completed_at<:end {sale_filter}
    """), params).one()
    unit_median = db.execute(text(f"""
        SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY units) FROM (
          SELECT sum(i.quantity) units FROM sales s JOIN sale_items i ON i.sale_id=s.id
          WHERE s.status='COMPLETED' AND s.completed_at>=:start AND s.completed_at<:end
            {sale_filter} GROUP BY s.id
        ) ticket_units
    """), params).scalar_one()
    category_rows = db.execute(text(f"""
        SELECT i.category_code code, sum(i.line_total) revenue,
               sum(i.quantity*i.unit_cost) cost, sum(i.quantity) units
        FROM sale_items i JOIN sales s ON s.id=i.sale_id
        WHERE s.status='COMPLETED' AND s.completed_at>=:start AND s.completed_at<:end
          {sale_filter} GROUP BY i.category_code ORDER BY revenue DESC
    """), params).all()
    category_returns = db.execute(text(f"""
        SELECT i.category_code code, sum(rl.amount) amount,
               sum(rl.quantity*i.unit_cost) cost, sum(rl.quantity) units
        FROM sale_return_lines rl JOIN sale_returns r ON r.id=rl.return_id
        JOIN sale_items i ON i.id=rl.sale_item_id JOIN sales s ON s.id=r.sale_id
        WHERE r.created_at>=:start AND r.created_at<:end
          AND rl.source_replacement_line_id IS NULL {sale_filter}
        GROUP BY i.category_code
    """), params).all()
    return_by_category = {row.code: row for row in category_returns}
    categories = []
    for row in category_rows:
        back = return_by_category.get(row.code)
        amount = _decimal(row.revenue) - (_decimal(back.amount) if back else ZERO)
        cost = _decimal(row.cost) - (_decimal(back.cost) if back else ZERO)
        units = _decimal(row.units) - (_decimal(back.units) if back else ZERO)
        categories.append(CommercialCategory(code=row.code, revenue=amount, cost=cost,
            gross_profit=amount-cost, gross_margin_percent=(100*(amount-cost)/amount).quantize(Decimal('0.1')) if amount>0 else None,
            units=units))
    top10_share = (sum((p.revenue for p in products[:10]), ZERO)/product_revenue).quantize(Decimal('0.0001')) if product_revenue>0 else None
    low_rotation_capital = sum((p.stock*catalog[UUID(p.product_id)].unit_cost for p in low_rotation), ZERO)
    period = f'{date_from.isoformat()} a {date_to.isoformat()}'
    insights = []
    if synthetic_prefix == 'SIM-HOR-%' and tickets:
        insights.append(CommercialInsight(title='Concentración de ingresos',
            evidence=f'Los 10 productos líderes reúnen {top10_share*100:.1f}% de los ingresos catalogados.',
            period=period, methodology='Ingresos netos de los 10 productos líderes / ingresos netos de productos de catálogo.',
            impact_cop=sum((p.revenue for p in products[:10]), ZERO),
            recommendation='Priorizar disponibilidad y revisar precios de los productos líderes.',
            limitations='El valor representa ingresos expuestos, no utilidad incremental; la demanda fue simulada.'))
        insights.append(CommercialInsight(title='Capital en baja rotación',
            evidence=f'{len(low_rotation)} productos activos tienen inventario con baja rotación; costo estimado {low_rotation_capital:,.0f} COP.',
            period=period, methodology='Suma de existencias al cierre por costo unitario; baja rotación = sin ventas o más de 90 días de cobertura.',
            impact_cop=low_rotation_capital,
            recommendation='Revisar reposiciones y exhibición de los productos con mayor capital retenido.',
            limitations='Es capital contable estimado, no ahorro realizable; la valoración usa el costo actual.'))
        if categories:
            leader = max(categories, key=lambda c: c.gross_profit)
            insights.append(CommercialInsight(title='Rentabilidad por categoría',
                evidence=f'{leader.code} aporta {leader.gross_profit:,.0f} COP de utilidad bruta simulada ({leader.gross_margin_percent}% de margen).',
                period=period, methodology='Ventas de líneas menos devoluciones y costo registrado de unidades netas.',
                impact_cop=leader.gross_profit,
                recommendation='Comparar surtido y margen de esa categoría antes de cambiar precios o espacio.',
                limitations='No descuenta gastos operativos ni prueba que cambios de surtido eleven la utilidad.'))
        if baskets:
            pair = baskets[0]
            insights.append(CommercialInsight(title='Asociación de compra simulada',
                evidence=f'{pair.first} + {pair.second}: {pair.baskets} tickets, soporte {pair.support*100:.2f}%, confianza {pair.confidence*100:.1f}%, lift {pair.lift}×.',
                period=period, methodology='Soporte = tickets conjuntos / tickets; confianza = conjuntos / tickets del primer producto; lift = confianza / prevalencia del segundo.',
                impact_cop=None,
                recommendation='Probar exhibición conjunta y medir resultados antes de promover una oferta.',
                limitations='Coocurrencia sintética, no efecto causal ni evidencia nueva del negocio original.'))
        full_weeks = [week for week in trends if week.week_start >= date_from
                      and week.week_start + timedelta(days=6) <= date_to]
        if len(full_weeks) >= 2 and full_weeks[-2].revenue:
            change = (full_weeks[-1].revenue/full_weeks[-2].revenue-1)*100
            insights.append(CommercialInsight(title='Comparación semanal',
                evidence=f'La última semana completa registra {change:+.1f}% frente a la semana completa anterior.',
                period=f'{full_weeks[-2].week_start} a {full_weeks[-1].week_start + timedelta(days=6)}',
                methodology='(Ingresos última semana completa / ingresos semana completa anterior - 1) × 100.',
                impact_cop=full_weeks[-1].revenue-full_weeks[-2].revenue,
                recommendation='Revisar el cambio junto al número de días cubiertos antes de ajustar compras.',
                limitations='Se excluyen semanas parciales; el patrón semanal fue supuesto en la simulación.'))
    return CommercialIntelligence(source="supermercado_horizonte" if synthetic_prefix == "SIM-HOR-%" else "comprefacil_pos", synthetic=synthetic_only,
        date_from=date_from, date_to=date_to, sales=tickets, revenue=revenue,
        refunds=refunds, net_sales=net, cost_of_goods=cost_of_goods if not missing_cost_sales else None,
        gross_profit=profit if not missing_cost_sales else None,
        gross_margin_percent=(profit/net*100).quantize(Decimal("0.1")) if net>0 and not missing_cost_sales else None,
        average_ticket=(net/tickets).quantize(Decimal("0.01")) if tickets else ZERO,
        sold_products=len(products), abc_counts=abc_counts, top_revenue=products[:10],
        low_rotation=low_rotation[:10], replenish=replenish[:10], trends=trends,
        basket_pairs=baskets[:10], evidence=evidence,
        ticket_p10=_decimal(distribution.p10) if distribution.p10 is not None else None,
        ticket_median=_decimal(distribution.p50) if distribution.p50 is not None else None,
        ticket_p90=_decimal(distribution.p90) if distribution.p90 is not None else None,
        units_per_ticket_median=_decimal(unit_median) if unit_median is not None else None,
        revenue_top_10_share=top10_share, capital_low_rotation=low_rotation_capital,
        categories=categories, insights=insights)
