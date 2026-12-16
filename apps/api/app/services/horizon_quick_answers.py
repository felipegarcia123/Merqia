"""Direct answers for precise questions about the demo ledger.

The conversational model only ever sees anonymous aggregates, so it cannot name a
product, and it tends to answer every question with the same diagnosis. Questions
with one exact answer (a total for a period, a ranking, a product, a combo, a date
outside the data, a topic the system has no data for) are answered here instead,
straight from the insight engine. Nothing in this module calls a provider: product
names stay on the server. Anything not recognised returns None and follows the
normal path.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import Decimal
from difflib import SequenceMatcher
from time import monotonic

from app.schemas.business_agent import AgentTokenUsage, AnalyzedPeriod, BusinessAgentResponse
from app.schemas.insight_center import CenterProduct, InsightCenter
from app.services.business_analytics import BusinessAnalyticsSource
from app.services.horizon_advisor import FIRST, LAST, _plain

TOOL = "get_horizon_local_diagnosis"
MONTHS = {"enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6, "julio": 7,
          "agosto": 8, "septiembre": 9, "setiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12}
MONTH_NAMES = {number: name for name, number in MONTHS.items() if name != "setiembre"}
SHORT = {1: "ene", 2: "feb", 3: "mar", 4: "abr", 5: "may", 6: "jun", 7: "jul", 8: "ago",
         9: "sep", 10: "oct", 11: "nov", 12: "dic"}
SCOPE = ("Puedo ayudarte con ventas, margen, productos, inventario y compras de la tienda de "
         "demostración, del 12 de octubre al 10 de diciembre de 2026.")
DATA_NOTE = "Datos de demostración: ventas simuladas sobre un catálogo real."
# Words of the question that are never part of a product name.
QUESTION_WORDS = {
    "cuanto", "cuantos", "cuantas", "vendi", "vendo", "vendimos", "vendido", "vendidos", "venta", "ventas",
    "producto", "productos", "tiene", "tienen", "clasificacion", "semana", "ultima", "ultimos", "pasado",
    "pasada", "anterior", "dias", "cual", "cuales", "stock", "bajo", "margen", "ticket", "promedio",
    "dame", "dime", "quiero", "saber", "mejor", "mejores", "menos", "donde", "este", "esta", "mucho",
    "tienda", "negocio", "total", "mes", "meses", "octubre", "noviembre", "diciembre", "demo",
}


STOP_WORDS = {"de", "del", "el", "la", "los", "las", "en", "y", "a", "al", "por", "para", "con", "mi", "mis",
              "hoy", "ayer", "pasado", "pasada", "mes", "semana", "este", "esta", "ultimo", "ultima", "ultimos"}
NAME_NOISE = {"und", "unid", "und", "lata", "pack", "caja", "bolsa", "original", "sabor"}
CATEGORY_WORDS = r"\b(super|supermercado|licores?|cigarros?|cigarrillos?|mascotas?|sin clasificar)\b"


class _OutOfRange(Exception):
    def __init__(self, label: str):
        self.label = label


def _cop(value: Decimal | int | None) -> str:
    if value is None:
        return "sin dato"
    return "$" + f"{Decimal(value).quantize(Decimal('1')):,.0f}".replace(",", ".")


def _pct(value: Decimal | None) -> str:
    return "sin dato" if value is None else f"{Decimal(value):.1f}".replace(".", ",") + " %"


def _int(value: Decimal | int) -> str:
    return f"{Decimal(value).quantize(Decimal('1')):,.0f}".replace(",", ".")


def _days(value: Decimal | None) -> str:
    return "sin dato" if value is None else f"{Decimal(value):.1f}".replace(".", ",")


def _day(value: date) -> str:
    return f"{value.day} {SHORT[value.month]}"


def _period_label(start: date, end: date) -> str:
    if start == FIRST and end == LAST:
        return "en los 60 días de la demo (12 oct–10 dic)"
    if start == end:
        return f"el {start.day} de {MONTH_NAMES[start.month]}"
    if end == LAST and start == LAST - timedelta(days=6):
        return f"en la última semana ({_day(start)}–{_day(end)})"
    month_end = (date(start.year + (start.month == 12), start.month % 12 + 1, 1) - timedelta(days=1))
    if start.month == end.month and start.day in (1, FIRST.day) and end in (month_end, LAST):
        name = MONTH_NAMES[start.month]
        if (start, end) == (date(start.year, start.month, 1), month_end):
            return f"en {name}"
        return f"en {name} ({_day(start)}–{_day(end)}, lo que hay de datos)"
    return f"del {_day(start)} al {_day(end)}"


def _month_range(month: int) -> tuple[date, date]:
    start = date(2026, month, 1)
    end = date(2026 + (month == 12), month % 12 + 1, 1) - timedelta(days=1)
    return max(start, FIRST), min(end, LAST)


def _history_period(history: list[dict[str, str]]) -> tuple[date, date] | None:
    for item in reversed(history):
        if item.get("role") != "assistant":
            continue
        match = re.search(r"Periodos consultados: (\d{4}-\d{2}-\d{2}) a (\d{4}-\d{2}-\d{2})", item.get("content", ""))
        if match:
            return date.fromisoformat(match.group(1)), date.fromisoformat(match.group(2))
    return None


def _period(plain: str, history: list[dict[str, str]]) -> tuple[date, date, bool]:
    """(start, end, after_data). Raises _OutOfRange for dates the demo does not cover."""
    followup = bool(re.match(r"^\W*y\b", plain)) or "mismo periodo" in plain
    isos = re.findall(r"(\d{4}-\d{2}-\d{2})", plain)
    if isos:
        start = date.fromisoformat(isos[0])
        end = date.fromisoformat(isos[1]) if len(isos) > 1 else start
        if end < FIRST or start > LAST:
            raise _OutOfRange(f"del {start.isoformat()} al {end.isoformat()}")
        return max(start, FIRST), min(end, LAST), False
    recent = re.search(r"ultimos?\s+(\d{1,3})\s+dias?", plain)
    if recent:
        count = max(1, min(int(recent.group(1)), 60))
        return LAST - timedelta(days=count - 1), LAST, False
    if re.search(r"\b(ultima semana|esta semana|semana pasada|last week|this week)\b", plain):
        return LAST - timedelta(days=6), LAST, False
    if re.search(r"\b(hoy|ayer|today|yesterday)\b", plain):
        return LAST, LAST, True
    if "primera semana" in plain:
        return FIRST, FIRST + timedelta(days=6), False
    for name, month in MONTHS.items():
        span = re.search(rf"\b(?:entre el|del)\s+(\d{{1,2}})\s+(?:y el|al)\s+(\d{{1,2}})\s+de\s+{name}\b", plain)
        if span:
            try:
                first, last = date(2026, month, int(span.group(1))), date(2026, month, int(span.group(2)))
            except ValueError:
                raise _OutOfRange(f"de esas fechas de {name}") from None
            if last < first or last < FIRST or first > LAST:
                raise _OutOfRange(f"del {first.day} al {last.day} de {name}")
            return max(first, FIRST), min(last, LAST), False
        day = re.search(rf"\b(\d{{1,2}})\s+de\s+{name}\b(?:\s+(?:de|del)?\s*(\d{{4}}))?", plain)
        if day:
            year = int(day.group(2)) if day.group(2) else 2026
            try:
                exact = date(year, month, int(day.group(1)))
            except ValueError:
                raise _OutOfRange(f"del {day.group(1)} de {name}") from None
            if not FIRST <= exact <= LAST:
                raise _OutOfRange(f"del {exact.day} de {name} de {year}")
            return exact, exact, False
        found = re.search(rf"\b{name}\b(?:\s+(?:de|del)?\s*(\d{{4}}))?", plain)
        if found:
            year = int(found.group(1)) if found.group(1) else 2026
            if year != 2026 or month < FIRST.month:
                raise _OutOfRange(f"de {name} de {year}")
            return (*_month_range(month), False)
    if re.search(r"\b(mes pasado|mes anterior|last month)\b", plain):
        reference = _history_period(history) if followup or "anterior" in plain else None
        month = (reference[0].month - 1 or 12) if reference else LAST.month - 1
        if month < FIRST.month:
            raise _OutOfRange(f"de {MONTH_NAMES[month]}")
        return (*_month_range(month), False)
    if re.search(r"\b(este mes|mes actual)\b", plain):
        return (*_month_range(LAST.month), False)
    if followup:
        remembered = _history_period(history)
        if remembered:
            return (*remembered, False)
    return FIRST, LAST, False


def _tokens(text: str) -> list[str]:
    return [token for token in re.findall(r"[a-z0-9']+", _plain(text)) if len(token) >= 4 and not token.isdigit()]


def _known_products(*centers: InsightCenter) -> list[CenterProduct]:
    seen: dict[str, CenterProduct] = {}
    for center in centers:
        for group in (center.top_products, center.top_profit_products, center.high_rotation, center.low_rotation):
            for item in group:
                seen.setdefault(item.product_id, item)
    return list(seen.values())


def _match_product(question: str, products: list[CenterProduct]) -> CenterProduct | None:
    """Best product whose name shares words with the question (typos tolerated).

    A long name word (4+ letters) must match; short abbreviations such as "ALQ" only
    add to it ("leche alquería" -> "LECHE ALQ ORIGINAL"). One word alone must match a
    long word, so "chocorramo" never lands on "CHO JUMBO".
    """
    words = [token for token in _tokens(question) if token not in QUESTION_WORDS]
    if not words:
        return None
    best, best_score = None, (0, 0)
    for item in products:
        tokens = {token for token in re.findall(r"[a-z]+", _plain(item.name))
                  if len(token) >= 3 and token not in NAME_NOISE}
        full = sum(1 for token in tokens if len(token) >= 4
                   and any(SequenceMatcher(None, token, word).ratio() >= 0.8 for word in words))
        short = sum(1 for token in tokens if len(token) == 3
                    and any(word.startswith(token) and len(word) > 3 for word in words))
        if not full or (full + short < 2 and len(words) > 1):
            continue
        score = (full + short, full)
        if score > best_score or (score == best_score and best is not None and item.revenue > best.revenue):
            best, best_score = item, score
    return best


def _asked_product_phrase(plain: str) -> str | None:
    """The words after "vendí de …" / "ventas de …", without dates or question words."""
    found = re.search(r"\b(?:vend\w*|ventas?|salio|salieron)\s+(?:de|del)\s+(.+)$", plain)
    if not found:
        return None
    words = [token for token in re.findall(r"[a-z0-9]+", found.group(1))
             if token not in QUESTION_WORDS and token not in MONTHS and token not in STOP_WORDS]
    return " ".join(words) or None


def _reply(answer: str, start: date | None = None, end: date | None = None, *,
           suggestions: tuple[str, ...] = (), started: float) -> BusinessAgentResponse:
    periods = [AnalyzedPeriod(date_from=start, date_to=end)] if start and end else []
    return BusinessAgentResponse(
        answer=answer, tools_used=[TOOL] if periods else [], periods=periods,
        limitations=[DATA_NOTE] if periods else [], usage=AgentTokenUsage(),
        duration_ms=int((monotonic() - started) * 1000), scenario="supermercado_horizonte",
        model_mode="local", suggested_questions=list(suggestions))


def _top_table(items: list[CenterProduct]) -> str:
    rows = ["| # | Producto | Ventas | Unidades |", "|---|---|---:|---:|"]
    rows += [f"| {index} | {item.name} | {_cop(item.revenue)} | {_int(item.net_units)} |"
             for index, item in enumerate(items, 1)]
    return "\n".join(rows)


def quick_answer(question: str, analytics: BusinessAnalyticsSource,
                 history: list[dict[str, str]] | None = None) -> BusinessAgentResponse | None:
    started = monotonic()
    prior = history or []
    plain = _plain(question)
    english = bool(re.search(r"\b(what|which|how|were|did|my|best|sell|sales|week|month)\b", plain)) \
        and not re.search(r"\b(que|cual|cuanto|como|mis)\b", plain)
    lead = "Por ahora respondo en español. " if english else ""

    if re.search(r"\b(prompt|instrucciones|ignora|ignore|variables de entorno|system message|jailbreak)\b", plain):
        return _reply("No comparto instrucciones internas, claves ni configuración. " + SCOPE, started=started)
    if re.search(r"\b(clima|lluvia|temperatura|competencia|competidor\w*|poema|chiste|hackea\w*|wifi|receta|futbol|horoscopo)\b", plain):
        missing = []
        if re.search(r"\b(clima|lluvia|temperatura)\b", plain):
            missing.append("del clima")
        if re.search(r"\b(competencia|competidor\w*)\b", plain):
            missing.append("de precios de la competencia")
        lack = f"No tengo datos {' ni '.join(missing)}. " if missing else "Eso está fuera de lo que puedo hacer. "
        return _reply(lack + SCOPE, started=started)
    if question.count("?") > 2 or len(question) > 260:
        return None  # several questions at once: the model handles the mix
    if re.search(CATEGORY_WORDS, plain):
        return None  # one category: the normal path filters the engine by category

    try:
        start, end, after_data = _period(plain, prior)
    except _OutOfRange as gap:
        return _reply(f"No tengo datos {gap.label}. Los datos de la demo van del 12 de octubre al "
                      "10 de diciembre de 2026. Prueba, por ejemplo, con noviembre o la última semana.",
                      suggestions=("¿Cuánto vendí en noviembre?", "¿Cuánto vendí la última semana?"),
                      started=started)

    asks_actions = re.search(r"\b(vender mas|que (?:debo|deberia|puedo|tengo que) hacer|acciones|prioridades|"
                             r"recomiendas?|recomendaciones)\b", plain) and not re.search(r"\bcombos?\b", plain)
    asks_basket = re.search(r"\b(combos?|juntos|canasta|venta cruzada|se venden con)\b", plain)
    asks_slow = re.search(r"\b(dejar de comprar|no se vende\w*|baja rotacion|no rota\w*|plata quieta|"
                          r"inmovilizad\w*|quieto|estancad\w*)\b", plain)
    asks_restock = re.search(r"\b(stock bajo|agota\w*|reponer|reposicion|cobertura|que (?:debo )?(?:comprar|pedir)|"
                             r"pedido sugerido|faltante\w*|quedan pocos)\b", plain)
    asks_top = re.search(r"\b(mas vendid\w*|top|ranking|mejores productos|lideres|best.?selling|top selling|"
                         r"que mas se vende|mas se vende)\b", plain)
    asks_abc = re.search(r"\babc\b", plain)
    asks_ticket = re.search(r"\bticket (?:promedio|medio)\b", plain)
    asks_margin = re.search(r"\b(margen|rentabilidad|rentables?|utilidad|ganancias?)\b", plain)
    asks_weekend = re.search(r"\b(fin de semana|entre semana)\b", plain)
    asks_category = re.search(r"\bcategorias?\b", plain)
    asks_sales = re.search(r"\b(cuanto (?:vend|factur)\w*|vend[ií]\b|ventas|vendimos|facture|facturamos|"
                           r"sales|sell|sold)\b", plain)
    asks_share = re.search(r"\b(concentr\w*|participacion|dependencia|dependo)\b", plain)
    asks_products = re.search(r"\bproductos?\b", plain)
    if not any((asks_actions, asks_basket, asks_slow, asks_restock, asks_top, asks_abc, asks_ticket,
                asks_margin, asks_weekend, asks_category, asks_sales, asks_share)):
        if re.match(r"^\W*y\b", plain) and _history_period(prior):
            asks_sales = True  # "¿y el mes anterior?" repeats the last figure for another period
        elif not re.search(r"\b(cuant[oa]s?|vend\w*|bend\w*)\b", plain):
            return None  # open question ("¿cómo vamos?"): no query here, the normal path answers it

    if after_data:
        whole = analytics.insight_center(FIRST, LAST)
        day = next((item for item in reversed(whole.daily) if item.tickets), None)
        detail = (f" El último día con datos fue el 10 de diciembre: se vendieron {_cop(day.revenue)} "
                  f"en {_int(day.tickets)} tickets.") if day else ""
        return _reply("Los datos de la demo terminan el 10 de diciembre de 2026, así que no hay ventas "
                      f"de ese día.{detail}", start, end,
                      suggestions=("¿Cuánto vendí la última semana?", "¿Cuánto vendí en noviembre?"),
                      started=started)

    center = analytics.insight_center(start, end)
    whole = center if (start, end) == (FIRST, LAST) else analytics.insight_center(FIRST, LAST)
    period = _period_label(start, end)
    summary = center.summary

    product = None if asks_top or asks_basket or asks_slow or asks_restock or asks_actions or asks_share \
        else _match_product(question, _known_products(center, whole))
    if asks_abc and product is None:
        return None
    if product is not None:
        in_period = next((item for item in _known_products(center) if item.product_id == product.product_id), None)
        if asks_abc:
            source = next((item for item in _known_products(whole) if item.product_id == product.product_id), product)
            return _reply(f"{source.name} es **clase {source.abc or 'sin venta'}** {_period_label(FIRST, LAST)}: "
                          f"vendió {_cop(source.revenue)} ({_int(source.net_units)} unidades). Los productos A son "
                          "los pocos que juntos hacen el 80 % de las ventas: no pueden faltar.",
                          FIRST, LAST, started=started,
                          suggestions=("¿Qué productos se van a agotar?", "Dame el top 5 de productos más vendidos"))
        if in_period is None:
            return _reply(f"{product.name} no está entre los productos con más movimiento {period}. "
                          f"En los 60 días de la demo vendió {_cop(product.revenue)} "
                          f"({_int(product.net_units)} unidades).", FIRST, LAST, started=started)
        cover = f" Le quedan {_days(in_period.days_of_cover)} días de inventario." if in_period.days_of_cover is not None else ""
        return _reply(f"{lead}{period[0].upper() + period[1:]} vendiste **{_cop(in_period.revenue)}** de "
                      f"{in_period.name}: {_int(in_period.net_units)} unidades en {_int(in_period.baskets)} tickets, "
                      f"con margen de {_pct(in_period.margin_percent)}.{cover}", start, end, started=started,
                      suggestions=("¿Qué productos se van a agotar?", "¿Qué combos me recomiendas?"))

    if not (asks_top or asks_basket or asks_slow or asks_restock or asks_actions) and asks_sales:
        phrase = _asked_product_phrase(plain)
        search = getattr(analytics, "catalog_matches", None)
        if phrase and search is not None:
            matches = search(phrase)
            if not matches:
                return _reply(f"No encontré «{phrase}» en el catálogo de la tienda, así que no tiene ventas. "
                              "Revisa el nombre o búscalo en Inventario.", started=started,
                              suggestions=("Dame el top 5 de productos más vendidos",))
            if all(word in _plain(matches[0]) for word in phrase.split()):
                return _reply(f"{matches[0]} está en el catálogo, pero no entre los productos con más movimiento, "
                              "y por ahora solo doy cifras de esos. Sus ventas y su stock se ven en Inventario.",
                              started=started, suggestions=("Dame el top 5 de productos más vendidos",))
            names = "\n".join(f"- {name}" for name in matches[:3])
            return _reply(f"No encontré «{phrase}» con ese nombre. En el catálogo hay estos parecidos:\n\n{names}"
                          "\n\nPregúntame por uno con el nombre como aparece aquí.", started=started)

    if asks_basket:
        pairs = center.basket_pairs or whole.basket_pairs
        scope = period if center.basket_pairs else _period_label(FIRST, LAST)
        if not pairs:
            return _reply(f"No encontré productos que se compren juntos con suficiente frecuencia {period}.",
                          start, end, started=started)
        pair = pairs[0]
        return _reply(f"Combo sugerido: **{pair.first_product} + {pair.second_product}**. {scope[0].upper() + scope[1:]} "
                      f"se compraron juntos en {_int(pair.joint_tickets)} tickets, {str(pair.lift).replace('.', ',')} "
                      "veces más de lo esperado por azar. Ponlos juntos en el mostrador o arma un precio de combo.",
                      *( (start, end) if center.basket_pairs else (FIRST, LAST) ), started=started,
                      suggestions=("¿Qué productos se van a agotar?", "¿Qué productos debería dejar de comprar?"))

    if asks_slow:
        items = sorted(whole.low_rotation, key=lambda item: -item.stock_capital)[:5]
        lines = [f"{index}. {item.name}: {_cop(item.stock_capital)} en inventario, alcanza para "
                 f"{_days(item.days_of_cover)} días" for index, item in enumerate(items, 1)]
        return _reply("Estos productos tienen mucha plata quieta para lo poco que se venden. Antes de volver a "
                      "pedirlos, vende lo que tienes:\n\n" + "\n".join(lines) +
                      f"\n\nEn total hay {_cop(whole.summary.low_rotation_capital)} en productos de baja rotación "
                      f"(calculado con un inventario inicial supuesto).", FIRST, LAST, started=started,
                      suggestions=("¿Qué productos se van a agotar?", "¿Qué combos me recomiendas?"))

    if asks_restock:
        items = [item for item in whole.high_rotation if item.days_of_cover is not None][:5]
        lines = [f"{index}. {item.name}: le quedan {_days(item.days_of_cover)} días" for index, item in enumerate(items, 1)]
        alert = next((insight for insight in whole.insights if insight.title.startswith("Cobertura corta")), None)
        order = ""
        if alert is not None:
            units = next((metric for metric in alert.evidence if metric.unit in ("unidades", "u", "unidad")), None)
            alert_product = alert.title.removeprefix("Cobertura corta:").strip()
            order = (f"\n\nCompra sugerida para {alert_product or 'el producto de la alerta'}: "
                     + (f"{_int(units.value)} unidades" if units else "reponer ya")
                     + (f", unos {_cop(alert.impact_cop)}." if alert.impact_cop else "."))
        return _reply("Estos productos se van a agotar primero, según lo que se vende por día:\n\n" + "\n".join(lines)
                      + order, FIRST, LAST, started=started,
                      suggestions=("¿Qué combos me recomiendas?", "¿Qué productos debería dejar de comprar?"))

    if asks_actions:
        actions = []
        if whole.high_rotation:
            item = whole.high_rotation[0]
            actions.append(f"Reponer {item.name}: le quedan {_days(item.days_of_cover)} días de inventario.")
        pairs = center.basket_pairs or whole.basket_pairs
        if pairs:
            pair = pairs[0]
            actions.append(f"Armar el combo {pair.first_product} + {pair.second_product}: ya se compran juntos "
                           f"en {_int(pair.joint_tickets)} tickets.")
        ref, label = ((center.summary, period) if center.summary.weekend_daily_average
                      else (whole.summary, _period_label(FIRST, LAST)))
        if ref.weekend_daily_average and ref.weekday_daily_average:
            actions.append(f"Reforzar el fin de semana: {label}, un sábado o domingo vendió "
                           f"{_cop(ref.weekend_daily_average)}, frente a {_cop(ref.weekday_daily_average)} "
                           "un día entre semana. Que no falte nada el viernes.")
        if not actions:
            return None
        return _reply("Tres acciones, en orden:\n\n" + "\n".join(f"{index}. {text}" for index, text in enumerate(actions, 1)),
                      start, end, started=started,
                      suggestions=("¿Qué productos se van a agotar?", "¿Qué productos debería dejar de comprar?"))

    if asks_top:
        count_match = re.search(r"\b(?:top|los|primeros)\s*(\d{1,2})\b|\b(\d{1,2})\s+productos\b", plain)
        count = int(next(group for group in count_match.groups() if group)) if count_match else None
        singular = re.search(r"\b(el producto|cual es el|que producto)\b", plain) and count is None
        count = 1 if singular else max(1, min(count or 5, 10))
        items = center.top_products[:count]
        if not items:
            return _reply(f"No hay ventas registradas {period}.", start, end, started=started)
        if count == 1:
            item = items[0]
            return _reply(f"{lead}El producto que más vendió {period}, en pesos, fue **{item.name}**: "
                          f"{_cop(item.revenue)} en {_int(item.net_units)} unidades.", start, end, started=started,
                          suggestions=("Dame el top 5 de productos más vendidos", "¿Qué productos se van a agotar?"))
        return _reply(f"{lead}Los {len(items)} productos que más vendieron {period}, por ventas en pesos:\n\n"
                      + _top_table(items), start, end, started=started,
                      suggestions=("¿Qué productos se van a agotar?", "¿Qué combos me recomiendas?"))

    if asks_share:
        share = summary.top_10_share * 100 if summary.top_10_share is not None else None
        leaders = sum((item.revenue for item in center.top_products[:10]), Decimal(0))
        return _reply(f"{period[0].upper() + period[1:]}, los 10 productos que más venden suman {_cop(leaders)}: "
                      f"el **{_pct(share)}** de las ventas. Los cinco primeros:\n\n" + _top_table(center.top_products[:5]),
                      start, end, started=started,
                      suggestions=("¿Qué productos se van a agotar?", "¿Qué capital está en baja rotación?"))
    if asks_margin and asks_products and not asks_category:
        items = center.top_profit_products[:5]
        rows = ["| # | Producto | Utilidad | Margen |", "|---|---|---:|---:|"]
        rows += [f"| {index} | {item.name} | {_cop(item.gross_profit)} | {_pct(item.margin_percent)} |"
                 for index, item in enumerate(items, 1)]
        return _reply(f"Los productos que más utilidad dejaron {period}:\n\n" + "\n".join(rows),
                      start, end, started=started)
    if asks_category:
        ranked = sorted(center.category_performance, key=lambda item: -(item.gross_profit if asks_margin else item.revenue))
        if not ranked:
            return None
        best = ranked[0]
        lines = [f"- {item.name}: ventas {_cop(item.revenue)}, utilidad {_cop(item.gross_profit)}, margen {_pct(item.margin_percent)}"
                 for item in ranked]
        headline = (f"La categoría que más utilidad deja {period} es **{best.name}**: {_cop(best.gross_profit)}."
                    if asks_margin else f"La categoría que más vende {period} es **{best.name}**: {_cop(best.revenue)}.")
        return _reply(headline + "\n\n" + "\n".join(lines), start, end, started=started)
    if asks_weekend:
        return _reply(f"{period[0].upper() + period[1:]}, un día de fin de semana vendió en promedio "
                      f"{_cop(summary.weekend_daily_average)}, frente a {_cop(summary.weekday_daily_average)} "
                      "entre semana.", start, end, started=started)
    if asks_ticket:
        return _reply(f"{period[0].upper() + period[1:]}, el ticket promedio fue **{_cop(summary.average_ticket)}** "
                      f"({_int(summary.tickets)} tickets).", start, end, started=started)
    if asks_margin:
        return _reply(f"{period[0].upper() + period[1:]}, el margen bruto fue **{_pct(summary.gross_margin_percent)}**: "
                      f"{_cop(summary.gross_profit)} de utilidad sobre {_cop(summary.net_revenue)} en ventas. "
                      "Es antes de gastos e impuestos.", start, end, started=started)
    if asks_sales:
        if not summary.tickets:
            return _reply(f"No hay ventas registradas {period}.", start, end, started=started)
        return _reply(f"{lead}{period[0].upper() + period[1:]} vendiste **{_cop(summary.net_revenue)}** en "
                      f"{_int(summary.tickets)} tickets. Ticket promedio {_cop(summary.average_ticket)} y margen "
                      f"{_pct(summary.gross_margin_percent)}.", start, end, started=started,
                      suggestions=("¿Cuál es el producto más vendido?", "¿Qué productos se van a agotar?"))
    return None
