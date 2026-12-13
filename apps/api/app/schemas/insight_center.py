"""Read-only, deterministic decision-center contract for Horizonte."""

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field


class EvidenceMetric(BaseModel):
    label: str
    value: Decimal
    unit: str


class DecisionInsight(BaseModel):
    id: str
    category: Literal["inventory", "margin", "supplier", "basket", "concentration", "anomaly"]
    priority: Literal["high", "medium", "low"]
    title: str
    summary: str
    evidence: list[EvidenceMetric]
    date_from: date
    date_to: date
    sample_size: int
    sample_unit: str
    methodology: str
    impact_cop: Decimal | None = None
    impact_label: str | None = None
    recommendation: str
    limitations: str
    provenance: str
    provenance_kind: Literal["simulation_derived", "simulator_seeded", "assumed_inventory", "simulator_supplier_mapping"]
    simulator_influenced: bool = True


class CenterProduct(BaseModel):
    product_id: str
    alias: str
    name: str
    category_code: str
    supplier_name: str | None
    revenue: Decimal
    gross_profit: Decimal
    margin_percent: Decimal | None
    net_units: Decimal
    baskets: int
    closing_stock: Decimal
    days_of_cover: Decimal | None
    turnover: Decimal | None
    stock_capital: Decimal
    abc: Literal["A", "B", "C"] | None = None


class CenterCategory(BaseModel):
    code: str
    name: str
    eligible_products: int
    sold_products: int
    revenue: Decimal
    gross_profit: Decimal
    margin_percent: Decimal | None
    stock_capital: Decimal


class TimeBucket(BaseModel):
    label: str
    tickets: int
    revenue: Decimal


class BasketAssociation(BaseModel):
    first_product: str
    second_product: str
    joint_tickets: int
    first_tickets: int
    second_tickets: int
    support: Decimal
    confidence: Decimal
    lift: Decimal
    simulator_influenced: bool = True


class DailyAnomaly(BaseModel):
    day: date
    revenue: Decimal
    peer_median: Decimal
    robust_z: Decimal
    peer_days: int


class CenterSummary(BaseModel):
    tickets: int
    sale_lines: int
    active_days: int
    eligible_products: int
    analyzed_products: int
    sold_products: int
    gross_revenue: Decimal
    refunds: Decimal
    net_revenue: Decimal
    cost_of_goods: Decimal
    gross_profit: Decimal
    gross_margin_percent: Decimal | None
    average_ticket: Decimal | None
    median_ticket: Decimal | None
    top_10_share: Decimal | None
    stock_capital: Decimal
    low_rotation_capital: Decimal
    abc_counts: dict[str, int]
    weekend_daily_average: Decimal | None
    weekday_daily_average: Decimal | None


class InsightCenter(BaseModel):
    source: Literal["supermercado_horizonte"] = "supermercado_horizonte"
    synthetic: Literal[True] = True
    date_from: date
    date_to: date
    category_code: str | None
    available_categories: list[CenterCategory]
    summary: CenterSummary
    insights: list[DecisionInsight]
    top_products: list[CenterProduct]
    top_profit_products: list[CenterProduct]
    high_rotation: list[CenterProduct]
    low_rotation: list[CenterProduct]
    category_performance: list[CenterCategory]
    basket_pairs: list[BasketAssociation]
    daily: list[TimeBucket]
    hourly: list[TimeBucket]
    weekday: list[TimeBucket]
    weekly: list[TimeBucket]
    anomalies: list[DailyAnomaly]
    anomaly_methodology: str
    supplier_comparable_quotes: int
    supplier_count: int = 0
    purchase_count: int = 0
    purchase_spend: Decimal = Decimal("0")
    purchased_products: int = 0
    limitations: list[str] = Field(default_factory=list)
