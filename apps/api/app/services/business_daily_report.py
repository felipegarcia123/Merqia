"""Bounded, deterministic daily report over the existing read-only analytics contract."""

import logging
from datetime import date
from decimal import Decimal
from time import monotonic

from app.schemas.business_agent import AgentTokenUsage, AnalyzedPeriod, BusinessAgentResponse
from app.services.business_analytics import BusinessAnalyticsSource


logger = logging.getLogger(__name__)
MAX_ANSWER_CHARS = 6000


def _money(value: Decimal) -> str:
    formatted = f"{value:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")
    return "COP " + (formatted[:-3] if formatted.endswith(",00") else formatted)


def _number(value: Decimal) -> str:
    return format(value, "f").rstrip("0").rstrip(".") if value % 1 else str(int(value))


def _cell(value: str) -> str:
    return value.replace("|", "/").replace("\n", " ").strip()


def build_daily_commercial_report(analytics: BusinessAnalyticsSource, day: date,
                                  *, max_seconds: int = 28) -> BusinessAgentResponse:
    """Return verified sections even if a later read fails or the time budget expires."""
    started = monotonic()
    sections = [f"# Informe comercial diario · {day:%d/%m/%Y}",
                "Período: 00:00 a 23:59, America/Bogota. Las cifras provienen de registros del POS."]
    limitations: list[str] = []
    sales = profit = top = operations = None
    stages = (("ventas", lambda: analytics.sales_summary(day, day)),
              ("rentabilidad", lambda: analytics.gross_profit(day, day)),
              ("productos", lambda: analytics.top_products(day, day, limit=10)),
              ("operación", lambda: analytics.daily_operations(day)))
    for name, read in stages:
        if monotonic() - started >= max_seconds:
            limitations.append(f"Informe parcial: se agotó el tiempo de {max_seconds} segundos antes de {name}.")
            break
        try:
            value = read()
        except Exception as exc:
            logger.warning("business_daily_report_partial stage=%s error_type=%s", name, type(exc).__name__)
            limitations.append(f"Informe parcial: no se pudo consultar {name} con confianza.")
            break  # A failed SQL statement can invalidate the read-only transaction.
        if name == "ventas":
            sales = value
        elif name == "rentabilidad":
            profit = value
        elif name == "productos":
            top = value
        else:
            operations = value

    if sales is not None:
        sections.extend(["## Ventas y devoluciones", "| Indicador | Valor |", "| --- | ---: |",
            f"| Ventas completadas | {sales.completed_sales} |",
            f"| Ventas brutas | {_money(sales.gross_sales)} |",
            f"| Devoluciones registradas | {sales.return_count} · {_money(sales.returns_registered)} |",
            f"| Reembolsos completados | {_money(sales.refunds_completed)} |",
            f"| Reembolsos pendientes | {_money(sales.refunds_pending)} |",
            f"| Ventas netas tras reembolsos | {_money(sales.net_sales)} |"])
        if sales.state == "no_data":
            limitations.append("No hay actividad de ventas o devoluciones verificable para esta fecha.")
    if profit is not None:
        sections.append("## Rentabilidad bruta")
        if profit.state == "available" and profit.gross_profit is not None:
            sections.extend(["| Indicador | Valor |", "| --- | ---: |",
                f"| Ingresos usados en el cálculo | {_money(profit.gross_revenue)} |",
                f"| Costo registrado | {_money(profit.cost_of_goods)} |",
                f"| Ganancia bruta | {_money(profit.gross_profit)} |",
                f"| Margen bruto | {_number(profit.gross_margin_percent)} % |"])
        else:
            sections.append("No se puede calcular una ganancia bruta confiable con los costos disponibles.")
            if profit.sales_with_unreliable_cost:
                sections.append(f"Ventas con costo incompleto o no confiable: {profit.sales_with_unreliable_cost}.")
            limitations.append("La rentabilidad bruta no se presenta como cifra verificada.")
    if top is not None:
        sections.append("## Productos más vendidos")
        if top.items:
            sections.extend(["| Producto | Unidades netas | Ventas netas |",
                             "| --- | ---: | ---: |"])
            sections.extend(f"| {_cell(item.name)} | {_number(item.net_units)} | {_money(item.net_sales)} |"
                            for item in top.items)
            if top.total_products > len(top.items):
                limitations.append(f"Ranking: {top.total_products} productos coincidentes; se muestran {len(top.items)}.")
        else:
            sections.append("No hay productos del catálogo vendidos en esta fecha.")
        if top.excluded_manual_lines:
            limitations.append(f"El ranking excluye {top.excluded_manual_lines} líneas manuales sin producto del catálogo.")
        if top.reasons:
            limitations.append("Algunas devoluciones no se pueden atribuir a un producto del ranking.")
    if operations is not None:
        sections.append("## Categorías y salidas registradas")
        if operations.categories:
            sections.extend(["| Categoría | Efectivo | Electrónico | Otros | Total |",
                             "| --- | ---: | ---: | ---: | ---: |"])
            sections.extend(f"| {_cell(row.category_name)} | {_money(row.cash)} | {_money(row.electronic)} | "
                            f"{_money(row.other)} | {_money(row.total)} |"
                            for row in operations.categories[:8])
            if len(operations.categories) > 8:
                limitations.append(f"Categorías: {len(operations.categories)} en total; se muestran 8.")
        else:
            sections.append("No hay categorías de ventas registradas para esta fecha.")
        sections.append(f"Gastos registrados: {_money(operations.outgoing.expenses_total)}. "
                        f"Retiros del hogar: {_money(operations.outgoing.home_withdrawals)}; "
                        f"otros retiros: {_money(operations.outgoing.other_withdrawals)}.")
        limitations.append("Las salidas y la ganancia bruta no equivalen al saldo disponible en caja o banco.")
    if sales is not None:
        conclusion = (f"Se registraron {sales.completed_sales} ventas completadas y "
                      f"{_money(sales.net_sales)} en ventas netas tras reembolsos.")
        if profit is None or profit.state != "available":
            conclusion += " La rentabilidad bruta no es verificable con todos los costos disponibles."
        sections.extend(["## Conclusiones", conclusion])
    if not any((sales, profit, top, operations)):
        sections.append("No se pudieron recuperar indicadores verificables para esta fecha.")
    answer = "\n".join(sections)
    if len(answer) > MAX_ANSWER_CHARS:
        answer = answer[:MAX_ANSWER_CHARS].rsplit("\n", 1)[0]
        limitations.append("El informe se acortó por el límite de presentación.")
    return BusinessAgentResponse(answer=answer, tools_used=["get_daily_commercial_report"],
        periods=[AnalyzedPeriod(date_from=day, date_to=day)], limitations=limitations,
        usage=AgentTokenUsage(), duration_ms=int((monotonic() - started) * 1000))
