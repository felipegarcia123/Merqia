"""Aggregated, read-only commercial intelligence contracts."""

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel


class CommercialProduct(BaseModel):
    product_id: str
    name: str
    revenue: Decimal
    units: Decimal
    gross_profit: Decimal
    stock: Decimal
    abc: Literal["A", "B", "C"] | None = None
    turnover: Decimal | None = None
    days_of_cover: Decimal | None = None
    suggested_units: int | None = None


class CommercialWeek(BaseModel):
    week_start: date
    sales: int
    revenue: Decimal


class BasketPair(BaseModel):
    first: str
    second: str
    baskets: int
    lift: Decimal
    support: Decimal = Decimal(0)
    confidence: Decimal = Decimal(0)


class CommercialCategory(BaseModel):
    code: str
    revenue: Decimal
    cost: Decimal
    gross_profit: Decimal
    gross_margin_percent: Decimal | None
    units: Decimal


class CommercialInsight(BaseModel):
    title: str
    evidence: str
    period: str
    methodology: str
    impact_cop: Decimal | None
    recommendation: str
    limitations: str


class CommercialEvidence(BaseModel):
    first_sale: date | None
    last_sale: date | None
    active_sales_days: int
    sales_without_full_cost: int
    manual_lines_without_cost: int
    manual_revenue: Decimal
    active_products: int
    active_products_with_stock_ledger: int
    multi_product_baskets: int
    max_pair_support: int
    pair_min_support: int
    limitations: list[str]


class CommercialIntelligence(BaseModel):
    source: str
    synthetic: bool
    date_from: date
    date_to: date
    sales: int
    revenue: Decimal
    refunds: Decimal
    net_sales: Decimal
    cost_of_goods: Decimal | None
    gross_profit: Decimal | None
    gross_margin_percent: Decimal | None
    average_ticket: Decimal
    sold_products: int
    abc_counts: dict[str, int]
    top_revenue: list[CommercialProduct]
    low_rotation: list[CommercialProduct]
    replenish: list[CommercialProduct]
    trends: list[CommercialWeek]
    basket_pairs: list[BasketPair]
    evidence: CommercialEvidence
    ticket_p10: Decimal | None = None
    ticket_median: Decimal | None = None
    ticket_p90: Decimal | None = None
    units_per_ticket_median: Decimal | None = None
    revenue_top_10_share: Decimal | None = None
    capital_low_rotation: Decimal | None = None
    categories: list[CommercialCategory] = []
    insights: list[CommercialInsight] = []
