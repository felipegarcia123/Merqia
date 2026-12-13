"""Local, deterministic commercial conversation over Horizonte's read-only insight engine.

No provider call is made here. The generated text is assembled only from typed
analytics results; the Agents SDK tool remains available for offline orchestration
tests and future explicitly authorized synthetic-aggregate experiments.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime, timedelta
from decimal import Decimal
from time import monotonic
from zoneinfo import ZoneInfo

from app.schemas.business_agent import AgentTokenUsage, AnalyzedPeriod, BusinessAgentResponse
from app.schemas.insight_center import DecisionInsight, EvidenceMetric
from app.services.business_analytics import BusinessAnalyticsSource


FIRST = date(2026, 10, 12)
LAST = date(2026, 12, 10)
COP = "COP"
TOPIC_WORDS = {
    "sales": r"\b(venta|ventas|ingreso|ingresos|ticket|tickets|facturo|facturacion|horas?|horario|fin de semana)\b",
    "margin": r"\b(margen|rentabilidad|rentable|utilidad|ganancia|costos?|precio|precios)\b",
    "concentration": r"\b(concentra\w*|participacion|abc|lideres|principales|top|dependencia|mas vendidos)\b",
    "inventory": r"\b(inventario|existencias?|stock|rotacion|capital|inmovilizado|cobertura|reposicion|reponer)\b",
    "supplier": r"\b(proveedores?|compras?|cotizaciones?|ahorro)\b",
    "basket": r"\b(canasta|cesta|juntos|conjunta|conjuntas|asociacion|soporte|confianza|lift|combinacion)\b",
    "anomaly": r"\b(anomalias?|atipicos?|variaciones?|desviaciones?)\b",
}
TOPIC_CATEGORIES = {
    "sales": {"concentration"}, "margin": {"margin"},
    "concentration": {"concentration"}, "inventory": {"inventory"},
    "supplier": {"supplier"}, "basket": {"basket"}, "anomaly": {"anomaly"},
}
MONTHS = {"octubre": 10, "noviembre": 11, "diciembre": 12}
CATEGORY_ALIASES = {
    "SUPER": r"\bsuper\b", "LICORES": r"\blicores?\b",
    "CIGARROS": r"\b(cigarros?|cigarrillos?)\b",
    "MASCOTAS_CON_CODIGO": r"\bmascotas?\b",
    "SIN_CLASIFICAR": r"\bsin clasificar\b",
}


def _plain(value: str) -> str:
    return "".join(char for char in unicodedata.normalize("NFD", value.lower())
                   if unicodedata.category(char) != "Mn")


def _money(value: Decimal | None) -> str:
    if value is None:
        return "sin dato"
    return "COP $" + f"{value.quantize(Decimal('1')):,.0f}".replace(",", ".")


def _percent(value: Decimal | None) -> str:
    return "sin dato" if value is None else f"{value:.1f}".replace(".", ",") + " %"


def _range(question: str, history: list[dict[str, str]]) -> tuple[date, date]:
    plain = _plain(question)
    dates = re.findall(r"(?<!\d)(\d{4}-\d{2}-\d{2})(?!\d)", question)
    if dates:
        first = date.fromisoformat(dates[0])
        last = date.fromisoformat(dates[1]) if len(dates) > 1 else first
        return first, last
    recent = re.search(r"ultimos?\s+(\d{1,3})\s+dias?", plain)
    if recent:
        count = int(recent.group(1))
        if not 1 <= count <= 366:
            raise ValueError("El intervalo debe contener entre 1 y 366 días.")
        return LAST - timedelta(days=count - 1), LAST
    if "primera semana" in plain:
        return FIRST, FIRST + timedelta(days=6)
    if "ultima semana" in plain or "esta semana" in plain:
        return LAST - timedelta(days=6), LAST
    for name, month in MONTHS.items():
        if re.search(rf"\b{name}\b", plain):
            start = max(FIRST, date(2026, month, 1))
            end = min(LAST, date(2027, 1, 1) - timedelta(days=1)
                      if month == 12 else date(2026, month + 1, 1) - timedelta(days=1))
            return start, end
    if "este mes" in plain or "mes actual" in plain:
        today = datetime.now(ZoneInfo("America/Bogota")).date()
        start = date(today.year, today.month, 1)
        return start, min(today, LAST) if start <= LAST else today
    if "hoy" in plain or "ayer" in plain:
        today = datetime.now(ZoneInfo("America/Bogota")).date()
        day = today - timedelta(days=1) if "ayer" in plain else today
        return day, day
    if "mismo periodo" in plain or "y en" in plain or not re.search(r"\b(periodo|fecha|mes|semana|dia|hoy|ayer)\b", plain):
        for item in reversed(history):
            if item.get("role") != "assistant":
                continue
            match = re.search(r"Periodos consultados: (\d{4}-\d{2}-\d{2}) a (\d{4}-\d{2}-\d{2})", item.get("content", ""))
            if match:
                return date.fromisoformat(match.group(1)), date.fromisoformat(match.group(2))
    return FIRST, LAST


def _category(question: str, history: list[dict[str, str]]) -> str | None:
    followup = bool(re.search(r"^\s*[¿?]?\s*(?:y\b|en la misma|de esa|de esos)", _plain(question)))
    candidates = [question]
    if followup:
        candidates.extend(entry.get("content", "") for entry in reversed(history)
                          if entry.get("role") == "user")
    for item in candidates:
        plain = _plain(item)
        for code, pattern in CATEGORY_ALIASES.items():
            if re.search(pattern, plain):
                return code
    return None


def _topics(question: str, history: list[dict[str, str]]) -> list[str]:
    plain = _plain(question)
    found = [topic for topic, pattern in TOPIC_WORDS.items() if re.search(pattern, plain)]
    if found:
        if "basket" in found and "supplier" in found and "conjunt" in plain:
            found.remove("supplier")
        return found
    for item in reversed(history):
        if item.get("role") == "user":
            prior = _plain(item.get("content", ""))
            safe_topics = re.search(r"temas: ([a-z,]+)", prior)
            if safe_topics:
                found = [topic for topic in safe_topics.group(1).split(",") if topic in TOPIC_WORDS]
                if found:
                    return found
            found = [topic for topic, pattern in TOPIC_WORDS.items() if re.search(pattern, prior)]
            if found:
                return found
    return ["overview"]


def safe_horizon_intent(question: str, history: list[dict[str, str]] | None = None) -> str:
    """Whitelist the only user-derived fields allowed into a provider request."""
    prior = history or []
    start, end = _range(question, prior)
    category = _category(question, prior) or "TODAS"
    topics = ",".join(_topics(question, prior))
    plain = _plain(question)
    if re.search(r"\b(que debo verificar|cual depende)\b", plain) and "inventario" in plain:
        objective = "de las prioridades anteriores, identificar la que depende de inventario supuesto y qué verificar físicamente"
    elif re.search(r"\b(prioridades|priorizar|acciones prioritarias)\b", plain):
        objective = "prioridades comerciales sustentadas"
    elif re.search(r"\b(reposicion|reponer|cobertura)\b", plain):
        objective = "productos con cobertura corta y reposición"
    elif re.search(r"\b(capital|inmovilizado|baja rotacion)\b", plain):
        objective = "capital de inventario con baja rotación"
    elif re.search(r"\b(productos?)\b", plain) and re.search(r"\b(rentabilidad|utilidad|ganancia)\b", plain):
        objective = "productos con mayor utilidad bruta"
    elif re.search(r"\b(productos?)\b", plain) and re.search(r"\b(ingresos|participacion|ventas)\b", plain):
        objective = "productos con mayor participación en ingresos"
    elif re.search(r"\b(utilidad bruta|ganancia bruta)\b", plain):
        objective = "utilidad bruta total en COP del período solicitado"
    elif re.search(r"\b(ventas netas|ingresos netos)\b", plain):
        objective = "ventas netas totales en COP del período solicitado"
    elif re.search(r"\b(categorias?)\b", plain):
        objective = "rendimiento comercial por categorías"
    elif re.search(r"\b(patrones|consumo|horarios?)\b", plain):
        objective = "patrones de horarios, días y canasta"
    elif re.search(r"\b(fin de semana|entre semana)\b", plain):
        objective = "comparación entre semana y fin de semana"
    elif re.search(r"\babc\b", plain):
        objective = "conteo de productos ABC A"
    elif re.search(r"\b(top 10|diez lideres|10 productos lideres)\b", plain):
        objective = "participación de los diez productos líderes"
    elif re.search(r"\b(canasta|conjunta|juntos|lift|asociacion)\b", plain):
        objective = "asociación de canasta y su límite causal"
    elif category != "TODAS" and re.search(r"\b(margen|rentabilidad|utilidad)\b", plain):
        objective = "margen de la categoría frente al margen total"
    elif re.search(r"\b(ahorro|ahorrar|recuperable)\b", plain):
        objective = "si el ahorro está demostrado"
    else:
        objective = "diagnóstico de los temas indicados"
    flags = []
    if re.search(r"\b(causa|causal|demuestra|provoca|aumentara|efecto)\b", plain):
        flags.append("evaluar_causalidad")
    if re.search(r"\b(ahorro|ahorrar|recuperable)\b", plain):
        flags.append("evaluar_ahorro")
    if re.search(r"\b(producto|proveedor|nombre|cual|cuales)\b", plain):
        flags.append("identidad_no_disponible_en_agregados")
    return (f"Consulta de demostración de Compre Fácil. Objetivo exacto: {objective}. Temas: {topics}. Categoría: {category}. "
            f"Período: {start} a {end}. Enfoques: {','.join(flags) or 'diagnostico'}. "
            "Responde sólo con indicadores de la herramienta y sus límites.")


def _metric(label: str, value: Decimal | int, unit: str) -> EvidenceMetric:
    return EvidenceMetric(label=label, value=Decimal(value), unit=unit)


def _recommendations(insights: list[DecisionInsight], topics: list[str]) -> list[DecisionInsight]:
    if "overview" in topics:
        return insights[:3]
    relevant = set().union(*(TOPIC_CATEGORIES.get(topic, set()) for topic in topics))
    return [item for item in insights if item.category in relevant][:3]


def advise_horizon(question: str, analytics: BusinessAnalyticsSource,
                   history: list[dict[str, str]] | None = None) -> BusinessAgentResponse:
    started = monotonic()
    prior = history or []
    date_from, date_to = _range(question, prior)
    if date_to < date_from or (date_to - date_from).days > 366:
        raise ValueError("El período debe estar ordenado y no superar 366 días.")
    category = _category(question, prior)
    center = analytics.insight_center(date_from, date_to, category)
    summary = center.summary
    topics = _topics(question, prior)
    sample = f"{summary.tickets:,}".replace(",", ".")
    intro = (f"### Compre Fácil · datos de demostración\nPeríodo: {date_from} a {date_to}"
             + (f" · categoría {center.category_performance[0].name}" if category and center.category_performance else "")
             + f". Muestra: {sample} tickets.")
    indicators: list[EvidenceMetric] = []
    details: list[str] = []
    limitations = [center.limitations[0]]
    if not summary.tickets:
        details.append("No hay tickets registrados en este filtro. No es evidencia de que el negocio original estuviera cerrado o sin ventas.")
        chosen = []
    else:
        chosen = _recommendations(center.insights, topics)
        if category and center.category_performance and not any(topic in topics for topic in ("sales", "margin", "overview")):
            item = center.category_performance[0]
            details.append(f"{item.name}: ventas netas {_money(item.revenue)}, utilidad bruta {_money(item.gross_profit)} y margen {_percent(item.margin_percent)}.")
            indicators.extend((_metric("Ventas de categoría", item.revenue, COP),
                               _metric("Margen de categoría", item.margin_percent or 0, "%")))
        if "overview" in topics or "sales" in topics:
            indicators.extend((_metric("Ventas netas", summary.net_revenue, COP),
                               _metric("Tickets", summary.tickets, "tickets"),
                               _metric("Ticket medio neto", summary.average_ticket or 0, COP)))
            details.append(f"Ventas netas {_money(summary.net_revenue)} en {sample} tickets; ticket medio neto {_money(summary.average_ticket)}.")
            if re.search(r"semana|horas?|horario", _plain(question)):
                details.append(f"Promedio diario entre semana {_money(summary.weekday_daily_average)} y fin de semana {_money(summary.weekend_daily_average)}. El aumento de fin de semana fue fijado por el simulador.")
            if "categoria" in _plain(question) and center.category_performance:
                leader = center.category_performance[0]
                details.append(f"Categoría líder por ingreso neto: {leader.name}, {_money(leader.revenue)}.")
            if "producto" in _plain(question) and center.top_products:
                leader = center.top_products[0]
                details.append(f"Producto líder por ingreso neto: {leader.name}, {_money(leader.revenue)} en {leader.baskets} tickets.")
        if "overview" in topics or "margin" in topics:
            indicators.extend((_metric("Utilidad bruta", summary.gross_profit, COP),
                               _metric("Margen bruto", summary.gross_margin_percent or 0, "%")))
            details.append(f"Utilidad bruta {_money(summary.gross_profit)} y margen {_percent(summary.gross_margin_percent)}, antes de gastos e impuestos.")
            if category and center.category_performance:
                item = center.category_performance[0]
                details.append(f"{item.name}: ventas netas {_money(item.revenue)}, utilidad bruta {_money(item.gross_profit)} y margen {_percent(item.margin_percent)}.")
            elif center.category_performance:
                candidate = next((item for item in center.category_performance if item.code == "SUPER"), None)
                if candidate:
                    details.append(f"Super: {_money(candidate.revenue)} en ventas netas y margen {_percent(candidate.margin_percent)}; la comparación no prueba un beneficio por cambiar precios.")
            if "rentable" in _plain(question) and center.top_profit_products:
                item = center.top_profit_products[0]
                details.append(f"Mayor utilidad bruta por producto: {item.name}, {_money(item.gross_profit)} sobre {_money(item.revenue)} de ventas netas.")
        if "concentration" in topics:
            share = summary.top_10_share * 100 if summary.top_10_share is not None else None
            leaders = sum((item.revenue for item in center.top_products[:10]), Decimal(0))
            indicators.extend((_metric("Participación top 10", share or 0, "%"),
                               _metric("Ingresos top 10", leaders, COP)))
            details.append(f"Los diez productos líderes suman {_money(leaders)} y {_percent(share)} de los ingresos netos de productos vendidos. ABC: A {summary.abc_counts['A']}, B {summary.abc_counts['B']}, C {summary.abc_counts['C']}; {summary.abc_counts['no_sales']} sin venta neta.")
            if center.top_products:
                item = center.top_products[0]
                details.append(f"Líder por ingresos: {item.name}, {_money(item.revenue)} en {item.baskets} tickets.")
        if "inventory" in topics:
            indicators.extend((_metric("Capital de inventario", summary.stock_capital, COP),
                               _metric("Capital de baja rotación", summary.low_rotation_capital, COP)))
            details.append(f"Capital al costo estimado {_money(summary.stock_capital)}; {_money(summary.low_rotation_capital)} cumple la regla de baja rotación. Son saldos calculados con inventario inicial supuesto, no ahorro realizable.")
            if center.high_rotation:
                item = center.high_rotation[0]
                details.append(f"Cobertura corta a verificar: {item.name}, {str(item.days_of_cover).replace('.', ',')} días calculados y {item.baskets} tickets.")
            limitations.append(center.limitations[1])
        if "supplier" in topics:
            supplier = next((item for item in center.insights if item.category == "supplier"), None)
            if supplier:
                spend = next((item.value for item in supplier.evidence if item.label == "Compras al costo"), None)
                details.append(f"Compras recibidas al costo {_money(spend)} en {supplier.sample_size} órdenes; {center.supplier_comparable_quotes} productos con ofertas comparables. No hay base para calcular un ahorro por proveedor.")
                if spend is not None:
                    indicators.append(_metric("Compras recibidas", spend, COP))
            else:
                details.append("No hay compras comparables suficientes para evaluar proveedores en este filtro.")
            limitations.append(center.limitations[-1])
        if "basket" in topics:
            if center.basket_pairs:
                pair = center.basket_pairs[0]
                details.append(f"{pair.first_product} y {pair.second_product}: {pair.joint_tickets} tickets conjuntos, soporte {_percent(pair.support * 100)}, confianza {_percent(pair.confidence * 100)} y lift {str(pair.lift).replace('.', ',')}. La asociación fue influida por el simulador; no demuestra causalidad.")
                indicators.extend((_metric("Tickets conjuntos", pair.joint_tickets, "tickets"),
                                   _metric("Lift", pair.lift, "×")))
            else:
                details.append("Ningún par de productos supera los umbrales mínimos de muestra y afinidad en el filtro.")
            limitations.append(center.limitations[3])
        if "anomaly" in topics:
            indicators.append(_metric("Días atípicos", len(center.anomalies), "días"))
            details.append(f"{len(center.anomalies)} días superan la regla robusta de mediana/MAD del período. Cero alertas no significa variabilidad cero.")
        if "overview" in topics:
            details.append("La prioridad se basa en los hallazgos del motor y en sus umbrales; el impacto mostrado es un importe calculado, no una ganancia prevista.")
    suggestions = ("¿Qué productos concentran las ventas?", "¿Cómo se comporta la categoría Super?",
                   "¿Qué capital está en baja rotación?")
    answer = intro + "\n\n" + "\n\n".join(details)
    return BusinessAgentResponse(
        answer=answer[:6000], tools_used=["get_horizon_local_diagnosis"],
        periods=[AnalyzedPeriod(date_from=date_from, date_to=date_to)],
        limitations=list(dict.fromkeys(limitations)), usage=AgentTokenUsage(),
        duration_ms=int((monotonic() - started) * 1000), scenario="supermercado_horizonte",
        indicators=indicators[:8], insights=chosen,
        suggested_questions=list(suggestions),
    )
