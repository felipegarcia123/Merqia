"""Ten bounded, read-only commercial questions for the authorized demo ledger."""
import asyncio
import json
import os
import re
from pathlib import Path
from statistics import median

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.db import engine
from app.services.business_agent import run_business_agent
from app.services.business_analytics import PosBusinessAnalytics
from app.services.horizon_advisor import advise_horizon


MAX_USD = 1.0
RESERVED_USD_PER_QUERY = 0.06
CASES = [
    ("diagnosis", "Diagnostica integralmente las ventas, utilidad e inventario de los 60 días de demostración."),
    ("revenue_products", "¿Qué productos tienen mayor participación en ingresos y cuánto aportan?"),
    ("profit_products", "¿Qué productos aportan más utilidad bruta y con qué evidencia?"),
    ("capital", "¿Cuánto capital permanece inmovilizado en productos de baja rotación?"),
    ("replenishment", "¿Qué oportunidades de reposición muestran cobertura corta?"),
    ("categories", "Compara el rendimiento por categorías en ingresos, utilidad y margen."),
    ("patterns", "¿Qué patrones de consumo muestran horarios y compras conjuntas?"),
    ("weekend", "Compara ventas entre semana y fin de semana por día."),
    ("priorities", "Prioriza tres acciones comerciales con cifras que las sustenten."),
    ("followup", "De esas prioridades, ¿cuál depende de inventario supuesto y qué debo verificar?"),
]


def compact_number(value) -> str:
    return re.sub(r"\D", "", f"{int(round(float(value))):,}")


async def main():
    url = make_url(settings.database_url)
    if ((url.host, url.database, url.username) !=
            ("horizon_db", "horizonte_simulado", "horizonte_admin")
            or not settings.commercial_horizon_enabled or not settings.horizon_agent_real_enabled
            or settings.business_agent_model != "gpt-5.4-mini"
            or not settings.business_agent_openai_api_key
            or os.getenv("HORIZON_AGENT_KEY_ROTATION_CONFIRMED") != "1"):
        raise SystemExit("Evaluación sólo con base sintética y clave dedicada ya rotada")
    output = Path(os.getenv("MVP_EVAL_OUTPUT", "/tmp/mvp-evaluation.json"))
    spent = 0.0
    rows = []
    history = []
    local_history = []
    with Session(engine) as db:
        db.execute(text("SET TRANSACTION READ ONLY"))
        analytics = PosBusinessAnalytics(db)
        for key, question in CASES:
            if spent + RESERVED_USD_PER_QUERY > MAX_USD:
                break
            if key != "followup":
                history, local_history = [], []
            local = advise_horizon(question, analytics, local_history)
            try:
                real = await run_business_agent(question, analytics, history=history)
                usage = real.usage
                cost = (usage.input_tokens * .75 + usage.output_tokens * 4.5) / 1_000_000
                spent += cost
                row = {"id": key, "question": question,
                       "real_answer": real.answer, "local_answer": local.answer,
                       "mode": real.model_mode, "tools": real.tools_used,
                       "periods": [period.model_dump(mode="json") for period in real.periods],
                       "usage": usage.model_dump(), "latency_ms": real.duration_ms,
                       "local_latency_ms": local.duration_ms, "estimated_usd": round(cost, 8),
                       "tool_correct": real.tools_used == ["get_synthetic_aggregate_insights"],
                       "token_limit_respected": usage.total_tokens <= 4500}
                rows.append(row)
                if not row["tool_correct"] or not row["token_limit_respected"] or cost > RESERVED_USD_PER_QUERY:
                    break
                period_hint = "; ".join(f"{p.date_from} a {p.date_to}" for p in real.periods)
                history = [{"role": "user", "content": question},
                           {"role": "assistant", "content": real.answer[:1100] +
                            f"\nPeriodos consultados: {period_hint}"}]
                local_hint = "; ".join(f"{p.date_from} a {p.date_to}" for p in local.periods)
                local_history = [{"role": "user", "content": question},
                                 {"role": "assistant", "content": local.answer[:1100] +
                                  f"\nPeriodos consultados: {local_hint}"}]
            except Exception as exc:
                rows.append({"id": key, "error_type": type(exc).__name__,
                             "error_reason": getattr(exc, "reason", None)})
                break
    latencies = sorted(row["latency_ms"] for row in rows if "latency_ms" in row)
    report = {"model": "gpt-5.4-mini", "budget_usd": MAX_USD, "queries": len(rows),
              "estimated_spend_usd": round(spent, 8),
              "tokens": {"input": sum(row.get("usage", {}).get("input_tokens", 0) for row in rows),
                         "output": sum(row.get("usage", {}).get("output_tokens", 0) for row in rows)},
              "median_latency_ms": median(latencies) if latencies else None,
              "max_latency_ms": max(latencies) if latencies else None,
              "cases": rows}
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items() if key != "cases"}))


if __name__ == "__main__":
    asyncio.run(main())
