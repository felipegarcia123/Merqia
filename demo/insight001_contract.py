"""Independent read-only checks of COMP-INSIGHT-001 formulas and tool payload."""

import asyncio
import json
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.db import engine
from app.schemas.insight_center import InsightCenter
from app.services.business_agent import decision_insight_payload, run_business_agent
from app.services.business_analytics import PosBusinessAnalytics

BOGOTA = ZoneInfo("America/Bogota")
FIRST, LAST = date(2026, 10, 12), date(2026, 12, 10)
START = datetime.combine(FIRST, time.min, BOGOTA).astimezone(timezone.utc)
END = datetime.combine(LAST + timedelta(days=1), time.min, BOGOTA).astimezone(timezone.utc)
PARAMS = {"start": START, "end": END, "prefix": "SIM-HOR-%"}

assert settings.commercial_horizon_enabled
assert not settings.business_agent_enabled
assert not settings.alegra_enabled

with Session(engine) as db:
    db.execute(text("SET TRANSACTION READ ONLY"))
    center = PosBusinessAnalytics(db).insight_center(FIRST, LAST)
    serialized = center.model_dump_json()
    assert InsightCenter.model_validate_json(serialized) == center
    assert center.source == "supermercado_horizonte" and center.synthetic
    assert center.summary.tickets == 6495 and center.summary.analyzed_products == 7566
    assert center.summary.active_days == 60

    sales = db.execute(text("""SELECT count(*) tickets,sum(s.total) revenue FROM sales s
        WHERE s.status='COMPLETED' AND s.number LIKE :prefix
          AND s.completed_at>=:start AND s.completed_at<:end"""), PARAMS).one()
    refunds = db.execute(text("""SELECT coalesce(sum(r.total_amount),0) FROM sale_returns r
        JOIN sales s ON s.id=r.sale_id WHERE s.number LIKE :prefix
          AND r.created_at>=:start AND r.created_at<:end"""), PARAMS).scalar_one()
    line_cost = db.execute(text("""SELECT coalesce(sum(i.quantity*i.unit_cost),0) FROM sale_items i
        JOIN sales s ON s.id=i.sale_id WHERE s.status='COMPLETED' AND s.number LIKE :prefix
          AND s.completed_at>=:start AND s.completed_at<:end"""), PARAMS).scalar_one()
    returned_cost = db.execute(text("""SELECT coalesce(sum(rl.quantity*i.unit_cost),0)
        FROM sale_return_lines rl JOIN sale_returns r ON r.id=rl.return_id
        JOIN sale_items i ON i.id=rl.sale_item_id JOIN sales s ON s.id=r.sale_id
        WHERE s.number LIKE :prefix AND r.created_at>=:start AND r.created_at<:end"""), PARAMS).scalar_one()
    assert center.summary.tickets == sales.tickets
    assert center.summary.gross_revenue == sales.revenue
    assert center.summary.refunds == refunds
    assert center.summary.net_revenue == sales.revenue - refunds
    assert center.summary.cost_of_goods == line_cost - returned_cost
    assert center.summary.gross_profit == sales.revenue - refunds - line_cost + returned_cost

    net_by_product = defaultdict(lambda: Decimal(0))
    for row in db.execute(text("""SELECT i.product_id,sum(i.line_total) revenue FROM sale_items i
        JOIN sales s ON s.id=i.sale_id WHERE s.status='COMPLETED' AND s.number LIKE :prefix
          AND s.completed_at>=:start AND s.completed_at<:end GROUP BY i.product_id"""), PARAMS):
        net_by_product[row.product_id] += row.revenue
    for row in db.execute(text("""SELECT i.product_id,sum(rl.amount) refund FROM sale_return_lines rl
        JOIN sale_returns r ON r.id=rl.return_id JOIN sale_items i ON i.id=rl.sale_item_id
        JOIN sales s ON s.id=r.sale_id WHERE s.number LIKE :prefix
          AND r.created_at>=:start AND r.created_at<:end GROUP BY i.product_id"""), PARAMS):
        net_by_product[row.product_id] -= row.refund
    ranked = sorted(net_by_product.values(), reverse=True)
    top10 = (sum(ranked[:10]) / sum(ranked)).quantize(Decimal("0.0001"))
    assert center.summary.top_10_share == top10
    assert sum(center.summary.abc_counts.values()) == center.summary.analyzed_products

    stock_capital = db.execute(text("""SELECT sum(p.unit_cost * ledger.balance) FROM products p JOIN
        (SELECT product_id,sum(quantity) balance FROM inventory_movements
         WHERE created_at<:end GROUP BY product_id) ledger ON ledger.product_id=p.id
        WHERE p.active=true"""), PARAMS).scalar_one()
    assert center.summary.stock_capital == stock_capital
    assert center.summary.low_rotation_capital <= stock_capital
    assert sum((item.revenue for item in center.category_performance), Decimal(0)) == center.summary.net_revenue
    assert sum((item.stock_capital for item in center.available_categories), Decimal(0)) == stock_capital

    if center.basket_pairs:
        pair = center.basket_pairs[0]
        ids = db.execute(text("SELECT id,name FROM products WHERE name IN (:first,:second)"),
                         {"first": pair.first_product, "second": pair.second_product}).all()
        id_by_name = {row.name: row.id for row in ids}
        first_id, second_id = id_by_name[pair.first_product], id_by_name[pair.second_product]
        common = db.execute(text("""SELECT count(*) FROM sale_items a JOIN sale_items b ON b.sale_id=a.sale_id
            JOIN sales s ON s.id=a.sale_id WHERE a.product_id=:first AND b.product_id=:second
              AND s.number LIKE :prefix AND s.completed_at>=:start AND s.completed_at<:end"""),
            {**PARAMS, "first": first_id, "second": second_id}).scalar_one()
        assert common == pair.joint_tickets
        assert pair.support == (Decimal(common) / Decimal(sales.tickets)).quantize(Decimal("0.0001"))
        assert pair.confidence == (Decimal(common) / Decimal(pair.first_tickets)).quantize(Decimal("0.0001"))
        assert pair.lift == (Decimal(common * sales.tickets) /
                             Decimal(pair.first_tickets * pair.second_tickets)).quantize(Decimal("0.01"))
        assert pair.simulator_influenced

    ids = [item.id for item in center.insights]
    assert len(ids) == len(set(ids))
    for item in center.insights:
        assert item.sample_size > 0 and item.evidence and item.methodology
        assert item.recommendation and item.limitations and item.provenance
        if item.impact_cop is not None:
            assert item.impact_label and item.impact_cop >= 0
    payload = decision_insight_payload(center)
    assert payload["synthetic"] is True and payload["sample"]["tickets"] == 6495
    assert all(entry["limitations"] and entry["provenance_kind"] for entry in payload["insights"])
    reply = asyncio.run(run_business_agent("¿Qué oportunidades hay?", PosBusinessAnalytics(db)))
    assert reply.scenario == "supermercado_horizonte"
    assert reply.tools_used == ["get_horizon_local_diagnosis"]
    assert reply.usage.model_calls == reply.usage.total_tokens == 0

    super_only = PosBusinessAnalytics(db).insight_center(FIRST, LAST, "SUPER")
    assert super_only.summary.analyzed_products == 6773
    assert super_only.summary.net_revenue == next(item.revenue for item in center.category_performance if item.code == "SUPER")
    assert super_only.summary.tickets <= center.summary.tickets
    empty = PosBusinessAnalytics(db).insight_center(date(2026, 9, 1), date(2026, 9, 1))
    assert empty.summary.tickets == 0 and not empty.insights and not empty.anomalies

print(json.dumps({"status": "ok", "source": center.source, "tickets": center.summary.tickets,
                  "products_analyzed": center.summary.analyzed_products,
                  "net_revenue": str(center.summary.net_revenue),
                  "gross_profit": str(center.summary.gross_profit),
                  "top_10_share": str(center.summary.top_10_share),
                  "stock_capital": str(center.summary.stock_capital),
                  "insight_ids": ids,
                  "basket_pairs": len(center.basket_pairs), "anomalies": len(center.anomalies),
                  "external_agent": "disabled", "local_advisor": "available"}, ensure_ascii=False))
