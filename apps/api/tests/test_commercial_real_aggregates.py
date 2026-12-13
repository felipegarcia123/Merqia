"""The original-data agent path exposes aggregates only and stays opt-in."""

import asyncio
import json
from datetime import date

from agents.tool_context import ToolContext

from app.core.config import settings
from app.schemas.commercial_intelligence import CommercialIntelligence
from app.services.business_agent import AgentContext, get_commercial_intelligence


class Source:
    def commercial_intelligence(self, date_from, date_to):
        return CommercialIntelligence.model_validate({
            "source": "test", "synthetic": False, "date_from": date_from, "date_to": date_to,
            "sales": 318, "revenue": "1000", "refunds": "10", "net_sales": "990",
            "cost_of_goods": None, "gross_profit": None, "gross_margin_percent": None,
            "average_ticket": "3.11", "sold_products": 1,
            "abc_counts": {"A": 1, "B": 0, "C": 0},
            "top_revenue": [{"product_id": "private-id", "name": "PRIVATE PRODUCT NAME",
                "revenue": "900", "units": "1", "gross_profit": "300", "stock": "5", "abc": "A"}],
            "low_rotation": [], "replenish": [], "trends": [],
            "basket_pairs": [{"first": "PRIVATE FIRST", "second": "PRIVATE SECOND",
                              "baskets": 10, "lift": "1.5"}],
            "evidence": {"first_sale": date_from, "last_sale": date_to,
                "active_sales_days": 15, "sales_without_full_cost": 39,
                "manual_lines_without_cost": 40, "manual_revenue": "100",
                "active_products": 7566, "active_products_with_stock_ledger": 7564,
                "multi_product_baskets": 119, "max_pair_support": 4,
                "pair_min_support": 10, "limitations": ["Costos incompletos"]},
        })


def test_real_tool_payload_contains_no_product_or_record(monkeypatch):
    monkeypatch.setattr(settings, "commercial_original_local_enabled", True)
    monkeypatch.setattr(settings, "business_agent_real_aggregates_only", True)
    arguments = json.dumps({"date_from": "2026-09-01", "date_to": "2026-10-18"})
    context = ToolContext(context=AgentContext(analytics=Source()),
        tool_name="get_commercial_intelligence", tool_call_id="aggregate-check",
        tool_arguments=arguments)
    payload = asyncio.run(get_commercial_intelligence.on_invoke_tool(context, arguments))
    result = json.loads(payload)
    assert result["sales"] == 318 and result["gross_profit"] is None
    assert "PRIVATE" not in payload and "private-id" not in payload
    assert "top_revenue" not in result and "basket_pairs" not in result
    assert "Costos incompletos" in context.context.limitations


def test_real_aggregate_mode_off_by_default():
    assert settings.business_agent_real_aggregates_only is False
